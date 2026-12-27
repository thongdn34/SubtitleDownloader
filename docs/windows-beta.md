# Subframe portable for Windows

The portable edition supports Windows 11 x64 and current stable Google Chrome. Both stable and beta ZIPs include Python and the player dependencies. The stable ZIP has a version such as `0.1.0`. Beta ZIPs have a `-beta.N` suffix. The player runs from an extracted folder under your account, without an installer or administrator access.

## Start the player

1. Download the `Subframe-<version>-windows-x64.zip` and its matching `.zip.sha256` file. In PowerShell, run `Get-FileHash -Algorithm SHA256 -LiteralPath '<ZIP path>'` and compare the hash with the one in the checksum file. [GitHub Releases](https://github.com/thongdn34/SubtitleDownloader/releases)
2. Use **Extract All**. Open the extracted Subframe folder and double-click **Start Subframe.bat**. Keep the terminal window open while you watch. Press Ctrl+C in that window to stop the player.
3. In Chrome, open [Subframe](http://127.0.0.1:8765/) and choose **Try a sample**. Use your regular browser profile for history and offline storage. You can open the same address manually if Windows starts a different default browser.

Direct playback uses Chrome's codecs. For **Use compatibility mode**, obtain a Windows x64 FFmpeg build with the `libx264` and AAC encoders and place `ffmpeg.exe` beside **Start Subframe.bat**. If you previously used compatibility mode, set up FFmpeg before reopening those movies. [FFmpeg Windows downloads](https://ffmpeg.org/download.html#build-windows)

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

To roll back, check the release notes for storage compatibility, stop the new launcher, open the previous launcher, and return to the same Chrome profile and address. Keep your old folder until you've verified both the upgrade and the rollback. If a release changes storage formats, follow its rollback instructions before opening the older version against the library.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| ZIP hash differs | Download the ZIP and checksum from the same release again. Extract only after the hashes match. |
| Launcher closes or cannot find Python | Extract the entire ZIP to a new user-writable folder. In PowerShell in that folder, run `& '.\Start Subframe.bat' --no-open` to see the startup message. |
| The launcher opens an older version or the page cannot connect | Stop other Subframe terminals with Ctrl+C, confirm the extracted version with `& '.\Start Subframe.bat' --version`, and start the launcher again. Open the address shown in the terminal in Chrome. If you use another port, reuse that port to reopen its saved library. |
| Continue watching or Offline is missing | Use a regular Chrome window, the same profile and Windows account, and the exact host and port from the previous install. Check that Chrome allows site storage. Keep the browser's site data and the `%LOCALAPPDATA%\Subframe\Offline` folder. For movies opened by pasted path, verify the original path still exists. |
| Compatibility playback fails | Check that the x64 `ffmpeg.exe` is beside the launcher and `& '.\ffmpeg.exe' -version` runs. Add it to each new extracted folder, then open the movie by its full path and choose **Use compatibility mode**. |
| Subtitle search asks for a key again | Enter a current OpenSubtitles consumer API key. To watch with a subtitle you already have, use **Load subtitle** in the player. |

## Check a release candidate

The **Windows portable** workflow builds the ZIP and SHA-256 file. On Windows Server 2025, its smoke tests launch the extracted package with embedded Python, exercise a captioned sample, and upgrade libraries from the February source version and the published portable beta. The rollback check reopens the history, captions, timing, and offline copies after switching back to that beta. Passing tagged builds attach the tested files to a draft release.

Before publishing, exercise the draft ZIP on a Windows 11 x64 machine or VM with current stable Chrome.

1. **Fresh launch**. Use a standard Windows account without system Python. Verify the checksum, extract into a path containing spaces, double-click the launcher, and play a sample with captions in a fresh Chrome profile. Place a trusted build of `ffmpeg.exe` beside the launcher and check that a local video plays and seeks in compatibility mode.
2. **Upgrade**. In a separate test profile, use the published previous release to save a movie in browser storage and a Stremio stream to disk. Add captions, adjust their timing, and seek to a known position. Switch to the candidate with the same account, profile, and address. Reopen both offline copies from **Home** with the original movie and stream unavailable. Check history, position, caption text, and timing. Repeat from source when supporting a source-to-portable move.
3. **Rollback**. Change the captions and playback position in the candidate. Close it, start the previous version, and verify that both offline copies reopen and the changes are visible. Keep the previous folder until the drill passes.

Record the archive SHA-256, the Windows, Chrome, and FFmpeg versions, which versions you switched between, and the results. [Release runbook](release.md#release-a-portable-windows-zip)
