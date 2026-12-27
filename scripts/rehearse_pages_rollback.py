"""Rehearse two Pages builds on one loopback origin with a returning browser."""

import argparse
import io
import json
import os
import re
import signal
import socket
import subprocess
import tarfile
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

from hosted_baseline import CAPTIONS, load, play_frame

ROOT = Path(__file__).resolve().parents[1]
BUILD_INPUTS = ("cloudflare", "functions", "static", "templates", "languages.json", "wrangler.jsonc")


def build_revision(ref, target):
    sha = subprocess.check_output(["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], cwd=ROOT, text=True).strip()
    archive = subprocess.check_output(["git", "archive", sha, *BUILD_INPUTS], cwd=ROOT)
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(target, filter="data")
    subprocess.run(["uv", "run", "--script", "cloudflare/build.py"], cwd=target, check=True)
    worker = (target / "dist" / "sw.js").read_text(encoding="utf-8")
    shell = re.search(r"subframe-shell-[a-f0-9]{16}", worker)
    if not shell:
        raise RuntimeError(f"Could not identify the app shell for {sha[:7]}.")
    return sha, shell.group()


@contextmanager
def serve_revision(folder, port):
    origin = f"http://127.0.0.1:{port}"
    wrangler = "wrangler@" + os.environ.get("WRANGLER_VERSION", "4.177.0")
    with TemporaryFile() as log:
        process = subprocess.Popen([
            "npx", "--yes", wrangler, "pages", "dev", "--config", "wrangler.jsonc",
            "--config", "cloudflare/rate-limiter.jsonc", "--ip", "127.0.0.1", "--port", str(port),
        ], cwd=folder, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    with urlopen(origin + "/sw.js", timeout=2) as response:
                        if response.status == 200:
                            break
                except (URLError, ConnectionError, TimeoutError):
                    pass
                time.sleep(0.2)
            else:
                log.seek(0)
                raise RuntimeError(log.read().decode(errors="replace"))
            yield origin
        finally:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def wait_for_shell(page, expected, previous=None):
    page.wait_for_function("""async ([expected, previous]) => {
      const keys = await caches.keys();
      return navigator.serviceWorker.controller && keys.includes(expected) && !keys.includes(previous);
    }""", arg=[expected, previous])


def check_site(page, origin, expected):
    response = page.goto(origin + "/player")
    expect(page.locator("#playerPage")).to_be_visible()
    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert expected in page.request.get(origin + "/sw.js").text()
    api = page.request.post(origin + "/api/search", data={}, headers={"Origin": origin, "X-Subframe": "1"})
    assert api.status == 401, api.text()
    wait_for_shell(page, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", help="previous Pages release commit")
    parser.add_argument("candidate", help="release commit to roll back from")
    args = parser.parse_args()
    if os.name != "posix":
        parser.error("Run this rehearsal on macOS or Linux.")
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]

    with TemporaryDirectory() as folder, sync_playwright() as playwright:
        previous, candidate = Path(folder) / "previous", Path(folder) / "candidate"
        previous_sha, previous_shell = build_revision(args.previous, previous)
        candidate_sha, candidate_shell = build_revision(args.candidate, candidate)
        if previous_shell == candidate_shell:
            parser.error("Choose releases with different hosted app shells.")
        with playwright.chromium.launch(channel="chrome") as browser:
            returning = browser.new_context()
            page = returning.new_page()
            with serve_revision(candidate, port) as origin:
                check_site(page, origin, candidate_shell)
                load(page, candidate / "static" / "samples" / "1851190.mp4")
                page.set_input_files("#subtitle", CAPTIONS)
                expect(page.locator("#trackName")).to_have_text(CAPTIONS["name"])
                page.click("#saveOffline")
                expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")
                saved_movie = page.url

            with serve_revision(previous, port) as origin:
                fresh = browser.new_context()
                check_site(fresh.new_page(), origin, previous_shell)
                fresh.close()

                page.evaluate("async () => { await (await navigator.serviceWorker.ready).update(); }")
                page.wait_for_function("async () => Boolean((await navigator.serviceWorker.ready).waiting)")
                page.close()
                reopened = returning.new_page()
                reopened.goto(saved_movie)
                wait_for_shell(reopened, previous_shell, candidate_shell)
                returning.set_offline(True)
                reopened.reload()
                expect(reopened.locator("#trackName")).to_have_text(CAPTIONS["name"])
                expect(reopened.locator("#offlineStatus")).to_contain_text("Browser storage")
                play_frame(reopened)

    print(json.dumps({"candidate": candidate_sha, "previous": previous_sha, "fresh_profile": "passed",
                      "returning_profile_offline_resume": "passed", "pages_function_and_limiter": "passed"}, indent=2))


if __name__ == "__main__":
    main()
