import assert from "node:assert/strict";
import test from "node:test";
import worker from "../cloudflare/worker.mjs";
import limiter from "../cloudflare/rate-limiter.mjs";
import { adjustedCues, formatTimecode, parseSubtitle, parseTimecode, toSrt, validSyncPoints } from "../static/subtitles.js";
import { describeSubtitleFailure } from "../static/subtitle-recovery.js";
import searchCases from "./fixtures/subtitle-search.json" with { type: "json" };
import { cases, replayHosted } from "../scripts/subtitle_benchmark.mjs";

const origin = "https://subframe.example";
const allowAll = { SUBTITLE_LIMITER: { fetch: async () => new Response(null, { status: 204 }) } };
function post(path, data, headers = {}, env = allowAll) {
  return worker.fetch(new Request(origin + "/api/" + path, {
    method: "POST",
    headers: { Origin: origin, "Content-Type": "application/json", "X-Subframe": "1", ...headers },
    body: JSON.stringify({ key: "test-key", ...data }),
  }), env);
}

test("browser captions retain timing, line breaks, and commas", () => {
  const encode = (text) => new TextEncoder().encode(text);
  for (const input of [
    "1\r\n00:00:01,200 --> 00:00:02,340\r\nHello,\r\nthere",
    "WEBVTT\n\n00:01.200 --> 00:02.340 align:start\nHello,\nthere",
    "[Events]\nFormat: Layer, Start, End, Text\nDialogue: 0,0:00:01.20,0:00:02.34,Hello,\\Nthere",
    "[Events]\nFormat: Marked, Start, End, Text\nDialogue: Marked=0,0:00:01.20,0:00:02.34,Hello,\\Nthere",
  ]) {
    const track = parseSubtitle(encode(input));
    assert.deepEqual(track.cues, [[1.2, 2.34, "Hello,\nthere"]]);
    assert.match(track.srt, /00:00:01,200 --> 00:00:02,340/);
  }
  assert.throws(() => parseSubtitle(encode("no cues")), /No timed captions/);
});

test("adjusted SRT clips crossing cues and drops cues before the start", () => {
  const captions = [[0.02, 0.1, "Drop"], [0.125, 0.54, "Keep\nthe second line"], [1.25, 2, "Keep too"]];
  assert.match(toSrt(captions, 300), /00:00:00,320 --> 00:00:00,400/);
  assert.equal(toSrt(captions, -200), "1\n00:00:00,000 --> 00:00:00,340\nKeep\nthe second line\n\n2\n00:00:01,050 --> 00:00:01,800\nKeep too\n");
  assert.equal(toSrt(captions, -3000), "");
});

test("two-point sync maps cue starts and ends with the same millisecond precision as SRT export", () => {
  const points = [[1000, 0], [11000, 12000]];
  const cues = [[0, 0.5, "Before"], [0.75, 1.5, "Clipped"], [1, 2, "Early"], [11, 12, "Late"]];
  assert.deepEqual([...adjustedCues(cues, 100, points)], [
    [0, 700, "Clipped"], [100, 1300, "Early"], [12100, 13300, "Late"],
  ]);
  assert.equal(toSrt(cues, 0, points),
    "1\n00:00:00,000 --> 00:00:00,600\nClipped\n\n" +
    "2\n00:00:00,000 --> 00:00:01,200\nEarly\n\n" +
    "3\n00:00:12,000 --> 00:00:13,200\nLate\n");
  assert.deepEqual([...adjustedCues([[1, 2, "Early"], [11, 12, "Late"]], 0, [[1000, 1500], [11000, 9500]])], [
    [1500, 2300, "Early"], [9500, 10300, "Late"],
  ]);
});

test("sync fields accept SRT timecodes and reject reversed or incomplete sync points", () => {
  assert.equal(parseTimecode("1:02:03,450"), 3723450);
  assert.equal(parseTimecode("2:04.125"), 124125);
  assert.equal(parseTimecode("14.1"), 14100);
  assert.equal(formatTimecode(14100), "00:00:14.100");
  for (const value of ["", "00:01:60.050", "00:61:05", "-1.0", "1.0009", "bogus"])
    assert.ok(Number.isNaN(parseTimecode(value)));
  for (const points of [[[1000, 5000], [1000, 6000]], [[1000, 5000], [2000, 5000]], [[1000, 5000], [2000, 3000]], [[1, 2]]]) {
    assert.equal(validSyncPoints(points), false);
    assert.equal(toSrt([[1, 2, "Early"]], 100, points), "1\n00:00:01,100 --> 00:00:02,100\nEarly\n");
  }
});

