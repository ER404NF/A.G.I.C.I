"""The API process of the installed app: ``python -m agici_desktop.api_server``.

Address and port come from the settings the launcher made. ``POST /system/restart`` calls the
function placed on the app here: the server ends the normal way and the process exits with 75.
"""

from __future__ import annotations

import asyncio
import socket
import sys

RESTART_EXIT_CODE = 75
_STOP_SECONDS = 10


def open_port(host: str, port: int) -> socket.socket:
    """The port for this process alone. Left to itself the server would use SO_REUSEADDR, which on
    Windows lets a second program take the same port and answer in this one's place."""

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        listener.bind((host, port))
    except OSError:
        listener.close()
        raise
    return listener


def main() -> int:
    from trading_platform.core.config import get_settings

    if sys.platform == "win32":
        # psycopg's async mode cannot run on Windows's default loop (as in trading_platform.cli)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    settings = get_settings()
    if not settings.desktop_mode:
        print("error: this program is started by the desktop launcher")
        return 2
    try:  # before the slow imports: whoever checks the port next finds it taken
        listener = open_port(settings.app_host, settings.app_port)
    except OSError as exc:
        print(f"error: port {settings.app_port} is taken ({exc.strerror})")
        return 1

    import uvicorn

    from trading_platform.main import create_app

    app = create_app(settings)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            loop="none" if sys.platform == "win32" else "auto",
            access_log=False,
            server_header=False,
            timeout_graceful_shutdown=_STOP_SECONDS,
        )
    )
    restart = False

    def request_restart() -> None:
        nonlocal restart
        restart = True
        server.should_exit = True

    app.state.request_restart = request_restart
    server.run(sockets=[listener])
    if not server.started:
        return 1
    return RESTART_EXIT_CODE if restart else 0


if __name__ == "__main__":
    sys.exit(main())
