"""Test a local build served by Wrangler at SUBFRAME_HOSTED_TEST_URL."""

import os
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright


@pytest.fixture
def hosted():
    origin = os.environ["SUBFRAME_HOSTED_TEST_URL"]
    with sync_playwright() as playwright:
        yield origin, playwright


def test_built_landing_uses_same_origin_scripts(hosted):
    origin, playwright = hosted
    with playwright.chromium.launch(channel="chrome") as browser:
        page = browser.new_page(reduced_motion="reduce")
        external = []

        def restrict_to_local(route):
            if route.request.url.startswith(origin + "/"):
                route.continue_()
            else:
                external.append(route.request.url)
                route.abort()

        page.route("**/*", restrict_to_local)
        with page.expect_response(lambda response: "/static/vendor/three-" in response.url) as vendor:
            response = page.goto(origin + "/")
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assert vendor.value.ok
        expect(page.locator("main.story-ready")).to_be_visible()
        page.get_by_role("link", name="Open Player", exact=True).first.click()
        page.wait_for_url(origin + "/player")
        expect(page.locator("#key")).to_be_visible()
        assert not external


def test_built_pages_api_uses_separate_rate_limits(hosted):
    origin, playwright = hosted
    api = playwright.request.new_context(
        base_url=origin, extra_http_headers={"Origin": origin, "X-Subframe": "1"}
    )
    # Invalid provider keys exercise the native binding without a provider request.
    for _ in range(6):
        assert api.post("/api/login", data={}).status == 401
    limited = api.post("/api/login", data={})
    assert limited.status == 429
    assert limited.headers["retry-after"] == "60"
    assert api.post("/api/search", data={}).status == 401
    assert api.post("/api/download", data={}).status == 401


def test_sample_video_is_cached_on_play_and_reopens_offline(hosted):
    origin, playwright = hosted
    with playwright.chromium.launch(channel="chrome") as browser:
        context = browser.new_context()
        page = context.new_page()
        videos = []
        page.on("request", lambda request: videos.append(request.url) if request.url.endswith(".mp4") else None)
        page.goto(origin + "/home")
        page.wait_for_function("() => navigator.serviceWorker.controller !== null")
        assert not videos
        assert page.evaluate("""async () => {
          const cache = await caches.open((await caches.keys()).find(name => name.startsWith('subframe-shell-')));
          return (await cache.keys()).every(request => !request.url.endsWith('.mp4'));
        }""")
        page.get_by_role("link", name="Beneath the Stars").click()
        expect(page.locator("#movieTitle")).to_have_text("Beneath the Stars")
        assert len(videos) == 1
        context.set_offline(True)
        page.reload()
        expect(page.locator("#offlineStatus")).to_contain_text("Available offline")
        page.click("#bigplay")
        page.wait_for_function("() => document.querySelector('video').currentTime > 0")


def test_hosted_preferences_and_adjusted_webvtt_export(hosted):
    origin, playwright = hosted
    movie = Path(__file__).resolve().parents[1] / "static" / "samples" / "1851190.mp4"
    with playwright.chromium.launch(channel="chrome") as browser:
        page = browser.new_page(viewport={"width": 320, "height": 850})
        page.goto(origin + "/player")
        page.set_input_files("#movies", movie)
        expect(page.locator("#availability")).to_be_visible()
        page.get_by_text("Search options", exact=True).click()
        page.select_option("#language", "en")
        page.select_option("#addLanguage", "fr")
        page.select_option("#hearingImpaired", "exclude")
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        page.set_input_files("#subtitle", {
            "name": "captions.vtt", "mimeType": "text/vtt",
            "buffer": b"WEBVTT\n\n00:01.250 --> 00:02.350\nA hosted caption\n",
        })
        page.click("#later")
        with page.expect_download() as download:
            page.get_by_role("button", name="Export adjusted SRT").click()
        assert download.value.suggested_filename == "captions.adjusted.srt"
        assert "00:00:01,350 --> 00:00:02,450" in download.value.path().read_text(encoding="utf-8")
        page.reload()
        page.get_by_text("Search options", exact=True).click()
        expect(page.locator("#hearingImpaired")).to_have_value("exclude")
        expect(page.get_by_role("button", name="Remove French from additional languages")).to_be_visible()