for (const example of searchCases) {
  test(example.case, async (t) => {
    const upstream = t.mock.method(globalThis, "fetch", async () => Response.json({ data: [], total_pages: 3 }));
    const result = await post("search", example.input);
    assert.equal(result.status, example.status ?? 200);
    assert.deepEqual(upstream.mock.calls.map(({ arguments: [url] }) => Object.fromEntries(url.searchParams)),
      example.requests.map(params => Object.fromEntries(new URLSearchParams(params))));
  });
}

for (const example of cases) {
  test("matching benchmark: " + example.case, async () => {
    const result = await replayHosted(worker, example);
    assert.equal(result.status, 200);
    assert.deepEqual(result.requests, example.requests.map(params => Object.fromEntries(new URLSearchParams(params))));
    assert.deepEqual(result.order, example.order);
    assert.equal(result.needsTitle, example.needsTitle ?? false);
    for (const [id, reasons] of Object.entries(example.reasons ?? {}))
      assert.deepEqual(result.reasons[id], reasons);
  });
}

test("hash search falls back to episode title, ranks and deduplicates", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    calls.push(new URL(url));
    assert.equal(init.headers["Api-Key"], "test-key");
    if (url.searchParams.has("moviehash")) return Response.json({ data: [] });
    const attrs = { language: "vi", files: [{ file_id: 4, file_name: "four.srt" }] };
    return Response.json({ total_pages: 2, data: [
      { attributes: attrs }, { attributes: { ...attrs, trusted: true } },
    ] });
  });
  const response = await post("search", { name: "Series.S02E03.1080p.mkv", hash: "1234567890abcdef", language: "vi" });
  assert.equal(response.status, 200);
  const { files, more, method } = await response.json();
  assert.equal(calls.length, 2);
  const [first, second] = globalThis.fetch.mock.calls;
  assert.equal(first.arguments[1].signal, second.arguments[1].signal);
  assert.equal(calls[1].searchParams.get("episode_number"), "3");
  assert.equal(calls[1].searchParams.get("query"), "series");
  assert.equal(method, "title");
  assert.equal(more, true);
  assert.equal(files.length, 1);
  assert.equal(files[0].trusted, true);
});

test("login and download keep credentials on the API host", async (t) => {
  const hosts = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    hosts.push(url.hostname);
    if (url.pathname.endsWith("/login")) return Response.json({ token: "test-token", base_url: "vip-api.opensubtitles.com" });
    if (url.pathname.endsWith("/download")) {
      assert.equal(init.headers.Authorization, "Bearer test-token");
      return Response.json({ link: "https://www.opensubtitles.com/file.srt" });
    }
    assert.deepEqual(init.headers, { "User-Agent": "WindowsSubtitleDownloader v1.0" });
    return new Response("subtitle contents");
  });
  const signedIn = await (await post("login", { username: "user", password: "test" })).json();
  const response = await post("download", { ...signedIn, id: 2 });
  assert.equal(await response.text(), "subtitle contents");
  assert.equal(response.headers.get("Cache-Control"), "no-store");
  assert.deepEqual(hosts, ["api.opensubtitles.com", "vip-api.opensubtitles.com", "www.opensubtitles.com"]);
});

test("hosted API rejects desktop routes, foreign origins and off-site redirects", async (t) => {
  assert.equal((await post("open", { path: "movie.mp4" })).status, 404);
  assert.equal((await post("login", {}, { Origin: "https://unrelated.example" })).status, 403);
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.redirect("https://unrelated.example", 302));
  const response = await post("search", { name: "Film.mp4", language: "en" });
  assert.equal(response.status, 502);
  assert.equal(fetch.mock.callCount(), 1);
});

