"""The desktop launcher (ADR-0103): a separate program that supervises the API.

``pythonw -I -m agici_desktop`` starts the bundled PostgreSQL, the API and the workers, opens the
app window and stops everything when it closes. It is not part of ``trading_platform`` and nothing
there imports it: starting processes is this package's job and must stay out of reach of the
program that answers requests. The API can tell the launcher one thing only, by its exit status:
75 means "start me again".

Windows only. ``processes.py`` is the one module that starts processes; every command is a fixed
argument list made from the install layout and values the launcher itself chose.
"""
