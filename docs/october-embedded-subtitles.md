# October embedded subtitle playback

No vetted pilot results were available when October work began. We chose the roadmap's suggested embedded playback improvement so viewers with captions already in a local MKV or MP4 can select them without an OpenSubtitles account.

In the desktop player, paste the full local path to an MKV or MP4, open **Embedded subtitles**, choose a track and select **Use track**. Browsed and dropped files offer a shortcut to the path field. The browser file picker exposes the file to the tab, so FFmpeg needs the full path on the same computer. The portable Windows build uses the same FFmpeg installation as compatibility playback.

The player supports embedded SRT, ASS, SSA, WebVTT and MP4 timed text. Image formats such as PGS and VobSub are shown as unsupported. The extracted timed text uses the existing caption display, timing controls, watch history and adjusted SRT export.

FFmpeg reads container headers on demand and converts only the selected text stream. The desktop server uses its two existing FFmpeg slots, allows eight seconds for track discovery and 40 seconds for extraction, and caps extracted subtitle output at 4 MiB. FFmpeg reads the local file with external track references disabled. The tests generate silent video and original caption text locally.
