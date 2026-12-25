"""Optional UI regression tests with Chrome and no external network access."""

import re
from pathlib import Path
from threading import Thread

import pytest
from flask import Flask, send_file
from werkzeug.serving import make_server

import app
import stremio

playwright = pytest.importorskip("playwright.sync_api")
SAMPLE = Path(app.app.static_folder) / "samples" / "1851190.mp4"


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.setitem(app.app.config, "OFFLINE_DIR", tmp_path / "offline")
    monkeypatch.setattr(app, "CONFIG_FILE", tmp_path / "unused.json")
    server = make_server("127.0.0.1", 0, app.app, threaded=True)
    host = f"http://127.0.0.1:{server.server_port}"
    Thread(target=server.serve_forever, daemon=True).start()
    errors = []
    try:
        with playwright.sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(channel="chrome")
            except playwright.Error as error:
                if "not found" in str(error):
                    pytest.skip("Chrome required for MP4 playback")
                raise
            tab = browser.new_page(reduced_motion="reduce")
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.url.startswith((host + "/", "blob:"))
                    else route.abort()
                ),
            )
            tab.goto(host)
            tab.get_by_role("link", name="Home", exact=True).click(timeout=5000)
            tab.wait_for_url(host + "/home")
            tab.wait_for_selector(".movie-card a")
            yield tab
            browser.close()
            assert not errors
    finally:
        server.shutdown()
        server.server_close()


def play_and_pause(page):
    page.click("#bigplay")
    video = page.locator("video")
    playwright.expect(video).to_have_js_property("paused", False)
    video.evaluate("(v) => { v.pause(); v.currentTime = 4; }")
    playwright.expect(page.locator("#time")).to_contain_text("0:04 / 0:16")


@pytest.mark.parametrize("valid_account", [False, True])
def test_stremio_popular_requires_account(page, valid_account):
    headers = {"Access-Control-Allow-Origin": "*"}
    catalog_requests = []
    checks = []

    def verify(route):
        checks.append(route.request.post_data_json)
        reply = (
            {"result": {"_id": "visitor", "anonymous": False}}
            if valid_account
            else {"error": {"code": 1, "message": "Session does not exist"}}
        )
        route.fulfill(json=reply, headers=headers)

    def catalog(route):
        kind = route.request.url.split("/")[-2]
        catalog_requests.append(kind)
        route.fulfill(
            json={"metas": [
                {"id": "tt1234567", "name": "Popular " + kind, "releaseInfo": "2026"},
                {"id": "tt1234567", "name": "Duplicate"},
                {"id": "https://example.com", "name": "Invalid title"},
            ]},
            headers=headers,
        )

    page.route(
        "https://link.stremio.com/api/v2/create?type=Create",
        lambda route: route.fulfill(json={"result": {"code": "TEST"}}, headers=headers),
    )
    page.route(
        "https://link.stremio.com/api/v2/read?type=Read&code=TEST",
        lambda route: route.fulfill(
            json={"result": {"authKey": "test-session"}}, headers=headers
        ),
    )
    page.route("https://api.strem.io/api/getUser", verify)
    page.route("https://v3-cinemeta.strem.io/catalog/*/top.json", catalog)

    connect = page.get_by_role("button", name="Sign in with Stremio")
    cards = page.locator(".stremio-card")
    playwright.expect(connect).to_be_visible()
    playwright.expect(cards).to_have_count(0)
    assert not catalog_requests
    connect.click()
    playwright.expect(page.get_by_role("link", name="Continue on Stremio")).to_have_attribute(
        "href", "https://link.stremio.com/TEST"
    )

    if not valid_account:
        playwright.expect(page.locator("#stremioStatus")).to_contain_text("confirm your account")
        playwright.expect(connect).to_be_visible()
        playwright.expect(cards).to_have_count(0)
        assert not catalog_requests
    else:
        playwright.expect(cards).to_have_count(2)
        for kind in ("movie", "series"):
            link = page.get_by_role("link", name=re.compile("Popular " + kind))
            playwright.expect(link).to_have_attribute(
                "href", f"https://web.stremio.com/#/detail/{kind}/tt1234567"
            )
        assert sorted(catalog_requests) == ["movie", "series"]
        page.get_by_role("button", name="Sign out").click()
        playwright.expect(cards).to_have_count(0)
        playwright.expect(connect).to_be_visible()
    assert checks == [{"type": "GetUser", "authKey": "test-session"}]


def reopen(page):
    page.click('nav a[href="/home"]')
    page.reload()
    card = page.locator(".movie-card").first
    playwright.expect(card.locator("img")).to_have_attribute(
        "src", re.compile("^data:image/")
    )
    card.locator("a").click()
    page.wait_for_url("**/player?id=*")
    playwright.expect(page.locator("#time")).to_contain_text("0:04 / 0:16")
    page.reload()
    playwright.expect(page.locator("#time")).to_contain_text("0:04 / 0:16")


@pytest.mark.parametrize("browse", [False, True])
def test_resume_local_caption_and_remove_history(page, browse):
    if browse:
        page.set_input_files("#movies", SAMPLE)
        playwright.expect(page.locator("#offlineStatus")).to_contain_text(
            "Browser storage"
        )
    else:
        page.click("#fromPath")
        page.fill("#sourceValue", str(SAMPLE))
        page.click("#openSource")
    play_and_pause(page)
    page.set_input_files(
        "#subtitle",
        {
            "name": "timing.srt",
            "mimeType": "text/plain",
            "buffer": b"1\n00:00:00,100 --> 00:00:06,000\nLocal subtitles\n",
        },
    )
    page.click("#later")
    page.click("#captions")
    reopen(page)
    assert page.inner_text("#trackName") == "timing.srt"
    assert page.inner_text("#trackSource") == "Local"
    assert page.inner_text("#delay") == "0.1s"
    assert page.get_attribute("#captions", "aria-pressed") == "false"
    page.click('nav a[href="/home"]')
    page.click(".movie-card button")
    page.click("#confirmRemoval")
    playwright.expect(page.locator("#libraryTitle")).to_have_text("Sample movies")
    assert SAMPLE.exists()