test("Pages calls the route limiter before OpenSubtitles and handles unavailable limits", async (t) => {
  const upstream = t.mock.method(globalThis, "fetch", async () => Response.json({ token: "unused" }));
  const limits = { limit: t.mock.fn(async () => ({ success: false })) };
  const env = {
    SUBTITLE_LIMITER: { fetch: (url, init) => limiter.fetch(new Request(url, init), { LOGIN: limits }) },
  };
  const login = { username: "fixture-user", password: "fixture-password" };
  const log = t.mock.method(console, "info", () => {});
  const limited = await post("login", login, { "CF-Connecting-IP": "192.0.2.4" }, env);
  assert.equal(limited.status, 429);
  assert.equal((await limited.json()).code, "rate_limited");
  assert.equal(limited.headers.get("Retry-After"), "60");
  assert.deepEqual(limits.limit.mock.calls[0].arguments, [{ key: "192.0.2.4" }]);
  assert.equal((await post("login", login, {}, {})).status, 503);
  assert.equal(upstream.mock.callCount(), 0);
  assert.deepEqual(log.mock.calls.map(({ arguments: [entry] }) => entry.status), [429, 503]);
  assert.deepEqual(log.mock.calls.map(({ arguments: [entry] }) => entry.outcome), ["rate_limited", "service_unavailable"]);
  for (const { arguments: [entry] } of log.mock.calls) {
    assert.equal(entry.providerRequests, 0);
    assert.equal(entry.providerQuotaErrors, 0);
    assert.deepEqual(entry.providerLatencyBuckets, {});
    assert.doesNotMatch(JSON.stringify(entry), /fixture-user|fixture-password|192\.0\.2\.4/);
  }
});

test("provider quota and rejected credentials have distinct recovery codes", async (t) => {
  const responses = [
    Response.json({}, { status: 429, headers: { "Retry-After": "90" } }),
    Response.json({}, { status: 401 }),
    Response.json({}, { status: 401 }),
  ];
  t.mock.method(globalThis, "fetch", async () => responses.shift());
  const input = { name: "Movie.mkv", language: "en" };
  const quota = await post("search", input);
  assert.equal(quota.status, 429);
  assert.equal(quota.headers.get("Retry-After"), "90");
  assert.equal((await quota.json()).code, "provider_quota");
  assert.equal((await (await post("search", input)).json()).code, "invalid_key");
  assert.equal((await (await post("search", { ...input, token: "fixture-token" })).json()).code, "auth_required");
});

test("oversized upstream JSON is discarded", async (t) => {
  const stream = new ReadableStream({
    start(controller) { controller.enqueue(new Uint8Array(1024 * 1024 + 1)); },
  });
  t.mock.method(globalThis, "fetch", async () => new Response(stream));
  const response = await post("search", { name: "Movie.mkv", language: "en" });
  assert.equal(response.status, 502);
  assert.match((await response.json()).error, /too much data/);
});

test("the upstream deadline is reported as a timeout", async (t) => {
  const timer = AbortSignal.timeout;
  const deadline = new AbortController();
  t.mock.method(AbortSignal, "timeout", (ms) => ms === 25000 ? deadline.signal : timer(ms));
  const upstream = t.mock.method(globalThis, "fetch", async (_url, { signal }) => {
    deadline.abort();
    signal.throwIfAborted();
  });
  const response = await post("search", { name: "Movie.mkv", language: "en" });
  assert.equal(response.status, 504);
  assert.equal((await response.json()).code, "provider_timeout");
  assert.equal(upstream.mock.callCount(), 1);
});

const publicMetadata = { "Cache-Control": "public, max-age=120" };

