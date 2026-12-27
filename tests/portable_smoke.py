"""Smoke test the extracted Windows ZIP, desktop upgrades and portable rollback."""

import hashlib
import os
import shutil
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from zipfile import ZipFile

import pytest
import requests
from flask import Flask, send_file
from imageio_ffmpeg import get_ffmpeg_exe
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

ORIGIN = "http://127.0.0.1:8765"
SAMPLE = Path(__file__).resolve().parents[1] / "static" / "samples" / "1851190.mp4"
STREAM = "http://127.0.0.1:11470/" + "b" * 40 + "/0"
HEADERS = {"Origin": ORIGIN, "X-Subframe": "1"}
CAPTION_TEXT = "Saved across versions"
CAPTION = f"1\n00:00:00,100 --> 00:00:12,000\n{CAPTION_TEXT}\n".encode("ascii")
SAVED_MOVIES = (
    ("Upgrade Browser", "Browser storage", "browser.srt"),
    ("Upgrade Stream", "Saved stream", "stream.srt"),
)


@pytest.fixture
def package(tmp_path):
    return extract_package(os.environ["SUBFRAME_PORTABLE_ZIP"], tmp_path / "Candidate Subframe")


def extract_package(zip_path, directory):
    archive = Path(zip_path).resolve()
    digest = archive.with_suffix(".zip.sha256").read_text(encoding="ascii").split()[0]
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == digest
    with ZipFile(archive) as bundle:
        bundle.extractall(directory)
    product, = directory.iterdir()
    return product


@contextmanager
def player(command, directory, home, log_path, *, portable=False):
    with socket.socket() as connection:
        connection.settimeout(0.5)
        assert connection.connect_ex(("127.0.0.1", 8765)) != 0, "Subframe test port is already in use"
    env = {**os.environ, "LOCALAPPDATA": str(home)}
    env.pop("IMAGEIO_FFMPEG_EXE", None)
    if portable:
        # os.environ handles Windows' case-insensitive keys. Its dict copy does not.
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    with log_path.open("wb") as log:
        process = subprocess.Popen(command, cwd=directory, env=env, stdout=log, stderr=log)
        try:
            deadline = monotonic() + 20
            while process.poll() is None and monotonic() < deadline:
                try:
                    response = requests.get(ORIGIN, timeout=0.5)
                    if response.ok and "<title>Subframe" in response.text:
                        break
                except (requests.ConnectionError, requests.Timeout):
                    pass
                sleep(0.2)
            else:
                pytest.fail(log_path.read_text(encoding="utf-8", errors="replace"))
            yield
        finally:
            # cmd.exe owns a child Python process. Stop both before switching versions.
            if process.poll() is None:
                subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], check=True)
                process.wait(timeout=10)


def portable_command(*args):
    return ["cmd.exe", "/d", "/c", "call", "Start Subframe.bat", *args]


@contextmanager
def browser_page(profile):
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            profile, channel="chrome", reduced_motion="reduce",
        )
        try:
            page = context.pages[0]
            page.route(
                "**/*",
                lambda route: route.continue_()
                if route.request.url.startswith((ORIGIN + "/", "blob:"))
                else route.abort(),
            )
            yield page
        finally:
            context.close()


@contextmanager
def sample_stream():
    service = Flask("sample_stream")

    @service.get("/<identifier>/0")
    def video(identifier):
        return send_file(SAMPLE, conditional=True)

    @service.get("/<identifier>/0/stats.json")
    def info(identifier):
        return {"streamName": "Upgrade Stream.mp4"}

    server = make_server("127.0.0.1", 11470, service, threaded=True)
    worker = Thread(target=server.serve_forever)
    worker.start()
    try:
        yield
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def expect_playable(page):
    page.locator("#bigplay").click()
    expect(page.locator("video")).to_have_js_property("paused", False)
    page.wait_for_function("() => document.querySelector('video').readyState >= 2")


def save_caption_and_position(page, name, seconds=4):
    page.locator("video").evaluate("(video, seconds) => { video.pause(); video.currentTime = seconds; }", seconds)
    expect(page.locator("#time")).to_contain_text(f"0:{seconds:02d} / 0:16")
    page.set_input_files("#subtitle", {"name": name, "mimeType": "text/plain", "buffer": CAPTION})
    expect(page.locator("#trackName")).to_have_text(name)
    page.locator("#later").click()
    expect(page.locator("#delay")).to_have_text("0.1s")


def return_to_library(page):
    page.locator('nav a[href="/home"]').click()
    page.wait_for_url(ORIGIN + "/home")


def open_offline_library(page):
    page.goto(ORIGIN + "/home")
    expect(page.locator("#libraryTitle")).to_have_text("Continue watching")
    expect(page.locator(".movie-card a")).to_have_count(len(SAVED_MOVIES))
    page.locator("#offlineOnly").click()
    expect(page.locator("#offlineOnly")).to_have_attribute("aria-pressed", "true")


