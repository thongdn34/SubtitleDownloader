# Support matrix and release runbook

## Supported configurations

| Edition | Release target | Verification |
| --- | --- | --- |
| Hosted player | Current stable Google Chrome on Windows 11 x64 and macOS on Apple silicon. Use a regular browser profile for offline storage. | Chrome smoke tests run against the built Pages site on Ubuntu. The January reference run used Chrome on macOS arm64. |
| Desktop player from source | Windows 11 x64, Python 3.12, current stable Google Chrome, and the bundled FFmpeg. | The Windows Server 2025 CI job checks the same x64 Python and browser stack, the real Waitress server, FFmpeg, and offline resume. macOS arm64 is a development test environment for the desktop server. |
| Portable desktop beta | Windows 11 x64, current stable Google Chrome, and embedded Python 3.14. Compatibility playback uses a separately supplied FFmpeg. | The portable workflow tests the extracted archive and a source-to-portable upgrade on Windows Server 2025. Test the candidate on clean Windows 11 before publishing. |
| Command line | Python 3.12 on Windows x64 for the batch downloader. | The CLI suite checks runtime credentials, matching, and download behavior through provider fixtures. |

Edge, Firefox, Safari, mobile browsers, and other desktop platforms are best-effort environments. The Windows runner checks the application stack on Windows Server. Use a clean Windows 11 machine to check the launcher when publishing a desktop release.

| Playback path | Reference coverage |
| --- | --- |
| Direct browser playback | MP4 with H.264 video and AAC audio, and WebM with VP9 video and Opus audio. The hosted baseline generates both clips and checks for a decoded frame. |
| Desktop compatibility mode | FFmpeg produces H.264/AAC in fragmented MP4. Tests check seeking and transcoding through Waitress while a local Stremio save runs. |
| Additional input formats | MKV, MOV, AVI, WMV, M4V, and different codec profiles in MP4 or WebM depend on the browser or the desktop FFmpeg build. Retest representative files before promising a broader matrix. |
| Offline playback | Browser copies require persistent site data and available space. Desktop Stremio copies require available disk space. Tests cover upgrade data, saved captions, and reopening with the network disconnected. |

## Release checklist

