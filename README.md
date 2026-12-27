# Subframe

Subframe previews local movies with subtitles from OpenSubtitles.com in a hosted browser player or a local desktop server. It shares the movie hash, filename cleanup and ranking functions with the existing command-line downloader. The two tools can run independently.

## Browser version

Open the [hosted Subframe player](https://subframe-player.pages.dev/player) and choose **Try a sample** to see included captions. To start with your own files, choose **Browse** for a video or **Load subtitle file** for an SRT, WebVTT, ASS or SSA file, then pick the matching video. Video decoding and movie hashing happen on your device. **Search subtitles** guides you through adding an OpenSubtitles consumer key when you need one. The Cloudflare Pages Function forwards matching information and credentials to OpenSubtitles. Subtitle downloads count against the provider’s quota.

Visit Home or Player online once so the offline assets can finish caching. Choose **Save offline** to keep a browser copy of a browsed or dropped movie. Sample videos cache individually when you open them. Once a movie shows **Available offline**, you can reopen it in the same browser profile with its saved captions and timing. Available disk space and browser storage settings affect offline use. The browser supports the media codecs installed on your device. Pasted paths, Stremio and FFmpeg compatibility playback are available in the local edition below.

### Deploy a browser build

The Cloudflare workflow runs the Python, Chrome and Node tests on pull requests and pushes to `main`. After checks pass on a push to `main`, it deploys the private rate limiting Worker and then the Pages site. To redeploy the current commit on `main`, rerun its workflow in the repository’s **Actions** tab. [Workflow configuration](.github/workflows/cloudflare-pages.yml)

In GitHub’s **Settings → Environments**, configure `production` for deployments from `main`. Add an environment variable named `CLOUDFLARE_ACCOUNT_ID` and an environment secret named `CLOUDFLARE_API_TOKEN`. The token needs **Cloudflare Pages → Edit** and **Workers Scripts → Edit**, scoped to the account that owns the Pages project. [Cloudflare API tokens](https://dash.cloudflare.com/profile/api-tokens)

From this directory, with Node 22.19+ and uv available, use the following commands. The build renders the shared templates. Wrangler uploads the static assets and the subtitle API to the `subframe-player` Cloudflare Pages project.

```sh
npx wrangler@4 login
uv run --script cloudflare/build.py
npx wrangler@4 deploy --config cloudflare/rate-limiter.jsonc
npx wrangler@4 pages deploy --project-name subframe-player --branch main
```

After building, run `npx wrangler@4 pages dev --config wrangler.jsonc --config cloudflare/rate-limiter.jsonc` to start both services locally. The limiter uses per-IP counters in each Cloudflare location, with thresholds of 6 logins, 40 searches, and 20 downloads per minute. The Pages Function returns a retry time when a request exceeds a threshold. Its application logs record the route, response status, and elapsed time. [Rate limit configuration](cloudflare/rate-limiter.jsonc)

## Start on Windows

For Windows 11 x64, download a portable ZIP from GitHub Releases, extract it, and double-click **Start Subframe.bat**. The ZIP includes Python. The upgrade guide explains how to keep your existing library when switching versions. [GitHub Releases](https://github.com/thongdn34/SubtitleDownloader/releases) · [Windows launch and upgrade guide](docs/windows-beta.md)

### Run from source

Install Python 3.12, then double-click **Start Subframe.bat**. The launcher creates a virtual environment if needed, installs or refreshes dependencies when the requirements change, and opens [Subframe](http://127.0.0.1:8765/). Keep the server running while you use the page. Press Ctrl+C in its terminal to stop it.

For manual setup, run these commands in PowerShell in the project directory.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --open
```

If another application uses port 8765, add `--port 8766` to the last command.
When updating from a running older version, stop that server with Ctrl+C before relaunching. Keep the same browser profile, hostname and port to see your saved library.

## Command-line downloader

After installing the Python dependencies, run `python subtitle_downloader.py` from a terminal. Keep `username` and `movie_folder` in `config.json`, along with optional `language` and `recursive` settings. The downloader prompts for the OpenSubtitles API key and password without echoing them. For unattended runs, supply `SUBFRAME_OPENSUBTITLES_API_KEY` and `SUBFRAME_OPENSUBTITLES_PASSWORD` through the environment.

Remove any legacy `api_key` and `password` fields from your existing `config.json`. The downloader now reads both credentials at run time.

## Home and offline playback

Subframe opens on [How it works](http://127.0.0.1:8765/). Select [Home](http://127.0.0.1:8765/home) to browse your library or [Open Player](http://127.0.0.1:8765/player) to go straight to playback. The Subframe logo returns to the introduction.

On Home, use **Open movie** to browse, its arrow to paste a path, or **Stremio link** to load a stream. Four short, silent sample videos include timed English captions. Click any thumbnail to open Player. After opening a movie, use **Continue watching** to resume or **Samples** to return to the clips.

**Popular on Stremio** shows movies and series from Stremio’s Cinemeta catalog on both the hosted and local Home pages. Choose **Sign in with Stremio**, open **Continue on Stremio** to approve the connection, then return to Subframe. Each suggestion opens its title page in Stremio Web. Subframe verifies the Stremio account directly with Stremio and discards the account key. Access lasts until you sign out of the Home section, refresh, or close the tab.

Keep Subframe running on this computer. Watching offline works without internet or an OpenSubtitles key. Searching for new subtitles still needs internet.

- **Pasted paths** reuse the original file. Leave it at the same path. This is the easiest way to watch large movies without using extra disk space.
- **Browsed and dropped videos** play immediately. Choose **Save offline** to copy the video into IndexedDB. Without a copy, browse for the original to resume with saved captions and progress. Browser storage limits and private mode can affect saved copies.
- **Stremio** saves run one at a time in the desktop app, with up to four active or queued saves. Check progress or cancel from Player. Keep Subframe and Stremio running until **Saved stream** appears. You can reopen the tab while a save is in progress. On Windows these copies live in `%LOCALAPPDATA%\Subframe\Offline`. The desktop storage limit defaults to 40 GiB and reserves 512 MiB of free disk space. Set a different limit with `app.py --offline-quota-gib 60`.
- **History** keeps thumbnails, playback position, and subtitle settings locally. Search by title, filter by source, or sort by title or most recent activity. Choose **Offline** on Home to inspect storage and remove individual offline copies while keeping playback history. The trash icon removes both the entry and its copy. Remove saved streams before clearing site data, since browser data and desktop copies are stored separately.

If the browser removes a copy, reopen the original video to recover its captions and progress, then save it again. If browser storage is full, use **Offline** to remove a copy or free disk space. For a missing Stremio copy, start the original stream in Stremio and reopen the movie from Home. A save interrupted by a desktop restart can start again with **Save offline**. The storage summary shows the space used by unfinished saves. Close all Subframe desktop instances before clearing leftover `.part` files.

### Back up or move your library

On Home, choose **Backup and restore** to review and download a versioned JSON backup of your preferences, watch history, and subtitle settings. Review imported data before restoring it. Existing entries with the same ID keep their current state.

Backups exclude video files, caption text, credentials, file paths, and stream links. After restoring into a new browser profile, open a history entry and choose the original video in its new location. Load the matching subtitle again to reapply its saved timing. Keep your media and caption files separately.

The theme menu remembers Dark, Light or System. The help bubble answers common questions locally. If a support provider is available, set the `SUBFRAME_CHAT_URL` environment variable to its HTTPS chat page to add a live chat link. The viewer stories are illustrative.

## Find and preview a subtitle

1. Choose **Try a sample** to practice with included captions, or open your own video. In the desktop player, you can also paste a full movie path from Windows Explorer.
2. Use **Load subtitle** if you already have a caption file. To find one online, choose a language and press **Search subtitles**. Follow the prompt to get and paste your [OpenSubtitles consumer key](https://www.opensubtitles.com/en/consumers). You can optionally sign in to use your account’s download allowance.
3. The app searches by movie hash first, then by title if there are no usable hash results. It recognizes forms such as `S02E03`, `0x03` and `Special 03`, with specials in season 0. If the filename is too generic to infer a title, enter one in **Search options**. You can also override the season and episode. Overrides are saved with the movie in watch history.
4. Click a subtitle to play it with the movie. Each uncached selection requests a download from OpenSubtitles and can consume quota. The tab caches the last 20 downloaded tracks. Use the sort menu to reorder loaded results or **Load more** for additional pages.
5. Toggle captions with **CC**. The timing controls move captions 0.1 seconds per click. Positive delay shows captions later. Use **Two-point sync** if subtitles gradually drift out of time. Choose **Export SRT** to save the adjusted captions. The download icon next to a provider track still saves its original timing.

**Search options** also let you search up to five languages together and include, exclude, or require hearing-impaired subtitles. Subframe remembers these preferences in the current browser profile. The first visit uses your local configuration language when available, with Vietnamese as the fallback.

**Best match** favors the same video hash, then uses the title, release year, episode and release filename to rank the loaded results. The details under each subtitle show the evidence it matched and flag a different year or episode. Release year helps distinguish remakes while keeping alternate years available. [Matching benchmark](docs/april-matching-benchmark.md)

If a search or preview fails, the results panel shows the recovery action. Update a rejected key, wait for a rate limit or quota to clear, or retry an unavailable service. Use **Load subtitle file** in the panel to continue with a caption file you already have.

Subframe can briefly reuse search metadata when the provider explicitly permits it. Download links, credentials, and failed requests are excluded. [Provider measurements](docs/september-provider.md)

Use **Load subtitle** to open an existing SRT, WebVTT, ASS or SSA file up to 4 MiB. Local preview works offline once dependencies are installed. Preview uses timed text and does not reproduce advanced ASS styling.

In the desktop player, paste the full path to a local MKV or MP4. Open **Embedded subtitles**, choose a text track and select **Use track**. You can adjust its timing and use **Export SRT** just as you would with a subtitle file. Image tracks such as PGS and VobSub appear as unavailable. For the portable Windows build, place FFmpeg beside the launcher. [Embedded playback notes](docs/october-embedded-subtitles.md)

### Correct subtitle drift

1. Open **Two-point sync** after loading a subtitle. The first and last original subtitle times are filled in. Change them if you want to use two different lines far apart.
2. Enter the video time when each line is spoken, or pause at that point and choose **Use playhead**. You can enter seconds or a time such as `01:24:05.250`.
3. Choose **Apply sync**. Subframe lines up both references and adjusts the timing between them. Applying new points resets the manual delay. Use the delay buttons afterwards if you want to shift all cues slightly.

The correction is saved with that subtitle in watch history. **Clear sync** removes the two-point correction. Adjusted SRT export includes both the correction and the current delay.

### Keyboard and caption appearance

Focus the video player to use **Space** or **K** for play and pause, **Left** and **Right** to seek 10 seconds, **M** to mute, **C** to toggle captions, and **F** for fullscreen. Text fields and the seek slider keep their usual keyboard controls.

Open **Caption appearance and shortcuts** below the video to change the caption size or choose higher contrast. The browser profile remembers these choices.

## Stream from Stremio

1. Start playback in the Stremio desktop app, copy its stream link and keep Stremio running.
2. In Subframe, select **Stream**, paste the link and click **Load stream**. You can also paste the link directly in the local movie path field. Press play to watch without an API key.
3. Check the detected title. Enter or correct it if necessary. Choose a language and click **Search subtitles**, or use **Load subtitle** to preview your own file.
4. If the audio or video codec is unsupported, open the **Stremio** menu above the player and choose **Use compatibility mode**. Seeking may take a moment while Stremio buffers. Select **Local file** to return to regular playback.

Subframe accepts local HTTP links of the form `http://127.0.0.1:11470/<40-character info hash>/<file number>`, including a trailing question mark or query parameters. It also accepts `localhost` on port 11470. Other servers, magnet links and Stremio catalog URLs are unsupported.

Subframe relays video through your computer and only saves a stream copy when you select **Save offline**. Stremio handles its own network activity and cache. When you search, Subframe reads up to 64 KiB at each end of the stream to calculate the OpenSubtitles movie hash and falls back to the detected title. Editing the title searches directly by that title. The stream URL and Stremio info hash stay out of OpenSubtitles requests.

## Playback and privacy

The portable beta needs a separate FFmpeg executable for compatibility playback. [FFmpeg setup](docs/windows-beta.md#start-the-player)

- The movie stays on this computer. Browse and drag-and-drop use a browser file URL. Pasted paths use a local stream with byte-range seeking.
- MP4, MKV, AVI, MOV, WMV, WebM and M4V are accepted. Codec support depends on the browser. For unsupported files, paste the full path so Subframe can automatically try FFmpeg. If audio is missing, select **Local playback** and choose compatibility mode. FFmpeg uses local CPU to stream H.264/AAC at up to 720p. The desktop app allows two concurrent FFmpeg operations and reserves separate capacity for their Stremio reads.
- Only the local server receives file paths. OpenSubtitles receives search metadata (language, movie hash or title and episode information), your API key and, if supplied, account authentication. Downloads use the selected subtitle file ID.
- The web app keeps your key and login token in tab memory. Refresh, close the tab or select **Clear key** to forget them.
- The local server listens only on 127.0.0.1. Run it on a trusted computer and do not expose it through a proxy or tunnel.

## Tests

See the [support matrix and release runbook](docs/release.md) for the Windows and hosted checks and the Pages rollback procedure. The [January baseline](docs/january-baseline.md) records the reference measurements and dependency review. The [first-run pilot](docs/february-pilot.md) covers the February onboarding tasks. The [April benchmark](docs/april-matching-benchmark.md) compares subtitle matching in the desktop and hosted players.

The test suite uses sample data and simulated OpenSubtitles responses. It does not use a real API key or download quota. Browser tests run with Playwright and installed Google Chrome. They use a temporary profile and block external browser requests.

```powershell
.\.venv\Scripts\python.exe -m pip install pytest playwright
.\.venv\Scripts\python.exe -m pytest -q
```

The bundled language list comes from the [OpenSubtitles language endpoint](https://api.opensubtitles.com/api/v1/infos/languages). The local font, icons, and 3D renderer are distributed under the [Inter](static/INTER-LICENSE.txt), [Lucide](static/LUCIDE-LICENSE.txt), and [Three.js](static/vendor/THREE-LICENSE.txt) licenses.

Sample footage is adapted from Pexels under the [Pexels license](https://www.pexels.com/license/) with resized video, color adjustments, silent playback and original example captions. The source clips are [Beneath the Stars](https://www.pexels.com/video/857195/), [Chasing the Dawn](https://www.pexels.com/video/3015510/), [The Blue Divide](https://www.pexels.com/video/3571264/) and [Beyond Earth](https://www.pexels.com/video/1851190/).
