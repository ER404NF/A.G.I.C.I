# Security

## Report a security hole

Please **do not** open a public issue for it. Report it privately on GitHub:

1. Open <https://github.com/ER404NF/A.G.I.C.I/security/advisories/new>. You need a free GitHub account.
2. Say what you found, how to repeat it, which version you used, and what could happen.
3. Click **Submit report**. Only you and the maintainers can read it.

If that page does not open, open a normal issue that says only "I have a private security report", without details.

This is a small project in spare time, so we cannot promise a reply time. We will tell you when it is fixed and thank
you by name if you want that. We cannot pay for reports.

## Supported versions

Only the newest release gets fixes.

## What matters most

- Anything that shows or leaks a key, password or session, for example in a log, an error or a saved file
- A way for another website, or another computer on the network, to control the app or read its data
- A way around the sign-in
- An AI feature that can place an order, change a limit or read a key
- Anything that makes the app place a real order. This must be impossible.
- A problem in the installer or the release files

## Good to know

- Never put a real key or password in a report. Replace it with `XXXX`.
- The app is built for one person on one computer. Putting it on the internet is not supported.
- Anyone who can use your Windows account can read the app's data folder.

## For people and AI tools that change the code

[`spec/SECURITY.md`](spec/SECURITY.md) and [`AGENTS.md`](AGENTS.md) hold the internal rules. Read them before you change
anything that touches keys, sign-in or orders.
