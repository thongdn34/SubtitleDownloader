"""OpenSubtitles network requests and subtitle parsing for the local player."""

import json
import re
from pathlib import Path

import pysubs2
from charset_normalizer import from_bytes

from opensubtitles import MAX_SUBTITLE, Problem, ProviderMetrics, api, fetch_subtitle, login_session
from subtitle_matching import ambiguous_title, ranked_files, title_params

LANGUAGES = json.loads(Path(__file__).with_name("languages.json").read_text(encoding="utf-8"))


def login(data):
    with ProviderMetrics("login") as metrics:
        return login_session(data, metrics=metrics)


def match_params(match):
    if not isinstance(match, dict) or match.keys() - {"title", "season", "episode"}:
        raise Problem("Invalid subtitle search override.")
    params = {}
    if "title" in match:
        title = match["title"].strip() if isinstance(match["title"], str) else ""
        if not title or len(title) > 250 or "://" in title or re.search(r"[\x00-\x1f\x7f]", title):
            raise Problem("Enter a valid title for subtitle search.")
        params["query"] = title
    if "season" in match or "episode" in match:
        season, episode = match.get("season"), match.get("episode")
        if type(season) is not int or not 0 <= season <= 99 or type(episode) is not int or not 1 <= episode <= 999:
            raise Problem("Enter a season from 0 to 99 and an episode from 1 to 999.")
        params.update(season_number=season, episode_number=episode)
    return params


def search(data, name, movie_hash):
    with ProviderMetrics("search") as metrics:
        result = search_results(data, name, movie_hash, metrics)
        metrics.outcome = "needs_title" if result.get("needsTitle") else "match" if result["files"] else "no_match"
        return result


def search_page(data, params, details, release, page, method, metrics):
    result = api("subtitles", data, params=dict(sorted(params.items())), metrics=metrics, cache_search=True)
    pages = result.get("total_pages")
    return {
        "files": ranked_files(result.get("data"), details, release),
        "method": method,
        "more": type(pages) is int and page < pages,
    }


def search_results(data, name, movie_hash, metrics):
    page = data.get("page", 1)
    if type(page) is not int or not 1 <= page <= 10000:
        raise Problem("Invalid page.")
    selected = data.get("languages", [data.get("language")])
    if not isinstance(selected, list) or not 1 <= len(selected) <= 5 or any(
        not isinstance(code, str) or code not in LANGUAGES for code in selected
    ):
        raise Problem("Select one to five subtitle languages.")
    hearing = data.get("hearingImpaired", "include")
    if hearing not in ("include", "only", "exclude"):
        raise Problem("Invalid hearing-impaired preference.")
    override = match_params(data.get("match", {}))
    details = title_params(name)
    manual_title = "query" in override
    if manual_title:
        details.pop("year", None)
    details.update(override)
    if not manual_title and ambiguous_title(details["query"]):
        details["query"] = ""
    release = "" if manual_title else name
    # Match the service's canonical first-page URL to avoid extra API calls.
    params = {"languages": ",".join(sorted(set(selected)))}
    if hearing != "include":
        params["hearing_impaired"] = hearing
    if page > 1:
        params["page"] = page
    if movie_hash and not override and data.get("method") != "title":
        result = search_page(data, {**params, "moviehash": movie_hash}, details, release, page, "hash", metrics)
        if result["files"] or page > 1:
            return result
    if not details["query"]:
        return {"files": [], "method": "title", "more": False, "needsTitle": True}
    # Keep the broader provider search so alternate catalog years remain available.
    params.update({key: value for key, value in details.items() if key != "year"})
    params["query"] = params["query"].lower()
    return search_page(data, params, details, release, page, "title", metrics)


def download(data):
    with ProviderMetrics("download") as metrics:
        file_id = data.get("id")
        if type(file_id) is not int or file_id <= 0:
            raise Problem("Invalid subtitle file.")
        result = api("download", data, payload={"file_id": file_id, "sub_format": "srt"}, metrics=metrics)
        return parse_subtitle(fetch_subtitle(result.get("link"), metrics=metrics))


def parse_subtitle(raw):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        guess = from_bytes(raw).best()
        if not guess:
            raise Problem("Unsupported subtitle encoding.")
        text = str(guess)
    try:
        track = pysubs2.SSAFile.from_string(text)
    except (pysubs2.exceptions.Pysubs2Error, ValueError, IndexError):
        raise Problem("Could not read this subtitle. Try an SRT, VTT or ASS file.")
    cues = [
        [line.start / 1000, line.end / 1000, line.plaintext.strip()]
        for line in track
        if line.is_text and line.end > line.start and line.plaintext.strip()
    ]
    if not cues:
        raise Problem("No timed captions found in this file.")
    return {"cues": sorted(cues), "srt": track.to_string("srt")}
