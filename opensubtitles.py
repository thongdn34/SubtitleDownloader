"""Shared OpenSubtitles API and signed file transport."""

import re
from urllib.parse import urljoin, urlsplit

import requests

API_BASE = "https://api.opensubtitles.com/api/v1"
USER_AGENT = "WindowsSubtitleDownloader v1.0"
MAX_SUBTITLE = 4 * 1024 * 1024


class Problem(Exception):
    def __init__(self, message, status=400, *, code=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after


def explicit_auth(request):
    # A callable bypasses Requests' implicit .netrc lookup.
    return request


def api(endpoint, data, *, params=None, payload=None):
    key = data.get("key", "").strip()
    if not key or not re.fullmatch(r"[!-~]{1,512}", key):
        raise Problem("Enter a valid OpenSubtitles API key.", 401, code="invalid_key")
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
            auth=explicit_auth,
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
        try:
            target = urlsplit(urljoin(url, location))
        except ValueError:
            raise Problem("Invalid OpenSubtitles search redirect.", 502) from None
        if target._replace(query="", fragment="").geturl() != endpoint_url:
            raise Problem("Unexpected OpenSubtitles search redirect.", 502)
        url = endpoint_url + "?" + target.query
    else:
        raise Problem("Too many OpenSubtitles search redirects.", 502)
    if response.status_code in (401, 403):
        if endpoint == "login":
            raise Problem("Check your API key, username and password.", 401, code="invalid_login")
        code = "auth_required" if data.get("token") else "invalid_key"
        raise Problem("OpenSubtitles rejected your credentials.", 401, code=code)
    if response.status_code in (406, 429):
        retry_after = response.headers.get("Retry-After")
        seconds = int(retry_after) if isinstance(retry_after, str) and re.fullmatch(r"[0-9]{1,5}", retry_after) else 0
        raise Problem(
            "OpenSubtitles quota reached.", 429, code="provider_quota",
            retry_after=seconds if 0 < seconds <= 86400 else None,
        )
    if response.status_code in (400, 404, 422) and params and "moviehash" in params:
        # An unrecognized hash can still have good title matches.
        return {"data": []}
    if response.status_code != 200:
        raise Problem(
            f"OpenSubtitles returned HTTP {response.status_code}. Try again later.", 502,
            code="provider_unavailable",
        )
    result = response.json()
    if not isinstance(result, dict):
        raise Problem("Unexpected response from OpenSubtitles.", 502)
    return result


def authenticate(data):
    payload = {key: data.get(key) for key in ("username", "password")}
    if not all(payload.values()):
        raise Problem("Enter both your username and password to sign in.")
    result = api("login", {"key": data.get("key", "")}, payload=payload)
    if not result.get("token"):
        raise Problem("OpenSubtitles did not return a login token.", 401, code="invalid_login")
    return result["token"]


def fetch_subtitle(url):
    # The signed download URL needs no API key or login token.
    if not isinstance(url, str):
        raise Problem("Invalid subtitle download link.", 502)
    for _ in range(4):
        try:
            target = urlsplit(url)
            allowed = (
                target.scheme == "https"
                and target.port in (None, 443)
                and target.username is None
                and target.password is None
                and re.fullmatch(r"(?:[a-z0-9-]+\.)*opensubtitles\.(com|org)", target.hostname or "")
            )
        except ValueError:
            allowed = False
        if not allowed:
            raise Problem("Invalid subtitle download link.", 502)
        with requests.get(
            url,
            stream=True,
            allow_redirects=False,
            timeout=(6, 25),
            headers={"User-Agent": USER_AGENT},
            auth=explicit_auth,
        ) as response:
            if response.is_redirect:
                try:
                    url = urljoin(url, response.headers["Location"])
                except (KeyError, ValueError):
                    raise Problem("Invalid subtitle download redirect.", 502) from None
                continue
            if response.status_code != 200:
                break
            raw = bytearray()
            for chunk in response.iter_content(65536):
                raw.extend(chunk)
                if len(raw) > MAX_SUBTITLE:
                    raise Problem("Subtitle is too large to preview.")
            return bytes(raw)
    raise Problem("The subtitle file could not be downloaded.", 502)
