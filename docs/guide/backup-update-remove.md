# Backup, update, remove

[Guide contents](README.md)

Your data is in one folder: `%LOCALAPPDATA%\AGICI`. To open it, press the Windows key and R together, paste that text,
and press Enter.

## Back up

There is no backup button in this version. Copy the folder:

1. Close the app and wait half a minute.
2. Open `%LOCALAPPDATA%` as described above. Copy the whole `AGICI` folder to a USB stick or another drive.

Copy it only while the app is closed, or the copy may be damaged. The copy contains your keys and password file, so keep
it private.

## Restore

Use the same app version that made the copy, or a newer one.

1. Close the app.
2. Rename the current `AGICI` folder to `AGICI-old`.
3. Put your copy in its place, with the name `AGICI`.
4. Start the app. When all is well, delete `AGICI-old`.

## Update

The app does not look for updates by itself. In **Settings**, **About**, press **Check for updates** to ask GitHub for the
newest version. To hear about new versions, click **Watch**, **Custom**, **Releases** on
the [GitHub page](https://github.com/ER404NF/A.G.I.C.I).

1. Make a backup.
2. Download the new installer and [check it](install.md#check-the-file).
3. Run it. It closes the app and replaces the program. Your data stays.

If an update changes the database, the app first saves a copy in the `backups` folder. It keeps the last three. Going
back to an older version after such an update may not work, so keep your own backup.

## Remove

1. Open Windows **Settings**, **Apps**, **Installed apps**.
2. Find **A.G.I.C.I.**, open the "..." menu and choose **Uninstall**.
3. It asks whether to delete your data too. The default is **No**, which keeps it.

If you kept the data and want it gone later, delete the `AGICI` folder. This cannot be undone. Ollama and its models are
separate: see [Local AI](ai.md#install-ollama-and-a-model). You can also cancel your keys on each provider's website.

Next: [Troubleshooting](troubleshooting.md)
