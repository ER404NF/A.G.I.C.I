"""Checks on the finished bundle, and the list of DLLs a Windows program needs.

    python bundle.py closure <exe or dll>... --from <folder>  print the DLLs of <folder> they need
    python bundle.py check <bundle root> [--forbid <text>]... fail when a needed DLL is not shipped,
        a private file is inside, or a file contains a forbidden text (this computer's folder names)

Standard library only. Files are parsed, never loaded or run.
"""

import argparse
import struct
import sys
from pathlib import Path

# Part of every Windows 10/11 installation (the C runtime "ucrtbase" and its api-ms-win-crt-* names
# have been a Windows component since Windows 10). The Visual C++ runtime (vcruntime140*, msvcp140*)
# is NOT part of Windows and must therefore be in the bundle.
WINDOWS = {
    "advapi32", "bcrypt", "bcryptprimitives", "cabinet", "cfgmgr32", "combase", "comctl32",
    "comdlg32", "crypt32", "dbghelp", "dnsapi", "gdi32", "imm32", "iphlpapi", "kernel32",
    "kernelbase", "msi", "mswsock", "ncrypt", "netapi32", "normaliz", "ntdll", "ole32", "oleaut32",
    "pathcch", "pdh", "powrprof", "propsys", "psapi", "rpcrt4", "rstrtmgr", "sechost", "secur32",
    "setupapi", "shell32", "shlwapi", "synchronization", "ucrtbase", "user32", "userenv", "uxtheme",
    "version", "wbemuuid", "webservices", "winhttp", "wininet", "winmm", "wintrust", "wldap32", "ws2_32", "wsock32",
}  # fmt: skip


def imports(path: Path) -> set[str]:
    """Lower-case DLL names in the import and delay-import tables."""
    data = path.read_bytes()
    if data[:2] != b"MZ":
        return set()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe : pe + 4] != b"PE\0\0":
        return set()
    section_count, optional_size = (
        struct.unpack_from("<H", data, pe + 6)[0],
        struct.unpack_from("<H", data, pe + 20)[0],
    )
    optional = pe + 24
    directories = optional + (112 if struct.unpack_from("<H", data, optional)[0] == 0x20B else 96)
    sections = [
        struct.unpack_from("<IIII", data, optional + optional_size + 40 * i + 8) for i in range(section_count)
    ]

    def offset(rva: int) -> int:
        for virtual_size, address, raw_size, raw in sections:
            if address <= rva < address + max(virtual_size, raw_size):
                return raw + rva - address
        raise ValueError(f"{path}: address {rva:#x} is outside every section")

    def name(rva: int) -> str:
        start = offset(rva)
        return data[start : data.index(b"\0", start)].decode("ascii").lower()

    found = set()
    # (directory number, record size, position of the name inside a record)
    for number, record, field in ((1, 20, 12), (13, 32, 4)):
        rva = struct.unpack_from("<I", data, directories + 8 * number)[0]
        if not rva:
            continue
        position = offset(rva)
        while name_rva := struct.unpack_from("<I", data, position + field)[0]:
            found.add(name(name_rva))
            position += record
    return found


def closure(start: list[Path], folder: Path) -> set[Path]:
    available = {p.name.lower(): p for p in folder.iterdir() if p.suffix.lower() == ".dll"}
    needed: set[Path] = set()
    queue = list(start)
    while queue:
        for dll in imports(queue.pop()):
            if dll in available and available[dll] not in needed:
                needed.add(available[dll])
                queue.append(available[dll])
    return needed


def is_windows(dll: str) -> bool:
    return dll.startswith(("api-ms-win-", "ext-ms-")) or dll.rsplit(".", 1)[0] in WINDOWS


def check(root: Path) -> list[str]:
    problems = []
    programs = [p for p in root.rglob("*") if p.suffix.lower() in {".exe", ".dll", ".pyd"}]
    python = root / "runtime" / "python"
    site = python / "Lib" / "site-packages"
    pgsql = root / "runtime" / "pgsql"
    # wheels repaired by delvewheel keep their DLLs in <package>.libs and register that folder
    wheel_folders = [p for p in site.glob("*.libs") if p.is_dir()]
    for program in programs:
        folders = [program.parent]
        if python in program.parents:
            folders += [python, python / "DLLs", *wheel_folders]
        elif pgsql in program.parents:
            folders.append(pgsql / "bin")
        present = {f.name.lower() for folder in folders for f in folder.iterdir()}
        if pgsql in program.parents:
            present.add("postgres.exe")  # server modules link back to the running server
        for dll in sorted(imports(program)):
            if dll not in present and not is_windows(dll):
                problems.append(f"{program.relative_to(root)} needs {dll}")
    print(f"checked {len(programs)} program files")
    return problems


def private_files(root: Path) -> list[str]:
    """Settings, secrets, logs and databases never belong in the bundle."""
    names = {".env", "settings.env", "secrets", "postgres-data", "postgres_password", ".git", "node_modules"}
    return [
        f"private or unwanted: {p.relative_to(root)}"
        for p in root.rglob("*")
        if p.name.lower() in names or p.name.lower().startswith(".env.") or p.suffix.lower() == ".log"
    ]


def forbidden_texts(root: Path, texts: list[str]) -> list[str]:
    patterns = set()
    for text in filter(None, texts):
        for spelling in {text, text.replace("\\", "/"), text.replace("\\", "\\\\")}:
            patterns |= {spelling.lower().encode("utf-8"), spelling.lower().encode("utf-16-le")}
    problems = []
    for path in (p for p in root.rglob("*") if p.is_file()):
        data = path.read_bytes().lower()
        if any(pattern in data for pattern in patterns):
            problems.append(f"contains a folder name of the build computer: {path.relative_to(root)}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("closure")
    one.add_argument("start", nargs="+", type=Path)
    one.add_argument("--from", dest="folder", type=Path, required=True)
    two = commands.add_parser("check")
    two.add_argument("root", type=Path)
    two.add_argument("--forbid", action="append", default=[])
    args = parser.parse_args()
    if args.command == "closure":
        print("\n".join(sorted(p.name for p in closure(args.start, args.folder))))
        return 0
    problems = check(args.root) + private_files(args.root) + forbidden_texts(args.root, args.forbid)
    print("\n".join(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
