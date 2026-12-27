"""Compare provider requests against two source revisions without credentials."""

import argparse
import subprocess
import sys
from pathlib import Path

DESKTOP = r"""
from time import perf_counter, sleep
from unittest.mock import Mock, patch
from app import app

replies = 0
def upstream(_method, _url, *, params, **kwargs):
    global replies
    replies += 1
    sleep(.02)
    rows = [] if "moviehash" in params else [{"attributes": {"files": [{"file_id": 42}]}}]
    return Mock(status_code=200, headers={"Cache-Control": "public, max-age=60"},
                json=lambda: {"data": rows, "total_pages": 1})

with patch("requests.request", side_effect=upstream), app.test_client() as client:
    for label in ("first", "repeat"):
        before = replies
        start = perf_counter()
        response = client.post("/api/search", headers={"Origin": "http://localhost", "X-Subframe": "1"},
            json={"key": "provider-replay-fixture", "language": "en", "name": "Replay.Movie.mkv",
                  "hash": "abcdef0123456789"})
        assert response.status_code == 200 and response.json["files"][0]["id"] == 42
        print(f"{label}: {replies - before} upstream calls, {(perf_counter() - start) * 1000:.1f} ms")
"""

HOSTED = r"""
const {default: worker} = await import("./cloudflare/worker.mjs");
console.info = () => {};
let replies = 0;
globalThis.fetch = async url => {
  replies++;
  await new Promise(resolve => setTimeout(resolve, 20));
  const data = url.searchParams.has("moviehash") ? [] : [{attributes: {files: [{file_id: 42}]}}];
  return Response.json({data, total_pages: 1}, {headers: {"Cache-Control": "public, max-age=60"}});
};
const origin = "https://subframe.example";
const env = {SUBTITLE_LIMITER: {fetch: async () => new Response(null, {status: 204})}};
for (const label of ["first", "repeat"]) {
  const before = replies;
  const start = performance.now();
  const response = await worker.fetch(new Request(origin + "/api/search", {
    method: "POST",
    headers: {Origin: origin, "X-Subframe": "1", "Content-Type": "application/json"},
    body: JSON.stringify({key: "provider-replay-fixture", language: "en", name: "Replay.Movie.mkv",
                          hash: "abcdef0123456789"}),
  }), env);
  const result = await response.json();
  if (response.status !== 200 || result.files?.[0]?.id !== 42) throw Error("Fixture search failed.");
  console.log(label + ": " + (replies - before) + " upstream calls, " + (performance.now() - start).toFixed(1) + " ms");
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkouts", type=Path, nargs="+")
    args = parser.parse_args()
    for checkout in args.checkouts:
        print(f"{checkout} desktop", flush=True)
        subprocess.run([sys.executable, "-c", DESKTOP], cwd=checkout, check=True)
        print(f"{checkout} hosted", flush=True)
        subprocess.run(["node", "--input-type=module", "-e", HOSTED], cwd=checkout, check=True)


if __name__ == "__main__":
    main()
