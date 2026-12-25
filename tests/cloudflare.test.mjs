import assert from "node:assert/strict";
import test from "node:test";
import worker from "../cloudflare/worker.mjs";
import { parseSubtitle } from "../static/subtitles.js";

const origin = "https://subframe.example";
function post(path, data, headers = {}) {
  return worker.fetch(new Request(origin + "/api/" + path, {
    method: "POST",
    headers: { Origin: origin, "Content-Type": "application/json", "X-Subframe": "1", ...headers },
    body: JSON.stringify({ key: "test-key", ...data }),
  }));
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