1. Confirm **Test and build** and **Windows desktop smoke tests** passed for the release commit. Review skipped tests if any. On `main`, the deployment job runs after both jobs pass. [GitHub Actions workflow](../.github/workflows/cloudflare-pages.yml)
2. Audit the resolved dependencies and record the exact FFmpeg version reported on each tested platform. Compare native FFmpeg versions with upstream advisories. The Python package scan covers the wrapper package and its Python dependencies. Review the separate Three.js inventory when changing the vendored file. [FFmpeg security releases](https://ffmpeg.org/security.html)
3. Run the hosted baseline on a local Pages build. Review first-frame and offline-resume timing against the reference machine. Run the waiting and returning browser paths from the rollback drill after changes to the service worker or IndexedDB schema. [January measurements](january-baseline.md)
4. For a desktop release, test a clean Windows 11 install and an existing `.venv`. Check that the launcher refreshes updated requirements, that compatibility playback opens a video, and that saved movies and captions reopen. Record the Windows version, browser version, and actual FFmpeg binary version.
5. Record the currently serving Pages deployment and the private limiter Worker version from Cloudflare before publishing. After deployment, check the production landing page, the player, and a request without credentials to `/api/search`. That request should return HTTP `401`. Verify a returning browser profile after any service-worker change. [Production player](https://subframe-player.pages.dev/player)

Use the local checks from the repository root. Chrome, Node, and uv need to be available.

```sh
uv run --python 3.12 --no-project --with-requirements requirements.txt --with pytest --with playwright python -m pytest -q
node --test tests/cloudflare.test.mjs
uv run --script cloudflare/build.py
npx --yes wrangler@4.177.0 pages dev --config wrangler.jsonc --config cloudflare/rate-limiter.jsonc --ip 127.0.0.1 --port 8788
```

With Wrangler running, execute the baseline in a second terminal. Search requests in this browser benchmark use fixture responses. The built-site smoke tests exercise the actual Pages Function and limiter separately.

```sh
uv run --python 3.12 --no-project --with-requirements requirements.txt --with playwright python scripts/hosted_baseline.py --runs 10
```

```sh
uv run --python 3.12 --no-project --with-requirements requirements.txt --with 'Jinja2==3.1.6' --with 'pip-audit==2.10.1' pip-audit --local --progress-spinner off
uv run --python 3.12 --no-project --with-requirements requirements.txt python -c 'from imageio_ffmpeg import get_ffmpeg_exe; import subprocess; subprocess.run([get_ffmpeg_exe(), "-version"], check=True)'
```

For the vendored Three.js audit, use a temporary npm project with the exact `three` version in `static/vendor`, run `npm install --package-lock-only --ignore-scripts`, and run `npm audit --omit=dev` there. Python and npm reports reflect the advisory data available at the time of the review.

Use the default environment to inventory the wheel’s bundled FFmpeg. To compare with a newer trusted system build, set `IMAGEIO_FFMPEG_EXE` to the full executable path and rerun the Waitress and compatibility tests. Record which build each run used.

## Build a portable Windows beta

Use uv and Git from the repository root. The build downloads the pinned Windows x64 embeddable runtime and checks its SHA-256. It resolves Windows wheels from `requirements.txt`, records their versions and hashes in `app/requirements.lock`, and packages the app and its static assets. uv can assemble the ZIP on macOS or Linux. To run it, use Windows x64.

~~~sh
uv run --python 3.12 --no-project python scripts/build_windows_portable.py 0.1.0-beta.1
~~~

The ZIP and its checksum are written to `artifacts/windows/`. Once the Windows checks pass for a release commit, push an annotated tag such as `desktop-v0.1.0-beta.1` for that commit. The **Windows portable beta** workflow uses the tag to name the archive and creates a draft GitHub prerelease after the artifact smoke tests pass. Complete the clean Windows 11 and upgrade checks before publishing the draft. Increment the beta version for each new candidate. [Portable beta release checks](windows-beta.md#check-a-release-candidate)

## Pages rollback drill

Rehearse on macOS or Linux with two commits that produce distinct hosted app shells. The script builds both revisions in temporary directories, runs the candidate first, and then serves the previous build on the same loopback origin. It checks a fresh profile and a returning profile with a saved movie and captions. It also makes a missing-key request through the local Pages Function and limiter.

```sh
uv run --python 3.12 --no-project --with-requirements requirements.txt --with playwright python scripts/rehearse_pages_rollback.py 0aa8d22 49a2994
```

For an actual rollback, use **Cloudflare → Workers & Pages → subframe-player → Deployments**. Select **Rollback to this deployment** on a known-good production deployment. Cloudflare accepts retained, successful production deployments as rollback targets. [Cloudflare Pages rollback documentation](https://developers.cloudflare.com/pages/configuration/rollbacks/)

The private `subframe-subtitle-limiter` Worker has its own deployment history. If the incident involves the Worker, restore a compatible version from its deployment history. For CLI access, use `wrangler deployments list --config cloudflare/rate-limiter.jsonc` to find the version and `wrangler rollback VERSION_ID --config cloudflare/rate-limiter.jsonc` to restore it. [Cloudflare Workers rollback documentation](https://developers.cloudflare.com/workers/versions-and-deployments/rollbacks/)

Verify the production URL from a fresh profile and from a profile with an existing saved video. In the returning profile, close all Subframe tabs and reopen the player so the restored service worker can activate. Preserve browser site data so IndexedDB and offline copies remain available. When crossing an IndexedDB schema change, verify compatibility with the newer database during rehearsal before selecting the older build as a rollback target.

For a public smoke check, issue one same-origin `POST /api/search` with `X-Subframe: 1`, `Content-Type: application/json`, and the body `{}`. HTTP `401` confirms the function reached its key validation with the limiter available. This check uses no provider key or quota.
