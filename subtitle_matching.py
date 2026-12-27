"""Filename hints and result ranking mirrored by cloudflare/matching.mjs."""

import re
import unicodedata
from datetime import date

from subtitle_downloader import subtitle_score

EXTENSION = re.compile(r"\.(?:mp4|mkv|avi|mov|wmv|webm|m4v|srt|vtt|ass|ssa|sub)$", re.I)
RELEASE_TAG = re.compile(
    r"\b(?:(?:2160|1080|720|480)p?|4k|web[- ]?(?:dl|rip)|blu[- ]?ray|brrip|"
    r"hdrip|hdtv|dvdrip|remux|imax|hevc|[xh]26[45]|aac|ddp[0-9.]*|dts)\b",
    re.I | re.ASCII,
)
EPISODE = re.compile(
    r"\b(?:s(?:eason\s*)?([0-9]{1,2})\s*e(?:pisode\s*)?([0-9]{1,3})"
    r"|([0-9]{1,2})x([0-9]{1,3}))\b",
    re.I | re.ASCII,
)
SPECIAL = re.compile(r"\s+(?:specials?|ova)\s*([0-9]{1,3})\b", re.I | re.ASCII)
YEAR = re.compile(r"(?:\s+|\s*[\[(])((?:18|19|20)[0-9]{2})[)\]]*$")
TITLE_CONNECTOR = re.compile(r"\b(?:after|before|from|in|of|since|to|until|year)$", re.I | re.ASCII)
GENERIC = re.compile(
    r"untitled(?: ?[0-9]+)?|(?:clip|file|recording|sample|video|vid|img) ?[0-9]+(?: [0-9]+)*"
    r"|movie 0[0-9]+|0[0-9]+|[0-9]{5,}"
)


def stem(name):
    return EXTENSION.sub("", re.split(r"[/\\]", name)[-1])


def normalized(name):
    if not isinstance(name, str):
        return ""
    text = unicodedata.normalize("NFKD", name.lower())
    return " ".join("".join(
        letter if letter.isalnum() else " "
        for letter in text if not unicodedata.category(letter).startswith("M")
    ).split())


def title_params(name):
    text = " ".join(re.sub(r"[._]+", " ", stem(name)).split())
    text = re.sub(r"^\[[^\[\]]+\]\s*(?=[^\s[0-9])", "", text)
    tag = RELEASE_TAG.search(text)
    if tag:
        text = text[:tag.start()].rstrip(" ([.-")
    episode = EPISODE.search(text)
    special = SPECIAL.search(text) if not episode else None
    title = text[:(episode or special).start()] if episode or special else text
    title = title.strip(" -").rstrip(" ([.-")
    title = re.sub(r"\s+BR$", "", title, flags=re.I | re.ASCII)
    params = {}
    year = YEAR.search(title)
    if (
        year and 1888 <= int(year[1]) <= date.today().year + 1
        and (year[0].lstrip()[0] in "([" or not TITLE_CONNECTOR.search(title[:year.start()]))
    ):
        title = title[:year.start()]
        params["year"] = int(year[1])
    params["query"] = title.strip(" ([.-)]")
    if episode:
        season, number = episode.groups()[:2] if episode[1] is not None else episode.groups()[2:]
        if int(number) > 0:
            params.update(season_number=int(season), episode_number=int(number))
    elif special and int(special[1]) > 0:
        params.update(season_number=0, episode_number=int(special[1]))
    return params


def ambiguous_title(title):
    text = normalized(title)
    return not text or bool(GENERIC.fullmatch(text)) or bool(RELEASE_TAG.fullmatch(text))


def integer(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,16}", value):
        value = int(value)
    if type(value) in (int, float) and 0 <= value <= 2**53 - 1 and int(value) == value:
        return int(value)
    return None


def quality(attrs, downloads):
    rating = attrs.get("ratings")
    try:
        rating = float(rating) if type(rating) in (int, float, str) else 0
    except (OverflowError, ValueError):
        rating = 0
    return subtitle_score({"attributes": {
        **attrs, "download_count": downloads, "ratings": rating if 0 <= rating <= 10 else 0,
    }})


def evidence(attrs, candidate, query, title, release):
    feature = attrs.get("feature_details")
    if not isinstance(feature, dict):
        feature = {}
    label = attrs.get("release") or candidate.get("file_name")
    parsed = title_params(label) if isinstance(label, str) else {}
    # A film title or series title match can come from catalog data or the release label.
    title_match = bool(title) and any(title == normalized(name) for name in (
        feature.get("parent_title"), feature.get("title"), feature.get("movie_name"),
        parsed.get("query"),
    ))
    actual_season = integer(feature.get("season_number"))
    actual_episode = integer(feature.get("episode_number")) or parsed.get("episode_number")
    if actual_season is None:
        actual_season = parsed.get("season_number")
    season = query.get("season_number")
    episode = query.get("episode_number")
    episode_match = episode is not None and actual_season == season and actual_episode == episode
    episode_mismatch = episode is not None and (
        (actual_season is not None and actual_season != season)
        or (actual_episode is not None and actual_episode != episode)
    )
    # An episode's upload can carry the series or episode year. It cannot disambiguate an episode.
    year = query.get("year") if episode is None else None
    actual_year = integer(feature.get("year")) or parsed.get("year")
    year_match = year is not None and actual_year == year
    year_mismatch = year is not None and actual_year is not None and actual_year != year
    release_match = bool(release) and any(
        release == normalized(stem(name))
        for name in (attrs.get("release"), candidate.get("file_name")) if isinstance(name, str)
    )
    hash_match = bool(attrs.get("moviehash_match"))
    reasons = [reason for flag, reason in (
        (hash_match, "hash"), (episode_match, "episode"), (title_match, "title"),
        (year_match, "year"), (release_match, "release"),
        (episode_mismatch, "different_episode"), (year_mismatch, "different_year"),
    ) if flag]
    # Keep explicit contradictions behind compatible or unknown metadata. The hash wins overall.
    rank = (
        32 * hash_match + 16 * (not (episode_mismatch or year_mismatch)) + 8 * episode_match
        + 4 * title_match + 2 * year_match + release_match
    )
    return rank, reasons


def ranked_files(items, query, name):
    title = normalized(query["query"])
    release = normalized(stem(name))
    if release == title or not title:
        release = ""
    rows = []
    for item in items if isinstance(items, list) else []:
        attrs = item.get("attributes") if isinstance(item, dict) else None
        if not isinstance(attrs, dict) or not isinstance(attrs.get("files"), list):
            continue
        downloads = integer(attrs.get("download_count")) or 0
        popularity = quality(attrs, downloads)
        for candidate in attrs["files"]:
            if not isinstance(candidate, dict) or not (file_id := integer(candidate.get("file_id"))):
                continue
            rank, reasons = evidence(attrs, candidate, query, title, release)
            uploader = attrs.get("uploader")
            rows.append({
                "id": file_id,
                "name": candidate.get("file_name") or attrs.get("release") or f"Subtitle {file_id}",
                "language": attrs.get("language"),
                "downloads": downloads,
                "uploader": uploader.get("name") if isinstance(uploader, dict) else None,
                "match": bool(attrs.get("moviehash_match")),
                "trusted": bool(attrs.get("trusted")),
                "hi": bool(attrs.get("hearing_impaired")),
                "date": attrs.get("upload_date") or "",
                "matchScore": rank * 2048 + popularity,  # One evidence tier outweighs quality.
                "matchReasons": reasons,
            })
    files = {}
    for row in sorted(rows, key=lambda row: row["matchScore"], reverse=True):
        files.setdefault(row["id"], row)
    return list(files.values())