def test_subtitle_source_and_result_icons(page):
    name = "Identical.release.name." + "long." * 20 + "srt"
    files = [
        {"id": 11, "name": name, "downloads": 5},
        {"id": 22, "name": name, "downloads": 20},
        {"id": 33, "name": "Other.srt", "downloads": 10},
    ]
    downloads = []

    def download(route):
        downloads.append(route.request.post_data_json["id"])
        route.fulfill(json={"cues": [[0, 3, "Test"]], "srt": "Test"})

    page.route("**/api/search", lambda route: route.fulfill(json={"files": files}))
    page.route("**/api/download", download)

    def search():
        page.click("#search")
        page.fill("#secret", "test-key")
        page.click("#apply")
        playwright.expect(page.locator(".result")).to_have_count(3)

    def icons():
        return page.locator(".result > svg use").evaluate_all(
            "nodes => nodes.map(node => node.getAttribute('href').split('#')[1])"
        )

    page.set_input_files("#movies", SAMPLE)
    page.wait_for_selector("#availability")
    source = page.locator("#trackSource")
    playwright.expect(source).to_be_hidden()
    search()
    assert icons() == ["play", "play", "play"]
    page.locator(".result").nth(1).click()
    playwright.expect(source).to_have_text("OpenSubtitles")
    assert icons() == ["play", "circle-check", "play"]
    page.select_option("#sort", "downloads")
    assert icons() == ["circle-check", "play", "play"]
    page.reload()
    playwright.expect(source).to_have_text("OpenSubtitles")
    search()
    assert icons() == ["play", "circle-check", "play"]
    for width in [320, 390, 820, 1280]:
        page.set_viewport_size({"width": width, "height": 850})
        assert page.locator(".track").evaluate(
            "bar => bar.scrollWidth <= bar.clientWidth"
        )
    page.set_input_files(
        "#subtitle",
        {
            "name": name,
            "mimeType": "text/plain",
            "buffer": b"1\n00:00:00,100 --> 00:00:06,000\nFrom disk\n",
        },
    )
    playwright.expect(source).to_have_text("Local")
    assert icons() == ["play", "check", "play"]
    assert page.locator('.result[aria-pressed="true"]').count() == 0
    page.locator(".result").nth(1).click()
    playwright.expect(source).to_have_text("OpenSubtitles")
    assert downloads == [22]
    page.click("#remove")
    playwright.expect(source).to_be_hidden()
    assert icons() == ["play", "check", "play"]


def test_resume_without_stremio(page, monkeypatch):
    source = Flask("stream")

    @source.get("/<identifier>/0")
    def video(identifier):
        return send_file(SAMPLE, conditional=True)

    @source.get("/<identifier>/0/stats.json")
    def info(identifier):
        return {"streamName": "Sample.2026.mp4"}

    server = make_server("127.0.0.1", 0, source, threaded=True)
    monkeypatch.setattr(stremio, "ORIGIN", f"http://127.0.0.1:{server.server_port}")
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        page.click("#fromStream")
        page.fill("#sourceValue", "http://127.0.0.1:11470/" + "b" * 40 + "/0")
        page.click("#openSource")
        play_and_pause(page)
        page.once("dialog", lambda dialog: dialog.accept())
        page.click("#saveOffline")
        playwright.expect(page.locator("#offlineStatus")).to_contain_text(
            "Saved stream"
        )
    finally:
        server.shutdown()
        server.server_close()
    reopen(page)
    page.click("#bigplay")
    playwright.expect(page.locator("#time")).to_contain_text("0:05 / 0:16")


def test_home_controls_and_theme(page):
    for width in [320, 390, 570, 768, 1024, 1366]:
        page.set_viewport_size({"width": width, "height": 850})
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
    assert page.locator("#chat svg").evaluate("svg => svg.getBBox().width > 0")
    page.click("#theme")
    page.click("[data-mode=system]")
    for mode in ["light", "dark"]:
        page.emulate_media(color_scheme=mode)
        playwright.expect(page.locator("html")).to_have_attribute("data-theme", mode)
    page.click(".movie-card a")
    playwright.expect(page.locator("#movieTitle")).to_have_text("Beneath the Stars")
    page.go_back()
    assert page.locator("nav a").all_text_contents() == ["Home", "Player", "Features"]
    page.click('nav a[href="/home#features"]')
    page.click('#features button:text-is("Offline")')
    assert (
        page.locator("#features .cards:visible h3").first.inner_text()
        == "Keep movies local"
    )
    assert page.locator("#stories + #open-source").is_visible()
    page.click("#moreQuotes")
    assert page.locator(".quote:visible").count() == 7
    page.locator(".quote button").first.click()
    assert page.locator(".quote [lang=vi]:visible").count() == 1
    page.click("#chat")
    page.fill("#question", "How do I sync subtitles?")
    page.press("#question", "Enter")
    assert "earlier" in page.inner_text("#messages")
    page.click(".brand")
    playwright.expect(page.locator("#load-title")).to_be_visible()
    page.locator("header").get_by_text("Open Player").click()
    playwright.expect(page.locator("#playerPage")).to_be_visible()