def open_saved_movie(page, title, storage, caption, seconds):
    page.locator(".movie-card a").filter(has_text=title).click()
    expect(page.locator("#time")).to_contain_text(f"0:{seconds:02d} / 0:16")
    expect(page.locator("#offlineStatus")).to_contain_text(storage)
    expect(page.locator("#trackName")).to_have_text(caption)
    expect(page.locator("#delay")).to_have_text("0.1s")
    expect(page.locator("#captions")).to_have_attribute("aria-pressed", "true")
    expect_playable(page)
    page.wait_for_function(
        """text => Array.from(document.querySelector('video').textTracks[0]?.activeCues ?? [])
        .some(cue => cue.text === text)""",
        arg=CAPTION_TEXT,
    )


def test_fresh_portable_launch(package, tmp_path):
    version = (package / "app" / "VERSION").read_text(encoding="ascii").strip()
    assert package.name == f"Subframe-{version}-windows-x64"
    assert subprocess.check_output(portable_command("--version"), cwd=package, text=True).strip() == f"Subframe {version}"
    with player(portable_command("--no-open"), package, tmp_path / "Local", tmp_path / "fresh.log", portable=True):
        with browser_page(tmp_path / "Fresh profile") as page:
            page.goto(ORIGIN)
            page.get_by_role("link", name="Try a sample").first.click()
            expect(page.locator("#movieTitle")).to_have_text("Beneath the Stars")
            expect(page.locator("#trackSource")).to_have_text("Sample")
            expect(page.locator("#captions")).to_have_attribute("aria-pressed", "true")
            expect_playable(page)
            page.wait_for_function(
                "() => document.querySelector('video').textTracks[0]?.activeCues?.length > 0"
            )

        movie = requests.post(
            ORIGIN + "/api/open", headers=HEADERS, json={"path": str(SAMPLE)}, timeout=5,
        )
        movie.raise_for_status()
        duration_url = ORIGIN + "/duration/" + movie.json()["id"]
        missing = requests.get(duration_url, timeout=5)
        assert missing.status_code == 503
        assert "ffmpeg.exe" in missing.json()["error"]
        shutil.copy2(get_ffmpeg_exe(), package / "ffmpeg.exe")
        duration = requests.get(duration_url, timeout=10)
        duration.raise_for_status()
        assert duration.json()["duration"] == pytest.approx(16, abs=0.1)
        video = requests.get(
            ORIGIN + "/compatible/" + movie.json()["id"], params={"start": 10}, timeout=20,
        )
        video.raise_for_status()
        assert video.content[4:8] == b"ftyp"


@pytest.mark.parametrize("previous_portable", [False, True], ids=["source-upgrade", "portable-upgrade-rollback"])
def test_version_switch_preserves_history_captions_and_offline_copies(package, tmp_path, previous_portable):
    if previous_portable:
        previous = extract_package(os.environ["SUBFRAME_PREVIOUS_PORTABLE_ZIP"], tmp_path / "Previous Subframe")
        previous_command = portable_command("--no-open")
    else:
        previous = Path(os.environ["SUBFRAME_UPGRADE_SOURCE"]).resolve()
        previous_command = [sys.executable, str(previous / "app.py")]
    home = tmp_path / "Local"
    profile = tmp_path / "Existing profile"
    original = tmp_path / "Upgrade Browser.mp4"
    shutil.copyfile(SAMPLE, original)

    with sample_stream(), player(
        previous_command, previous, home, tmp_path / "previous.log", portable=previous_portable,
    ):
        with browser_page(profile) as page:
            page.goto(ORIGIN + "/home")
            expect(page.locator(".movie-card a").first).to_be_visible()
            page.get_by_role("link", name="Player", exact=True).click()
            expect(page.locator("#chooseFirstSubtitle")).to_be_visible()
            page.set_input_files("#movies", original)
            page.locator("#saveOffline").click()
            expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")
            expect_playable(page)
            save_caption_and_position(page, "browser.srt")
            return_to_library(page)

            page.locator("#fromStream").click()
            page.locator("#sourceValue").fill(STREAM)
            page.locator("#openSource").click()
            expect(page.locator("#movieTitle")).to_contain_text("Upgrade Stream")
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#saveOffline").click()
            expect(page.locator("#offlineStatus")).to_contain_text("Saved stream")
            expect_playable(page)
            save_caption_and_position(page, "stream.srt")
            return_to_library(page)

    original.unlink()
    saved, = (home / "Subframe" / "Offline").iterdir()
    assert saved.read_bytes() == SAMPLE.read_bytes()

    with player(portable_command("--no-open"), package, home, tmp_path / "upgraded.log", portable=True):
        with browser_page(profile) as page:
            open_offline_library(page)
            for title, storage, caption in SAVED_MOVIES:
                open_saved_movie(page, title, storage, caption, seconds=4)
                if previous_portable:
                    save_caption_and_position(page, f"candidate-{caption}", seconds=7)
                return_to_library(page)

    if previous_portable:
        with player(previous_command, previous, home, tmp_path / "rolled-back.log", portable=True):
            with browser_page(profile) as page:
                open_offline_library(page)
                for title, storage, caption in SAVED_MOVIES:
                    open_saved_movie(page, title, storage, f"candidate-{caption}", seconds=7)
                    return_to_library(page)
