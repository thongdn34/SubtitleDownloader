# Subframe year-end review

## Release scope

| Month | Delivered |
| --- | --- |
| May | Two-point subtitle drift correction shares timing with adjusted SRT export. Caption size and contrast preferences and player keyboard controls are available in both editions. |
| June | Missing browser and Stremio copies, full browser or desktop storage, and interrupted saves have distinct recovery paths. Existing history and selected captions survive recovery. |
| July | Home supports title search, source filters and title or recent sorting. The browser test seeds 1,000 items and verifies that each page reads only its thumbnails. |
| August | Version 1 JSON backups cover preferences, history, and selected track settings. Import supports a fresh profile and relinking a moved movie. A matching caption restores saved timing without importing caption text. |
| September | Bounded search metadata reuse follows provider cache directives. Outcome counts, latency buckets, and quota errors are available without logging request details. |
| October | The desktop player can select text tracks embedded in local MKV and MP4 files and export adjusted SRT. The fallback choice came from the roadmap because completed pilot observations were unavailable. |
| November | Versioned stable Windows packaging, Chrome checks across the supported platforms, and an upgrade and rollback rehearsal from the published portable beta. |
| December | Integrated release and verification, along with a review of available usage, support and reliability signals. |

## Evidence

- The April fixture benchmark measured 13 of 13 top-three matches in both editions, up from 4 of 13 in March. It covers synthetic cases and does not measure the live OpenSubtitles catalog. [Matching benchmark](april-matching-benchmark.md)
- The September replay reduced upstream calls per match from 2 to 1 across an initial and repeated successful search when the fixture explicitly permitted caching. No live provider quota or latency measurements were available for January. [Provider replay and instrumentation](september-provider.md)
- The repository's 14-day traffic snapshot showed 1 view and 129 clone operations from 66 unique cloners. The published portable beta ZIP showed 4 downloads at the time of review. These counts can include automation and repeated downloads. Captioned playback and retention cannot be inferred from them.
- The repository tracker contained no issues in the accessible snapshot. No pilot completion data or support records outside the tracker were available for review.
- The first Windows packaging run built the archive but the smoke harness failed before launch due to a Windows environment lookup. The next run hit a Windows test cleanup error. The follow-up isolated its extracted test folders and both tests passed. [Original run](https://github.com/thongdn34/SubtitleDownloader/actions/runs/52074917712) · [Passing verification](https://github.com/thongdn34/SubtitleDownloader/actions/runs/52075535959)

## Next investment

Prioritize a small captioned-playback pilot on clean Windows 11 and the hosted player. Record first-run completion, first-frame timing, offline resume, and opt-in provider outcome buckets. The existing fixture coverage can detect regressions while this pilot identifies the platform or provider improvements that would serve actual users. There is insufficient usage and support evidence to choose another desktop platform or provider yet. [Pilot procedure](february-pilot.md) · [Release checks](release.md)
