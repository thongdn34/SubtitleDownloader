"""OpenSubtitles network requests and subtitle parsing for the local player."""

import json
import re
from pathlib import Path

import pysubs2
from charset_normalizer import from_bytes

from opensubtitles import MAX_SUBTITLE, Problem, api, authenticate, fetch_subtitle
from subtitle_downloader import subtitle_score

LANGUAGES = json.loads(Path(__file__).with_name("languages.json").read_text(encoding="utf-8"))
RELEASE_TAGS = re.compile(
    r"\b(?:(?:2160|1080|720|480)p?|4k|web[- ]?(?:dl|rip)|blu[- ]?ray|brrip|"
    r"hdrip|hdtv|dvdrip|remux|hevc|[xh]26[45]|aac|ddp[\d.]*|dts)\b",
    re.IGNORECASE | re.ASCII,
)


def login(data):
    return {"token": authenticate(data)}


def title_params(filename):
    stem = re.sub(r"\.[^.]+$", "", filename).replace(".", " ").replace("_", " ").strip()
    episode = re.search(r"\bS(\d{1,2})\s*E(\d{1,3})\b", stem, re.IGNORECASE | re.ASCII)
    year = re.search(r"\b(?:19|20)\d{2}\b", stem[1:], re.ASCII)
    if episode:
        title = stem[: episode.start()]
    elif year:
        title = stem[: year.start() + 1]
    else:
        title = stem
    title = " ".join(RELEASE_TAGS.sub(" ", title).split()).strip(" ([.-")
    params = {"query": title or stem}
    if episode:
        params.update(season_number=int(episode[1]), episode_number=int(episode[2]))
    return params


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


def ranked_files(items):
    files = {}
    candidates = []
    for item in items:
        attrs = item.get("attributes") or {}
        if attrs.get("files"):
            candidates.append(
                {**attrs, "download_count": attrs.get("download_count") or 0}
            )
    for attrs in sorted(
        candidates, key=lambda a: subtitle_score({"attributes": a}), reverse=True
    ):
        for entry in attrs.get("files") or []:
            try:
                file_id = int(entry.get("file_id"))
            except (TypeError, ValueError):
                continue
            if file_id < 1 or file_id in files:
                continue
            files[file_id] = {
                "id": file_id,
                "name": entry.get("file_name")
                or attrs.get("release")
                or f"Subtitle {file_id}",
                "language": attrs.get("language"),
                "downloads": attrs.get("download_count") or 0,
                "uploader": (attrs.get("uploader") or {}).get("name"),
                "match": bool(attrs.get("moviehash_match")),
                "trusted": bool(attrs.get("trusted")),
                "hi": bool(attrs.get("hearing_impaired")),
                "date": attrs.get("upload_date") or "",
            }
    return list(files.values())


def search(data, name, movie_hash):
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
    # Match the service's canonical first-page URL to avoid extra API calls.
    params = {"languages": ",".join(sorted(set(selected)))}
    if hearing != "include":
        params["hearing_impaired"] = hearing
    if page > 1:
        params["page"] = page
    if movie_hash and not override and data.get("method") != "title":
        result = api(
            "subtitles",
            data,
            params=dict(sorted({**params, "moviehash": movie_hash}.items())),
        )
        files = ranked_files(result.get("data") or [])
        if files or page > 1:
            return {
                "files": files,
                "method": "hash",
                "more": page < result.get("total_pages", 1),
            }
    params.update(title_params(name))
    params.update(override)
    params["query"] = params["query"].lower()
    result = api("subtitles", data, params=dict(sorted(params.items())))
    return {
        "files": ranked_files(result.get("data") or []),
        "method": "title",
        "more": page < result.get("total_pages", 1),
    }


def download(data):
    file_id = data.get("id")
    if type(file_id) is not int or file_id <= 0:
        raise Problem("Invalid subtitle file.")
    result = api("download", data, payload={"file_id": file_id, "sub_format": "srt"})
    return parse_subtitle(fetch_subtitle(result.get("link")))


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
