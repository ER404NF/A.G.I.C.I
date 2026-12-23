"""Plain English names for folders PostgreSQL has to open.

Its programs read their arguments in the computer's old 8-bit character set and put some of them
into UTF-8 SQL, so any other letter arrives broken (José as much as 日本). Such a folder normally
also has a short plain name, and that is used. Where the drive keeps none, a folder with a random
plain name is made under ProgramData, holding two links (junctions) to the program and the data.

Only links are ever removed, each with ``rmdir``, which cannot delete what a link leads to.
"""

from __future__ import annotations

import _winapi
import logging
import os
import re
import uuid
from pathlib import Path

from agici_desktop.errors import LauncherError
from agici_desktop.win32 import short_path
from trading_platform.core.private_file import make_private

logger = logging.getLogger(__name__)

_LINK_FOLDER = re.compile(r"agici-[0-9a-f]{32}")


class PlainPaths:
    def __init__(self, *, program: Path, data: Path, base: Path | None = None) -> None:
        self._roots = {"data": data, "program": program}
        self._base = base or Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        # which folders were made, so that the start after a killed launcher can remove them
        self._record = data / "links.txt"
        self._folder: Path | None = None

    def of(self, path: Path) -> str:
        """``path`` (inside the program or the data folder) as PostgreSQL can read it."""

        if str(path).isascii():
            return str(path)
        short = short_path(path)
        if short is not None and short.isascii():
            return short
        for name, root in self._roots.items():
            if path.is_relative_to(root) and str(path.relative_to(root)).isascii():
                return str(self._links() / name / path.relative_to(root))
        raise self._refused(path)

    def _links(self) -> Path:
        if self._folder is not None:
            return self._folder
        # a new name each time: other users of this computer can create folders here too, and must
        # not be able to prepare one that this app would then trust
        folder = self._base / f"agici-{uuid.uuid4().hex}"
        if not str(folder).isascii():
            raise self._refused(self._roots["data"])
        try:
            with self._record.open("a", encoding="ascii") as record:
                record.write(f"{folder.name}\n")
            folder.mkdir()
            make_private(folder)
            for name, root in self._roots.items():
                _winapi.CreateJunction(str(root), str(folder / name))
        except OSError as exc:
            self._remove(folder)
            logger.exception("could not make the links")
            raise self._refused(self._roots["data"]) from exc
        logger.info("the database uses links in %s", folder)
        self._folder = folder
        return folder

    def _refused(self, path: Path) -> LauncherError:
        return LauncherError(
            f"The database cannot use this folder because of the letters in its name:\n{path}\n\n"
            "Install the app in a folder with a plain English name, for example D:\\AGICI. If the "
            "folder above holds your data, set the Windows environment variable AGICI_DATA to "
            "such a folder instead."
        )

    def close(self) -> None:
        """Only after the server has stopped: it works through these links."""

        self._folder = None
        self.remove_leftovers()

    def remove_leftovers(self) -> None:
        """Every folder on record except the one in use."""

        try:
            names = self._record.read_text(encoding="ascii", errors="replace").split()
        except OSError:
            return
        in_use = self._folder.name if self._folder is not None else None
        kept = [
            name
            for name in names
            if _LINK_FOLDER.fullmatch(name)
            and (name == in_use or not self._remove(self._base / name))
        ]
        if kept:
            self._record.write_text("".join(f"{name}\n" for name in kept), encoding="ascii")
        else:
            self._record.unlink(missing_ok=True)

    def _remove(self, folder: Path) -> bool:
        try:
            for name in self._roots:
                link = folder / name
                if os.path.isjunction(link):
                    link.rmdir()
            folder.rmdir()
        except FileNotFoundError:
            return True
        except OSError:
            logger.warning("could not remove the links in %s", folder)
            return False
        return True
