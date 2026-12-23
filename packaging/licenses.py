"""Write THIRD-PARTY.txt: every third-party component in the bundle, its licence and its text.

    python licenses.py --root <bundle> --source <project export> --out <file>

It reads what is really bundled: the installed Python packages, the packages behind the production
web build, PostgreSQL and CPython. It fails when a licence
does not allow redistribution in this app or is not known, so a new dependency cannot slip in.
Standard library only.
"""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from email.parser import Parser
from pathlib import Path

TEXTS = Path(__file__).resolve().parent / "license-texts"
RULE = "=" * 100

# Permissive licences: keep the notice, nothing else to do.
PERMISSIVE = {
    "0BSD", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "BSL-1.0", "CC0-1.0",
    "CDLA-Permissive-2.0", "ISC", "MIT", "MIT-0", "PSF-2.0", "Python-2.0", "PostgreSQL",
    "Unicode-3.0", "Unlicense", "Zlib", "bzip2-1.0.6", "blessing", "MIT-CMU",
    "Apache-2.0 WITH LLVM-exception", "LicenseRef-Microsoft-Distributable-Code",
}  # fmt: skip
# Weak copyleft, allowed because the component is shipped unmodified as separate, replaceable files
# and its source is public. Reviewed by name: a new one must be added here on purpose.
REVIEWED = {
    "certifi": "MPL-2.0",
    "psycopg": "LGPL-3.0-only",
    "psycopg-binary": "LGPL-3.0-only",
    "libintl (GNU gettext)": "LGPL-3.0-or-later",
    "libiconv": "LGPL-3.0-or-later",
}
# Metadata that is not an SPDX expression, as published by the package.
SPELLINGS = {
    "MIT License": "MIT",
    "Apache Software License": "Apache-2.0",
    "Apache License 2.0": "Apache-2.0",
    "Apache License, Version 2.0": "Apache-2.0",
    "Apache 2.0": "Apache-2.0",
    "Apache-2": "Apache-2.0",
    "BSD License": "BSD-3-Clause",
    "BSD": "BSD-3-Clause",
    "ISC License (ISCL)": "ISC",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "Python Software Foundation License": "PSF-2.0",
    "GNU Lesser General Public License v3 (LGPLv3)": "LGPL-3.0-only",
}
LICENCE_FILE = re.compile(r"^(licen[cs]e|copying|notice|copyright|authors|unlicense)", re.I)


@dataclass
class Component:
    group: str
    name: str
    version: str
    licence: str
    url: str = ""
    texts: list[tuple[str, str]] = field(default_factory=list)


def allowed(name: str, expression: str) -> bool:
    """True when one choice of the SPDX expression is permissive, or the component was reviewed."""
    if REVIEWED.get(name) == expression:
        return True
    text = expression.replace("/", " OR ")
    tokens = re.findall(r"\(|\)|[^\s()]+", text)
    position = 0

    def atom() -> bool:
        nonlocal position
        token = tokens[position]
        position += 1
        if token == "(":
            value = either()
            position += 1
            return value
        if position + 1 < len(tokens) and tokens[position] == "WITH":
            token = f"{token} WITH {tokens[position + 1]}"
            position += 2
        return token in PERMISSIVE

    def both() -> bool:
        nonlocal position
        value = atom()
        while position < len(tokens) and tokens[position] == "AND":
            position += 1
            value = atom() and value
        return value

    def either() -> bool:
        nonlocal position
        value = both()
        while position < len(tokens) and tokens[position] == "OR":
            position += 1
            value = both() or value
        return value

    return bool(tokens) and either() and position == len(tokens)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").strip()


def licence_files(folder: Path, recursive: bool = False) -> list[tuple[str, str]]:
    files = folder.rglob("*") if recursive else folder.iterdir()
    return [
        (p.relative_to(folder).as_posix(), read(p))
        for p in sorted(files)
        if p.is_file() and LICENCE_FILE.match(p.name) and p.suffix.lower() not in {".py", ".js", ".ts"}
    ]


