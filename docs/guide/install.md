# Install

[Guide contents](README.md)

You need 64-bit Windows 10 (version 1809 or newer) or Windows 11, and an internet connection. You do not need
administrator rights.

## Download

1. Open the [latest release](https://github.com/ER404NF/A.G.I.C.I/releases/latest).
2. Under **Assets**, click `AGICI-Setup-0.1.0.exe`. The number changes with each version.
3. Click `SHA256SUMS.txt` too. You need it for the check below.

Download the app only from that page.

## The "unknown publisher" warning

Windows warns about programs that have no digital signature, and about new programs few people have downloaded.
A.G.I.C.I. is not signed yet. The warning does not say the file is harmful. It also does not say it is safe. So check
the file first.

## Check the file

1. Open the folder with the download.
2. Right-click an empty spot and choose **Open in Terminal**. On Windows 10, hold Shift, right-click, and choose **Open
   PowerShell window here**.
3. Type this and press Enter:

   ```powershell
   Get-FileHash .\AGICI-Setup-0.1.0.exe
   ```

4. Open `SHA256SUMS.txt` with Notepad and compare the long code. It must be the same. Capital and small letters do not
   matter.

If the codes differ, delete the file and download it again. If they still differ, do not run it, and
[tell us](https://github.com/ER404NF/A.G.I.C.I/issues).

A matching code means you have the same file that is on our GitHub page. If you use the GitHub command-line tool, you
can also check that GitHub built the file from our source code:

```powershell
gh attestation verify AGICI-Setup-0.1.0.exe --repo ER404NF/A.G.I.C.I
```

## Run it

1. Double-click the installer.
2. If a blue "Windows protected your PC" window appears, click **More info**, then **Run anyway**.
3. Follow the steps. A desktop shortcut is optional.

The program goes to `%LOCALAPPDATA%\Programs\AGICI`. Your data goes to `%LOCALAPPDATA%\AGICI`.

### Smart App Control

Some Windows 11 computers have
[Smart App Control](https://support.microsoft.com/windows/smart-app-control-faq-285ea03d-fa88-4d56-882e-6698afdb7003)
switched on. It blocks unsigned programs, and Microsoft gives no way to allow a single one. We do not advise turning it
off just for this app. Please wait for a signed version.

Next: [First run](first-run.md)
