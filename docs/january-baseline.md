# January 2027 release baseline

Recorded on 2026-12-27 against the January working tree based on `49a2994`. The reference machine was a MacBook Pro with Apple M4 Pro, 24 GB RAM, macOS arm64, Python 3.12, and Chrome `159.0.8154.113`. Wrangler served both the Pages Function and its limiter on loopback. [How to repeat the baseline](release.md#release-checklist)

## Reference timings

| Scenario | Successful runs | Median | p95 |
| --- | ---: | ---: | ---: |
| Open MP4 with H.264/AAC and reach the first decoded frame | 10/10 | 53 ms | 65 ms |
| Open WebM with VP9/Opus and reach the first decoded frame | 10/10 | 53 ms | 55 ms |
| Search and render a result with a fixture response | 10/10 | 65 ms | 66 ms |
| Reload with networking disabled, restore captions, and reach a decoded frame | 10/10 | 90 ms | 123 ms |

The playback clips are generated 640×360, two-second media. Each run uses a fresh browser context. These figures are a local regression reference. Production traffic, real OpenSubtitles latency, and performance on Windows 11 hardware still need pilot measurements. With ten runs, the p95 here is the largest observed time.

## Failure and recovery cases

| Area | Exercised failure | Observed response |
| --- | --- | --- |
| Playback | Unreadable MP4 | Player displayed its browser playback error. |
| Search | Fixture `429` and `502` | Player displayed the quota and availability messages. Hosted smoke tests also verified an actual local limiter `429` and `Retry-After` header. |
| Offline | Reopened a browsed movie without a saved copy | Player asked the viewer to browse for the original file. |
| Deployment | Prior deployment required the Workers Scripts permission | The retry passed after the token permission was updated. [GitHub Actions run](https://github.com/thongdn34/SubtitleDownloader/actions/runs/51953575291) |

These are verified failure cases for triage. Their frequency among production users is unmeasured. During the first pilot, track counts for format or codec errors, provider quota or availability, and missing or evicted offline copies. Record outcome codes and timing buckets. Keep movie metadata and credentials in their existing application paths.

## Dependency review

- `pip-audit` reported zero known vulnerabilities for the resolved Python environment. The release review covered Flask `3.1.3`, Werkzeug `3.1.9`, Waitress `3.0.2`, Requests `2.34.2`, pysubs2 `1.9.1`, charset-normalizer `3.5.3`, Jinja2 `3.1.6`, and imageio-ffmpeg `0.8.2`.
- `npm audit` reported zero known vulnerabilities for vendored Three.js `0.164.1` in a temporary project.
- Updated imageio-ffmpeg from `0.6.0` to `0.8.2`. The macOS arm64 binary reported FFmpeg `9.0` at runtime. The Linux x64 and Windows x64 wheel archives identify their binaries as `9.0.2`. The release workflow now prints each runner’s actual binary version. FFmpeg upstream also publishes newer releases, so continue reviewing FFmpeg advisories independently of the Python scan. [Wheel distribution](https://pypi.org/project/imageio-ffmpeg/0.8.2/) · [FFmpeg releases](https://ffmpeg.org/download.html) · [FFmpeg security releases](https://ffmpeg.org/security.html)
- All 62 Python and Chrome tests passed with the bundled macOS FFmpeg selected. The three playback and Waitress checks also passed with system FFmpeg `9.1` selected through `IMAGEIO_FFMPEG_EXE`.

## Rollback rehearsal

The isolated Pages rehearsal ran `49a2994` first and restored `0aa8d22` on the same loopback URL. A clean profile loaded the older shell and its Pages Function returned `401` with the limiter active on a request without a key. A returning profile activated the older service worker after closing its tab, then reopened its saved video and captions offline. The rehearsal used local Wrangler and a disposable browser profile. Production continued serving its existing deployment. [Rehearsal script](../scripts/rehearse_pages_rollback.py)