test("cache reuses permitted hash and title metadata while reranking releases and isolating authorization", async (t) => {
  let now = 1800000000000;
  t.mock.method(Date, "now", () => now);
  const log = t.mock.method(console, "info", () => {});
  const upstream = t.mock.method(globalThis, "fetch", async (url, init) => {
    now += 71;
    assert.equal(init.cache, "no-store");
    const data = url.searchParams.has("moviehash") ? [] : ["1080p", "720p"].map((tag, index) => ({
      attributes: {
        files: [{ file_id: index + 10, file_name: `Cache.Film.${tag}.srt`, link: "https://signed.example/file" }],
        token: "discarded-token",
      },
    }));
    return Response.json({ data, total_pages: 2 }, { headers: publicMetadata });
  });
  const input = { key: "private-fixture-key", name: "Cache.Film.1080p.mkv", hash: "ff00000000000012", language: "en" };
  const first = await (await post("search", input)).json();
  const second = await (await post("search", { ...input, name: "Cache.Film.720p.mkv" })).json();
  assert.deepEqual([first.files[0].id, second.files[0].id], [10, 11]);
  assert.equal(first.more, true);
  assert.equal(second.more, true);
  assert.equal(upstream.mock.callCount(), 2);
  await post("search", { ...input, key: "different-key" });
  await post("search", { ...input, token: "first-account" });
  await post("search", { ...input, token: "second-account" });
  await post("search", { ...input, token: "first-account", apiHost: "vip-api.opensubtitles.com" });
  await post("search", { ...input, page: 2 });
  await post("search", { ...input, language: "vi" });
  assert.equal(upstream.mock.callCount(), 13);
  now += 60000;
  await post("search", input);
  assert.equal(upstream.mock.callCount(), 15);
  const [cold, warm] = log.mock.calls.map(({ arguments: [entry] }) => entry);
  assert.deepEqual(cold, {
    event: "subtitle_api", path: "/api/search", status: 200, outcome: "match",
    durationBucket: "le_250ms", providerRequests: 2, cacheHits: 0,
    providerQuotaErrors: 0, providerLatencyBuckets: { le_100ms: 2 },
  });
  assert.equal(warm.outcome, "match");
  assert.equal(warm.providerRequests, 0);
  assert.equal(warm.cacheHits, 2);
  assert.doesNotMatch(JSON.stringify(log.mock.calls), /fixture-key|Cache.Film|first-account|ff00000000000012|signed.example/);
  assert.doesNotMatch(JSON.stringify(second), /discarded-token|signed.example/);
});

test("cache skips prohibited or stale metadata, provider errors and signed file transfers", async (t) => {
  let now = 1800000000000;
  t.mock.method(Date, "now", () => now);
  const log = t.mock.method(console, "info", () => {});
  const upstream = t.mock.method(globalThis, "fetch", async () => { throw Error("Unexpected provider call"); });
  const inputs = [
    [200, { data: [] }, {}],
    [200, { data: [] }, { "Cache-Control": "public, no-store, max-age=120" }],
    [200, { data: [] }, { "Cache-Control": "public, private, max-age=120" }],
    [200, { data: [] }, { ...publicMetadata, Age: "120" }],
    [200, { data: [] }, { ...publicMetadata, Vary: "Cookie" }],
    [200, { data: [], error: "fixture" }, publicMetadata],
    [404, { data: [] }, publicMetadata],
    [429, {}, { ...publicMetadata, "Retry-After": new Date(now + 91000).toUTCString() }],
    [503, {}, { ...publicMetadata, "Retry-After": "15" }],
  ];
  for (const [index, [status, body, headers]] of inputs.entries()) {
    upstream.mock.mockImplementation(async () => Response.json(body, { status, headers }));
    const input = { name: `Policy Fixture ${index}.mkv`, language: "en" };
    const calls = upstream.mock.callCount();
    for (let attempt = 0; attempt < 2; attempt++) {
      const result = await post("search", input);
      assert.equal(result.status, status === 404 || status === 503 ? 502 : status);
      if (status === 429) assert.equal(result.headers.get("Retry-After"), "91");
      if (status === 503) assert.equal(result.headers.get("Retry-After"), "15");
    }
    assert.equal(upstream.mock.callCount() - calls, 2);
  }
  upstream.mock.mockImplementation(async url => url.pathname.endsWith("/download")
    ? Response.json({ link: "https://www.opensubtitles.com/file.srt?sig=secret" }, { headers: publicMetadata })
    : new Response("fixture", { headers: publicMetadata }));
  for (let i = 0; i < 2; i++) assert.equal(await (await post("download", { id: 123 })).text(), "fixture");
  assert.equal(upstream.mock.callCount(), inputs.length * 2 + 4);
  const entries = log.mock.calls.map(({ arguments: [entry] }) => entry);
  assert.equal(entries.filter(entry => entry.providerQuotaErrors === 1).length, 2);
  assert.ok(entries.every(entry => entry.cacheHits === 0));
  assert.doesNotMatch(JSON.stringify(entries), /Policy Fixture|sig=secret/);
});

test("retry guidance distinguishes provider delay, quota reset and service limits", () => {
  const quota = describeSubtitleFailure({ status: 429, code: "provider_quota" });
  assert.match(quota.detail, /allowance.*resets/);
  const limited = describeSubtitleFailure({ status: 429, code: "rate_limited", retryAfter: 2 });
  assert.match(limited.detail, /2 seconds/);
  const unavailable = describeSubtitleFailure({ status: 502, code: "provider_unavailable", retryAfter: 91 });
  assert.match(unavailable.detail, /about 2 minutes/);
});
