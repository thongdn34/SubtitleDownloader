"""Read seekable video from the local Stremio streaming service."""

import json
import re
import struct
from dataclasses import dataclass
from functools import cached_property
from pathlib import PureWindowsPath

import requests
from flask import Response

from opensubtitles import Problem
from subtitle_matching import title_params

ORIGIN = "http://127.0.0.1:11470"
LINK = re.compile(
    r"http://(?:127\.0\.0\.1|localhost):11470/([a-f0-9]{40})/([0-9]{1,8})(?:\?([^#\s]*))?",
    re.IGNORECASE,
)
CHUNK = 65536


def local_request(method, url, *, byte_range=None, timeout=12):
    headers = {"Accept-Encoding": "identity"}
    if byte_range:
        headers["Range"] = byte_range
    # Never send the stream link to an environment proxy or follow a redirect.
    with requests.Session() as session:
        session.trust_env = False
        try:
            return session.request(
                method,
                url,
                headers=headers,
                allow_redirects=False,
                stream=True,
                timeout=(3, timeout),
            )
        except requests.RequestException as exc:
            raise Problem(
                "Cannot reach Stremio. Start its desktop app and check the stream link.",
                502,
            ) from exc


def stream_name(base, index):
    # Some Stremio versions only provide a file list, others also set streamName.
    try:
        with local_request("GET", base + "/stats.json", timeout=3) as response:
            if response.status_code != 200 or "json" not in response.headers.get(
                "Content-Type", ""
            ):
                return ""
            raw = bytearray()
            for chunk in response.iter_content(CHUNK):
                raw.extend(chunk)
                if len(raw) > 1024 * 1024:
                    return ""
            data = json.loads(raw)
            name = data.get("streamName") or data["files"][index]["name"]
            return PureWindowsPath(name).name
    except (
        Problem,
        requests.RequestException,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ):
        return ""


def suggested_title(name):
    if not name:
        return ""
    params = title_params(name)
    title = params["query"]
    if not title:
        return ""
    if "season_number" in params:
        title += f" S{params['season_number']:02d}E{params['episode_number']:02d}"
    elif "year" in params:
        title += f" ({params['year']})"
    return title


def video_type(response):
    mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if not mime.startswith("video/") and mime not in (
        "application/octet-stream",
        "application/x-matroska",
    ):
        raise Problem(
            "Stremio did not return video. Check the file number in the link.", 502
        )
    return mime


@dataclass
class Stream:
    url: str
    name: str
    size: int
    title: str

    @classmethod
    def open(cls, link):
        match = LINK.fullmatch(link.strip()) if len(link) <= 8192 else None
        if not match:
            raise Problem(
                "Paste a local Stremio link like http://127.0.0.1:11470/<40-character hash>/0."
            )
        info_hash, index, query = match.groups()
        base = f"{ORIGIN}/{info_hash.lower()}/{index}"
        url = base + ("?" + query if query else "")
        with local_request("HEAD", url) as response:
            if response.status_code != 200:
                raise Problem(
                    "Stream unavailable. Start playback in Stremio and copy a fresh link.",
                    502,
                )
            video_type(response)
            size = response.headers.get("Content-Length", "")
        name = stream_name(base, int(index))
        return cls(
            url, name, int(size) if size.isdecimal() else 0, suggested_title(name)
        )

    @cached_property
    def movie_hash(self):
        """Use the OpenSubtitles checksum, never the unrelated Stremio info hash."""
        if self.size < CHUNK:
            return None
        value = self.size
        for start in (0, self.size - CHUNK):
            end = start + CHUNK - 1
            try:
                with local_request(
                    "GET", self.url, byte_range=f"bytes={start}-{end}", timeout=4
                ) as response:
                    expected = f"bytes {start}-{end}/{self.size}"
                    if (
                        response.status_code != 206
                        or response.headers.get("Content-Range") != expected
                    ):
                        return None
                    block = next(response.iter_content(CHUNK), b"")
                    if len(block) != CHUNK:
                        return None
                    value += sum(struct.unpack("<8192Q", block))
            except (Problem, requests.RequestException):
                return None
        return f"{value & 0xFFFFFFFFFFFFFFFF:016x}"

    def media(self, method, byte_range):
        if byte_range and not re.fullmatch(
            r"bytes=(?:[0-9]+-[0-9]*|-[0-9]+)", byte_range
        ):
            raise Problem("Invalid byte range.", 416)
        upstream = local_request(method, self.url, byte_range=byte_range, timeout=30)
        if upstream.status_code == 416:
            upstream.close()
            return Response(
                status=416, headers={"Content-Range": f"bytes */{self.size}"}
            )
        if upstream.status_code not in (200, 206):
            upstream.close()
            raise Problem("Stremio could not read this stream. Reload the link.", 502)
        try:
            mime = video_type(upstream)
        except Problem:
            upstream.close()
            raise
        headers = {
            key: upstream.headers[key]
            for key in ("Accept-Ranges", "Content-Range", "Content-Length")
            if key in upstream.headers
        }
        response = Response(
            upstream.iter_content(CHUNK),
            status=upstream.status_code,
            headers=headers,
            content_type=mime,
        )
        response.call_on_close(upstream.close)
        return response