def python_packages(site: Path) -> list[Component]:
    found = []
    for info in sorted(site.glob("*.dist-info"), key=lambda p: p.name.lower()):
        meta = Parser().parsestr((info / "METADATA").read_text(encoding="utf-8"))
        name = meta["Name"]
        if name == "trading-platform":
            continue
        classifiers = [
            c.rsplit(" :: ", 1)[-1]
            for c in meta.get_all("Classifier", [])
            if c.startswith("License :: ") and not c.endswith("OSI Approved")
        ]
        short = (meta["License"] or "").strip()
        licence = meta["License-Expression"] or (short if short and "\n" not in short else "")
        if not licence or licence not in SPELLINGS and not allowed(name, licence):
            licence = classifiers[0] if classifiers else licence
        urls = meta.get_all("Project-URL", [])
        home = meta["Home-page"] or (urls[0].split(",", 1)[-1].strip() if urls else "")
        texts = licence_files(info, recursive=True)
        if not texts:  # a few wheels keep the file inside the package
            package = site / name.replace("-", "_").lower()
            texts = licence_files(package) if package.is_dir() else []
        found.append(
            Component("Python packages", name, meta["Version"], SPELLINGS.get(licence, licence), home, texts)
        )
    return found


def npm_packages(source: Path) -> list[Component]:
    web = source / "apps" / "web"

    def listed(*options: str) -> list[tuple[str, dict]]:
        done = subprocess.run(
            ["cmd", "/c", "pnpm", "licenses", "list", "--json", *options],
            cwd=web, capture_output=True, text=True, encoding="utf-8", check=True,
        )  # fmt: skip
        return [(licence, p) for licence, group in json.loads(done.stdout).items() for p in group]

    # Two build tools leave their own code in the output: Tailwind's base styles, Vite's loader.
    tools = [(li, p) for li, p in listed("--dev") if p["name"] in {"tailwindcss", "vite"}]
    found = []
    for licence, package in listed("--prod") + tools:
        for version, path in zip(package["versions"], package["paths"], strict=True):
            found.append(
                Component(
                    "Web packages (npm)",
                    package["name"],
                    version,
                    SPELLINGS.get(licence, licence),
                    package.get("homepage", ""),
                    licence_files(Path(path)),
                )  # fmt: skip
            )
    return sorted(found, key=lambda c: c.name)


