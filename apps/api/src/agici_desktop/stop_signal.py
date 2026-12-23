"""``python -m agici_desktop.stop_signal PID...``: Ctrl+Break for hidden programs.

A console signal can only be sent from the same console, and the launcher has none. This helper
borrows each program's console in turn; it is a process of its own because that means giving up
the console one has.
"""

from __future__ import annotations

import sys

from agici_desktop.win32 import send_ctrl_break


def main(arguments: list[str]) -> int:
    results = [send_ctrl_break(int(argument)) for argument in arguments]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
