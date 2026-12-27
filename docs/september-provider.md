# OpenSubtitles reliability

Subframe keeps verified public search metadata in a small in-memory cache when OpenSubtitles explicitly allows caching. Entries expire within 60 seconds and are isolated to the effective key, account session, provider tier, and query. Downloads, sign-ins, redirects, failures, quotas, and private or uncacheable responses go through the normal network path. The cache stores an allowlist of ranking fields. Credentials and signed download links are excluded.

Cloudflare logs record an outcome, request count, cache hits, quota responses, and latency buckets. On desktop, set `SUBFRAME_PROVIDER_METRICS=1` to emit the same fields to stderr. These records exclude request URLs and values such as file names, hashes, titles, and credentials. The visual retry remains user-initiated and honors valid delay and date forms of Retry-After.

| Checkout and route | Initial upstream calls | Repeat upstream calls | Calls per match across both | Initial replay | Repeat replay |
| --- | ---: | ---: | ---: | ---: | ---: |
| January desktop | 2 | 2 | 2.0 | 51.7 ms | 52.4 ms |
| January hosted | 2 | 2 | 2.0 | 61.1 ms | 44.1 ms |
| September desktop | 2 | 0 | 1.0 | 58.6 ms | 0.5 ms |
| September hosted | 2 | 0 | 1.0 | 61.3 ms | 1.0 ms |

The replay used a hash miss and one successful title result. Each mocked upstream request waited 20 ms and returned a public cache directive. The wall-clock figures are a single local replay and include application overhead. January measured browser result rendering with fixture data and has no live provider latency or quota sample. The new instrumentation can measure those outcomes when pilot traffic is available.

Run `scripts/provider_replay.py JANUARY_CHECKOUT CURRENT_CHECKOUT` with the project Python dependencies and Node installed. Use commit `2a21838` for January. The replay uses fixtures and test credentials.
