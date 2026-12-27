"""Measure hosted-player outcomes on a running local Pages preview."""

import argparse
import json
import math
import platform
import statistics
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.parse import urlsplit

from imageio_ffmpeg import get_ffmpeg_exe
from playwright.sync_api import Error, expect, sync_playwright

CAPTIONS = {"name": "release-check.srt", "mimeType": "text/plain",
            "buffer": b"1\n00:00:00,000 --> 00:00:01,800\nRelease check caption\n"}


def make_clips(folder):
    clips = {}
    for suffix, video, audio in (("mp4", "libx264", "aac"), ("webm", "libvpx-vp9", "libopus")):
        path = folder / f"release-check.{suffix}"
        subprocess.run([
            get_ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-t", "2", "-c:v", video, "-pix_fmt", "yuv420p", "-c:a", audio, str(path),
        ], check=True, timeout=30)
        clips[suffix] = path
    return clips


def load(page, clip):
    page.set_input_files("#movies", clip)
    expect(page.locator("#bigplay")).to_have_attribute("aria-label", "Play movie")


def play_frame(page):
    page.click("#bigplay")
    page.wait_for_function("() => document.querySelector('video').readyState >= 2")


def set_test_key(page):
    page.click("#key")
    page.fill("#secret", "release-fixture-key")
    page.click("#apply")


def player(browser, origin):
    context = browser.new_context(reduced_motion="reduce")
    context.set_default_timeout(5000)
    page = context.new_page()
    page.goto(origin + "/player")
    page.wait_for_function("() => navigator.serviceWorker.controller !== null")
    return context, page


def measure(results, name, operation):
    start = perf_counter()
    try:
        operation()
    except (Error, AssertionError) as error:
        results[name]["failures"].append(str(error).splitlines()[0])
        return False
    results[name]["times"].append(round((perf_counter() - start) * 1000))
    return True


def run_iteration(browser, origin, clips, results):
    for suffix, clip in clips.items():
        context, page = player(browser, origin)
        try:
            def first_frame():
                load(page, clip)
                play_frame(page)

            ready = measure(results, f"first_frame_{suffix}", first_frame)
            if suffix != "mp4" or not ready:
                continue
            page.route("**/api/search", lambda route: route.fulfill(json={
                "files": [{"id": 1, "name": "Reference caption", "language": "en", "downloads": 12}],
                "method": "hash", "more": False,
            }))
            set_test_key(page)

            def search():
                page.click("#search")
                expect(page.locator("#list")).to_contain_text("Reference caption")

            measure(results, "search_result_ui", search)
            page.set_input_files("#subtitle", CAPTIONS)
            expect(page.locator("#trackName")).to_have_text(CAPTIONS["name"])
            page.click("#saveOffline")
            expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")
            context.set_offline(True)

            def resume():
                page.reload()
                expect(page.locator("#trackName")).to_have_text(CAPTIONS["name"])
                play_frame(page)

            measure(results, "offline_resume_with_caption", resume)
        finally:
            context.close()


def check_failure_messages(browser, origin, clip, results):
    context, page = player(browser, origin)
    try:
        def unreadable_video():
            load(page, {"name": "unreadable.mp4", "mimeType": "video/mp4", "buffer": b"Fixture"})
            expect(page.locator("#videoError")).to_contain_text("This browser cannot play this file")

        measure(results, "unreadable_video_message", unreadable_video)
        load(page, clip)
        set_test_key(page)
        cases = ((401, "invalid_key", "OpenSubtitles rejected the API key"),
                 (429, "provider_quota", "OpenSubtitles quota reached"),
                 (502, "provider_unavailable", "OpenSubtitles is unavailable"))
        for status, code, title in cases:
            def provider_error():
                page.route("**/api/search", lambda route: route.fulfill(status=status, json={"error": title, "code": code}), times=1)
                page.click("#search")
                expect(page.locator("#recoveryTitle")).to_have_text(title)

            measure(results, f"search_{status}_message", provider_error)
        context.set_offline(True)

        def unsaved_resume():
            page.reload()
            expect(page.locator("#error")).to_contain_text("Browse for the original file")

        measure(results, "unsaved_offline_message", unsaved_resume)
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:8788")
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()
    origin = args.origin.rstrip("/")
    url = urlsplit(origin)
    if url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost"} or url.path or url.query or url.fragment:
        parser.error("Use a loopback Pages preview origin.")
    if args.runs < 1:
        parser.error("Pass at least one run.")

    expected = dict.fromkeys(("first_frame_mp4", "first_frame_webm", "search_result_ui", "offline_resume_with_caption"), args.runs)
    expected.update(dict.fromkeys(("unreadable_video_message", "search_401_message", "search_429_message",
                                  "search_502_message", "unsaved_offline_message"), 1))
    results = {name: {"times": [], "failures": []} for name in expected}
    with TemporaryDirectory() as folder, sync_playwright() as playwright:
        clips = make_clips(Path(folder))
        with playwright.chromium.launch(channel="chrome") as browser:
            for _ in range(args.runs):
                run_iteration(browser, origin, clips, results)
            check_failure_messages(browser, origin, clips["mp4"], results)
            version = browser.version

    report = {}
    for name, result in results.items():
        times = sorted(result["times"])
        report[name] = {"passed": len(times), "expected": expected[name], "failures": result["failures"]}
        if times:
            report[name].update(median_ms=statistics.median(times), p95_ms=times[math.ceil(len(times) * 0.95) - 1])
    print(json.dumps({"os": platform.system(), "architecture": platform.machine(), "chrome": version, "scenarios": report}, indent=2))
    return int(any(row["passed"] != row["expected"] for row in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())
