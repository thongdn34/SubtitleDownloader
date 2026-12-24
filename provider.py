"""OpenSubtitles network requests and subtitle parsing for the local player."""

import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pysubs2
import requests
from charset_normalizer import from_bytes

from subtitle_downloader import API_BASE, USER_AGENT, clean_filename, subtitle_score

MAX_SUBTITLE = 4 * 1024 * 1024


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def api(endpoint, data, *, params=None, payload=None):
    key = data.get("key", "").strip()
    if not key or not re.fullmatch(r"[!-~]{1,512}", key):
        raise Problem("Enter a valid OpenSubtitles API key.", 401)
    headers = {"Api-Key": key, "User-Agent": USER_AGENT, "Accept": "application/json"}
    if data.get("token"):
        headers["Authorization"] = "Bearer " + data["token"]
    endpoint_url = f"{API_BASE}/{endpoint}"
    url = endpoint_url
    for attempt in range(4):
        response = requests.request(
            "GET" if payload is None else "POST",
            url,
            params=params if attempt == 0 else None,
            json=payload,
            headers=headers,
            timeout=(6, 25),
            allow_redirects=False,
        )
        if (
            endpoint != "subtitles"
            or payload is not None
            or response.status_code not in (301, 302, 303, 307, 308)
        ):
            break
        # OpenSubtitles normalizes search queries via redirects. Only the query
        # may change when resending the API key and optional login token.
        location = response.headers.get("Location")
        if not location:
            raise Problem("Missing OpenSubtitles search redirect.", 502)
        target = urlsplit(urljoin(url, location))
        if target._replace(query="", fragment="").geturl() != endpoint_url:
            raise Problem("Unexpected OpenSubtitles search redirect.", 502)
        url = endpoint_url + "?" + target.query
    else:
        raise Problem("Too many OpenSubtitles search redirects.", 502)
    if response.status_code in (401, 403):
        if endpoint == "login":
            raise Problem("Check your API key, username and password.", 401)
        raise Problem("Check your API key or sign in again under API key.", 401)
    if response.status_code in (406, 429):
        raise Problem(
            "OpenSubtitles request or download limit reached. Try again later.", 429
        )
    if response.status_code in (400, 404, 422) and params and "moviehash" in params:
        # An unrecognized hash can still have good title matches.
        return {"data": []}
    if response.status_code != 200:
        raise Problem(
            f"OpenSubtitles returned HTTP {response.status_code}. Try again later.", 502
        )
    result = response.json()
    if not isinstance(result, dict):
        raise Problem("Unexpected response from OpenSubtitles.", 502)
    return result


def login(data):
    payload = {key: data.get(key) for key in ("username", "password")}
    if not all(payload.values()):
        raise Problem("Enter both your username and password to sign in.")
    result = api("login", {"key": data.get("key", "")}, payload=payload)
    if not result.get("token"):
        raise Problem("OpenSubtitles did not return a login token.", 401)
    return {"token": result["token"]}


def title_params(filename):
    normalized = filename.replace("_", " ")
    stem = Path(normalized).stem
    episode = re.search(r"\bS(\d{1,2})E(\d{1,3})\b", stem, re.IGNORECASE)
    year = re.search(r"\b(?:19|20)\d{2}\b", stem[1:])
    title = clean_filename(normalized)
    if year and not episode:
        title = stem[: year.start() + 1].replace(".", " ").strip(" ([.-")
    params = {"query": title or stem.replace(".", " ")}
    if episode:
        params.update(season_number=int(episode[1]), episode_number=int(episode[2]))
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
    # Match the service's canonical first-page URL to avoid extra API calls.
    params = {"languages": data["language"]}
    if page > 1:
        params["page"] = page
    if movie_hash and data.get("method") != "title":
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
    url = result.get("link") or ""
    # The signed download URL needs no API key or login token.
    for _ in range(4):
        target = urlsplit(url)
        host = target.hostname or ""
        if target.scheme != "https" or not re.fullmatch(
            r"(?:[\w-]+\.)*opensubtitles\.(com|org)", host
        ):
            raise Problem("Invalid subtitle download link.", 502)
        with requests.get(
            url,
            stream=True,
            allow_redirects=False,
            timeout=(6, 25),
            headers={"User-Agent": USER_AGENT},
        ) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            if response.status_code != 200:
                break
            raw = bytearray()
            for chunk in response.iter_content(65536):
                raw.extend(chunk)
                if len(raw) > MAX_SUBTITLE:
                    raise Problem("Subtitle is too large to preview.")
            return parse_subtitle(bytes(raw))
    raise Problem("The subtitle file could not be downloaded.", 502)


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
