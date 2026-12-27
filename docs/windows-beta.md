# Subframe portable Windows beta

The beta supports Windows 11 x64 and current Google Chrome. It includes Python and the player dependencies. It runs from an extracted folder under your account, without an installer or administrator access.

## Start the player

1. Download the Windows x64 ZIP and its checksum from [GitHub Releases](https://github.com/thongdn34/SubtitleDownloader/releases). In PowerShell, run `Get-FileHash` with the ZIP path and compare the SHA-256 hash with the accompanying `.zip.sha256` file.
2. Use **Extract All**. Open the extracted Subframe folder and double-click **Start Subframe.bat**. Keep the terminal window open while you watch. Press Ctrl+C in that window to stop the player.
3. In Chrome, open [Subframe](http://127.0.0.1:8765/) and choose **Try a sample**. Use your regular browser profile for history and offline storage. You can open the same address manually if Windows starts a different default browser.

Direct playback uses Chrome's codecs. For **Use compatibility mode**, obtain a Windows x64 FFmpeg build with the `libx264` and AAC encoders via the [FFmpeg Windows downloads](https://ffmpeg.org/download.html#build-windows) and place `ffmpeg.exe` beside **Start Subframe.bat**. The Python source install has its own FFmpeg. If you previously used compatibility mode, set up FFmpeg before reopening those movies in the beta.

If you already run Subframe on another port, keep using it. For example, open PowerShell inside the extracted folder and run the following command.

~~~powershell
& '.\Start Subframe.bat' --port 8766
~~~

## Upgrade or roll back

1. Let any saves finish, close Subframe tabs, and stop the old Subframe terminal with Ctrl+C. Leave the old installation folder and your browser data in place.
2. Extract the new ZIP into a **separate folder**. If you added `ffmpeg.exe`, copy it beside the new launcher. If you use a `config.json` file to set the initial subtitle language, copy that setting to `app\config.json` in the new folder. Copy only the language setting.
3. Start the new launcher as the same Windows user. Use the same Chrome profile and exact address you used before. `http://localhost:8765` and `http://127.0.0.1:8765` have separate browser libraries. If your previous address used `localhost`, open that address manually.
4. On **Home**, reopen a movie under **Continue watching** and another under **Offline**. Check the saved position, captions and timing. Leave any original media referenced by pasted paths at their existing paths.

History, saved captions and browser offline copies stay in Chrome's site data. Saved Stremio copies stay in `%LOCALAPPDATA%\Subframe\Offline`. Keep both locations when changing versions. OpenSubtitles sign-in and keys are session-only, so enter them again when you need to search.

To roll back, stop the new launcher, open the previous launcher, and return to the same browser address. Review the release notes for storage changes before rolling back a future version. Keep your old folder until you've verified the upgrade.

## Check a release candidate

The **Windows portable beta** workflow builds the ZIP and SHA-256 file. Its smoke tests start the extracted launcher with Python removed from `PATH`, exercise a captioned sample, and reopen an existing browser copy and a desktop offline copy after switching from the February source version. Tagged builds that pass create a draft prerelease.

Before publishing the draft, download its ZIP onto a clean Windows 11 x64 machine or VM as a standard user with Chrome and no system Python. Verify the checksum, extract the ZIP to a path containing spaces, double-click the launcher, and play the sample with captions. Close the launcher and test reopening an existing library from the previous version, including browser and Stremio offline copies. If you use compatibility mode, add FFmpeg and check that it plays a local video. Record the archive version, Windows and Chrome versions, and results in the release notes before publishing.
