# Troubleshooting

[Guide contents](README.md)

## Common problems

| Problem | Try this |
|---|---|
| Windows says "unknown publisher" | [What it means and how to check the file](install.md#the-unknown-publisher-warning) |
| Windows blocks the installer and offers no "Run anyway" | Smart App Control is probably on. [Read this](install.md#smart-app-control) |
| The app does not start | Close it, wait a minute and start it again. Then restart the computer. Then look at the logs below |
| Search does not find a stock or a coin | This version has [10 currency pairs](charts.md) and nothing else |
| A chart is empty | It needs [a Tiingo token](keys.md#currency-pairs-tiingo) and the internet. Read the message on the page: it says if the token is wrong or the request limit is reached |
| The price does not move | The currency market is closed at the weekend. The 1D candle is refreshed at most every 15 minutes |
| You cannot buy or sell in a wallet | Practice orders are not in this version |
| "Ollama is not running" | Start Ollama from the Start menu, then check again |
| The AI assistant says it is not connected | It needs [an NVIDIA key](keys.md#research-assistant-nvidia) |
| News is empty | It fills while the app is open and online. Wait half an hour |
| Company figures, the event calendar or economic figures are empty | Normal in this version |
| You were signed out | You are signed out after 30 minutes without use, or 12 hours. Sign in again |
| You forgot the password | Start menu, **Reset A.G.I.C.I. password**. [Step by step](first-run.md#if-you-forget-the-password) |

## Logs

Logs are text files that say what the app did. They are in `%LOCALAPPDATA%\AGICI\logs`. Press the Windows key and R
together, paste that, and press Enter.

| File | What it covers |
|---|---|
| `launcher.log` | Starting, stopping and password reset. Look here first |
| `setup.log` | Creating and updating the database, automatic copies |
| `api.log` | The main program |
| `worker.log` | Background jobs |
| `postgres-start.log`, `database-<weekday>.log` | The database |

Files ending in `.1`, `.2` or `.3` are older.

## Ask for help

[Open an issue](https://github.com/ER404NF/A.G.I.C.I/issues) and say:

- the app version and your Windows version
- what you clicked, what you expected, and what happened
- the last lines of the log that fits

**Before you post, read the text and pictures.** Remove your name, email, folder names with your name, and any key.