def runtimes(root: Path) -> list[Component]:
    def text(*names: str) -> list[tuple[str, str]]:
        return [(name, read(TEXTS / name)) for name in names]

    python, pgsql = root / "runtime" / "python", root / "runtime" / "pgsql"
    version = subprocess.run(
        [str(python / "python.exe"), "-I", "-c",
         "import platform,ssl,sqlite3,pyexpat,zlib;print(platform.python_version(),"
         "ssl.OPENSSL_VERSION.split()[1],sqlite3.sqlite_version,"
         "pyexpat.EXPAT_VERSION.split('_')[1],zlib.ZLIB_RUNTIME_VERSION)"],
        capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    group = "CPython (runtime\\python)"
    found = [
        Component(group, "CPython", version[0], "PSF-2.0", "https://www.python.org",
                  [("LICENSE.txt", read(python / "LICENSE.txt"))]),
        Component(group, "OpenSSL", version[1], "Apache-2.0", "https://www.openssl.org",
                  text("openssl-apache-2.0.txt")),
        Component(group, "SQLite", version[2], "blessing", "https://sqlite.org",
                  [("note", "SQLite is in the public domain.")]),
        Component(group, "Expat", version[3], "MIT", "https://libexpat.github.io", text("expat.txt")),
        Component(group, "zlib", version[4], "Zlib", "https://zlib.net", text("zlib.txt")),
        Component(group, "libffi", "", "MIT", "https://sourceware.org/libffi/", text("libffi.txt")),
        Component(group, "libmpdec", "", "BSD-2-Clause", "https://www.bytereef.org/mpdecimal/",
                  text("mpdecimal.txt")),
        Component(group, "bzip2", "1.0.8", "bzip2-1.0.6", "https://sourceware.org/bzip2/",
                  [("note", "The text is part of the CPython licence above.")]),
        Component(group, "liblzma (XZ Utils)", "", "0BSD", "https://tukaani.org/xz/",
                  [("note", "liblzma is under the BSD Zero Clause License or in the public domain.")]),
    ]  # fmt: skip
    shown = subprocess.run(
        [str(pgsql / "bin" / "postgres.exe"), "--version"], capture_output=True, text=True, check=True
    ).stdout.split()
    group = "PostgreSQL (runtime\\pgsql, the Windows build published by EnterpriseDB)"
    libraries = [
        # name, DLL, licence, home
        ("libintl (GNU gettext)", "libintl", "LGPL-3.0-or-later", "https://ftp.gnu.org/gnu/gettext/"),
        ("libiconv", "libiconv", "LGPL-3.0-or-later", "https://ftp.gnu.org/gnu/libiconv/"),
        ("OpenSSL", "libcrypto", "Apache-2.0", "https://www.openssl.org"),
        ("ICU", "icuuc", "Unicode-3.0", "https://icu.unicode.org"),
        ("LZ4", "liblz4", "BSD-2-Clause", "https://lz4.org"),
        ("Zstandard", "libzstd", "BSD-3-Clause", "https://facebook.github.io/zstd/"),
        ("libxml2", "libxml2", "MIT", "https://gitlab.gnome.org/GNOME/libxml2"),
        ("zlib", "zlib1", "Zlib", "https://zlib.net"),
    ]
    dlls = [p.name.lower() for p in (pgsql / "bin").glob("*.dll")]
    known = ("libpq", "libssl", "icudt", "icuin", "msvcp140", "vcruntime140", *(x[1] for x in libraries))
    if unknown := [d for d in dlls if not d.startswith(known)]:
        raise SystemExit(f"PostgreSQL brings libraries this script does not know: {unknown}")
    found.append(
        Component(group, "PostgreSQL", shown[-1], "PostgreSQL", "https://www.postgresql.org",
                  text("postgresql.txt", "postgresql-libraries.txt", "GPL-3.0.txt", "unicode-3.0.txt"))
    )  # fmt: skip
    for name, dll, licence, home in libraries:
        if any(d.startswith(dll) for d in dlls):
            note = "The text is listed under PostgreSQL above."
            if licence.startswith("LGPL"):
                note += (
                    " Shipped unmodified as its own DLL, which you may replace with your own build."
                    f" Source code: {home}"
                )
            found.append(Component(group, name, "", licence, home, [("note", note)]))
    found.append(
        Component(
            "Microsoft",
            "Visual C++ runtime (vcruntime140*.dll, msvcp140*.dll)",
            "",
            "LicenseRef-Microsoft-Distributable-Code",
            "https://learn.microsoft.com/visualstudio/releases/2026/redistribution",
            [
                (
                    "note",
                    "Unmodified files from the Visual Studio VC\\Redist folder, distributed as part of "
                    "this app under the 'Distributable Code' section of the Visual Studio licence terms.",
                )
            ],
        )  # fmt: skip
    )
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    components = (
        runtimes(args.root)
        + python_packages(args.root / "runtime" / "python" / "Lib" / "site-packages")
        + npm_packages(args.source)
    )
    groups: dict[str, list[Component]] = {}
    for component in components:
        groups.setdefault(component.group, []).append(component)

    lines = [
        "A.G.I.C.I. - third-party software", "",
        "Written by packaging/licenses.py from the files in this version. The list comes first, the",
        "licence texts follow. Identical texts are printed once.", "",
    ]  # fmt: skip
    for group, members in groups.items():
        lines += [group, "-" * len(group)]
        lines += [f"  {c.name} {c.version}".rstrip() + f"  [{c.licence}]  {c.url}".rstrip() for c in members]
        lines.append("")
    printed: dict[str, str] = {}
    bare = []
    for component in components:
        label = f"{component.name} {component.version}".strip()
        lines += [RULE, f"{label}  [{component.licence}]", RULE]
        if not component.texts:
            bare.append(label)
            lines += [
                f"The package ships no licence file. Its licence is {component.licence}. {component.url}",
                "",
            ]
            if component.licence == "MIT":
                lines += [read(TEXTS / "MIT.txt"), ""]
        for name, text in component.texts:
            if text in printed:
                lines += [f"{name}: same text as {printed[text]}", ""]
            else:
                if len(text) > 200:
                    printed[text] = f"{label}, {name}"
                lines += [f"--- {name}", "", text, ""]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines), encoding="utf-8", newline="\r\n")

    refused = [
        f"{c.name} {c.version}: {c.licence or 'unknown'}"
        for c in components
        if not allowed(c.name, c.licence)
    ]
    print(f"{len(components)} components, {args.out.stat().st_size // 1024} KB; "
          f"{len(bare)} without a licence file: {', '.join(bare) or '-'}")  # fmt: skip
    if refused:
        print("NOT ALLOWED or not known:\n  " + "\n  ".join(refused))
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
