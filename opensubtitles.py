"""Shared OpenSubtitles API and signed file transport."""

import hmac
import json
import os
import re
import sys
from collections import OrderedDict
from contextlib import contextmanager
from email.utils import format_datetime, parsedate_to_datetime
from math import ceil
from secrets import token_bytes
from threading import Lock
from time import monotonic, time
from urllib.parse import urljoin, urlsplit

import requests

API_BASE = "https://api.opensubtitles.com/api/v1"
VIP_HOST = "vip-api.opensubtitles.com"
USER_AGENT = "WindowsSubtitleDownloader v1.0"
MAX_SUBTITLE = 4 * 1024 * 1024
SEARCH_CACHE_ENTRIES = 128
SEARCH_CACHE_BYTES = 32 * 1024
SEARCH_CACHE_TTL = 60
_search_cache = OrderedDict()
_cache_lock = Lock()
_cache_secret = token_bytes(32)
_LATENCY_LIMITS = (50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000)
_HTTP_DATE = re.compile(
    r"[A-Z][a-z]{2}, [0-9]{2} [A-Z][a-z]{2} [0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2} GMT"
)


class Problem(Exception):
    def __init__(self, message, status=400, *, code=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after


def latency_bucket(seconds):
    milliseconds = seconds * 1000
    return next((f"le_{limit}ms" for limit in _LATENCY_LIMITS if milliseconds <= limit), "gt_25000ms")


class ProviderMetrics:
    def __init__(self, operation):
        self.operation = operation
        self.enabled = os.environ.get("SUBFRAME_PROVIDER_METRICS") == "1"
        self.started = monotonic()
        self.requests = 0
        self.quota_errors = 0
        self.cache_hits = 0
        self.latencies = {}
        self.outcome = "ok"

    def __enter__(self):
        return self

    def __exit__(self, _kind, error, _traceback):
        if not self.enabled:
            return
        status, outcome = 200, self.outcome
        if isinstance(error, Problem):
            status, outcome = error.status, error.code or "request_error"
        elif isinstance(error, requests.Timeout):
            status, outcome = 504, "provider_timeout"
        elif isinstance(error, requests.RequestException):
            status, outcome = 502, "provider_unavailable"
        elif error:
            status, outcome = 500, "internal_error"
        entry = {
            "event": "subtitle_api", "path": f"/api/{self.operation}", "status": status,
            "outcome": outcome, "durationBucket": latency_bucket(monotonic() - self.started),
            "providerRequests": self.requests, "providerQuotaErrors": self.quota_errors,
            "providerLatencyBuckets": self.latencies, "cacheHits": self.cache_hits,
        }
        try:
            print(json.dumps(entry, separators=(",", ":")), file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass


@contextmanager
def observe_request(metrics):
    if not metrics or not metrics.enabled:
        yield
        return
    metrics.requests += 1
    started = monotonic()
    try:
        yield
    except Problem as error:
        if error.code == "provider_quota":
            metrics.quota_errors += 1
        raise
    finally:
        bucket = latency_bucket(monotonic() - started)
        metrics.latencies[bucket] = metrics.latencies.get(bucket, 0) + 1


def retry_seconds(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9]{1,5}", value):
        seconds = int(value)
    elif _HTTP_DATE.fullmatch(value):
        try:
            # Round up so a manual retry cannot precede the provider's deadline.
            deadline = parsedate_to_datetime(value)
            if format_datetime(deadline, usegmt=True) != value:
                return None
            seconds = ceil(deadline.timestamp() - time())
        except (ValueError, OverflowError, OSError):
            return None
    else:
        return None
    return seconds if 0 < seconds <= 86400 else None


def check_backoff(response, *, api_response=False):
    if response.status_code == 429 or (api_response and response.status_code == 406):
        raise Problem(
            "OpenSubtitles quota reached.", 429, code="provider_quota",
            retry_after=retry_seconds(response.headers.get("Retry-After")),
        )
    if response.status_code == 503:
        raise Problem(
            "OpenSubtitles is temporarily unavailable.", 502, code="provider_unavailable",
            retry_after=retry_seconds(response.headers.get("Retry-After")),
        )


def search_cache_lifetime(headers):
    control = headers.get("Cache-Control", "")
    if not isinstance(control, str) or '"' in control or "\\" in control:
        return 0
    directives = [value.strip().lower() for value in control.split(",")]
    names = [value.split("=", 1)[0].strip() for value in directives]
    if (
        "public" not in directives
        or any(name in names for name in ("no-store", "no-cache", "private"))
        or "Set-Cookie" in headers
        or "no-cache" in headers.get("Pragma", "").lower()
        or any(name.strip().lower() not in ("", "api-key", "authorization", "user-agent", "accept")
               for name in headers.get("Vary", "").split(","))
    ):
        return 0
    ages = [value for name, value in zip(names, directives) if name == "max-age"]
    if len(ages) != 1 or not re.fullmatch(r"max-age=[0-9]{1,9}", ages[0]):
        return 0
    lifetime = int(ages[0].split("=")[1])
    shared_ages = [value for name, value in zip(names, directives) if name == "s-maxage"]
    if shared_ages:
        if len(shared_ages) != 1 or not re.fullmatch(r"s-maxage=[0-9]{1,9}", shared_ages[0]):
            return 0
        lifetime = min(lifetime, int(shared_ages[0].split("=")[1]))
    age = headers.get("Age", "0").strip()
    return min(SEARCH_CACHE_TTL, lifetime - int(age)) if re.fullmatch(r"[0-9]{1,9}", age) else 0


def project_fields(source, names, secrets):
    fields = {}
    for name in names.split():
        value = source.get(name)
        if type(value) not in (str, int, float, bool, type(None)):
            raise ValueError("Unexpected metadata type")
        if isinstance(value, str) and (
            len(value) > 512 or "//" in value
            or any(secret and secret in value for secret in secrets)
        ):
            raise ValueError("Unexpected metadata text")
        if name in source:
            fields[name] = value
    return fields


def cacheable_metadata(result, secrets):
    # Only keep fields read by the ranker. Never keep nested provider objects wholesale.
    if result.keys() - {"data", "total_pages", "page", "per_page", "total_count"}:
        return None
    pages = result.get("total_pages", 1)
    if type(pages) is not int or not 0 <= pages <= 2**53 - 1 or not isinstance(result.get("data"), list):
        return None
    try:
        rows = []
        for row in result["data"]:
            attrs = row["attributes"]
            files = attrs["files"]
            if not isinstance(files, list):
                return None
            metadata = project_fields(attrs, "language release download_count ratings moviehash_match trusted hearing_impaired upload_date", secrets)
            metadata["files"] = [project_fields(file, "file_id file_name", secrets) for file in files]
            for name, fields in (("feature_details", "parent_title title movie_name year season_number episode_number"),
                                 ("uploader", "name")):
                if isinstance(attrs.get(name), dict):
                    metadata[name] = project_fields(attrs[name], fields, secrets)
            rows.append({"attributes": metadata})
        projected = json.dumps({"total_pages": pages, "data": rows}, separators=(",", ":"), allow_nan=False)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return projected if len(projected) <= SEARCH_CACHE_BYTES else None


def cached_search(cache_key):
    with _cache_lock:
        entry = _search_cache.pop(cache_key, None)
        if entry and entry[0] > monotonic():
            _search_cache[cache_key] = entry
            return json.loads(entry[1])
    return None


def remember_search(cache_key, started, headers, result, secrets):
    lifetime = search_cache_lifetime(headers)
    if lifetime <= 0:
        return
    metadata = cacheable_metadata(result, secrets)
    if metadata is None:
        return
    with _cache_lock:
        expires = started + lifetime
        if expires <= monotonic():
            return
        _search_cache[cache_key] = (expires, metadata)
        _search_cache.move_to_end(cache_key)
        if len(_search_cache) > SEARCH_CACHE_ENTRIES:
            _search_cache.popitem(last=False)


def explicit_auth(request):
    # A callable bypasses Requests' implicit .netrc lookup.
    return request


def api(endpoint, data, *, params=None, payload=None, metrics=None, cache_search=False):
    key = data.get("key", "")
    key = key.strip() if isinstance(key, str) else ""
    if not re.fullmatch(r"[!-~]{1,512}", key):
        raise Problem("Enter a valid OpenSubtitles API key.", 401, code="invalid_key")
    headers = {"Api-Key": key, "User-Agent": USER_AGENT, "Accept": "application/json"}
    token = data.get("token") if endpoint != "login" else None
    api_base = API_BASE
    if token:
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token):
            raise Problem("Sign in to OpenSubtitles again.", 401, code="auth_required")
        headers["Authorization"] = "Bearer " + token
        if data.get("apiHost") == VIP_HOST:
            api_base = f"https://{VIP_HOST}/api/v1"
    endpoint_url = f"{api_base}/{endpoint}"
    cache_key = None
    if endpoint == "subtitles" and payload is None and cache_search:
        # The keyed digest covers the effective authorization, tier and entire query.
        scope = json.dumps([endpoint_url, key, token or "", params], sort_keys=True).encode()
        cache_key = hmac.digest(_cache_secret, scope, "sha256")
        if (result := cached_search(cache_key)) is not None:
            if metrics:
                metrics.cache_hits += 1
            return result

    url = endpoint_url
    for attempt in range(4):
        started = monotonic()
        with observe_request(metrics):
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
            if endpoint == "subtitles" and payload is None and response.status_code in (301, 302, 303, 307, 308):
                # Only the query may change when resending credentials.
                location = response.headers.get("Location")
                if not location:
                    raise Problem("Missing OpenSubtitles search redirect.", 502, code="provider_unavailable")
                try:
                    target = urlsplit(urljoin(url, location))
                except ValueError:
                    raise Problem("Invalid OpenSubtitles search redirect.", 502, code="provider_unavailable") from None
                if target._replace(query="", fragment="").geturl() != endpoint_url:
                    raise Problem("Unexpected OpenSubtitles search redirect.", 502, code="provider_unavailable")
                url = endpoint_url + "?" + target.query
                continue
            if response.status_code in (401, 403):
                if endpoint == "login":
                    raise Problem("Check your API key, username and password.", 401, code="invalid_login")
                code = "auth_required" if token else "invalid_key"
                raise Problem("OpenSubtitles rejected your credentials.", 401, code=code)
            check_backoff(response, api_response=True)
            if endpoint == "subtitles" and response.status_code in (400, 404, 422) and params and "moviehash" in params:
                # An unrecognized hash can still have good title matches.
                return {"data": []}
            if response.status_code != 200:
                raise Problem(
                    f"OpenSubtitles returned HTTP {response.status_code}. Try again later.", 502,
                    code="provider_unavailable",
                )
            try:
                result = response.json()
            except ValueError:
                result = None
            if not isinstance(result, dict):
                raise Problem("Unexpected response from OpenSubtitles.", 502, code="provider_unavailable")
        if cache_key is not None and attempt == 0:
            remember_search(cache_key, started, response.headers, result, (key, token))
        return result
    raise Problem("Too many OpenSubtitles search redirects.", 502, code="provider_unavailable")


def login_session(data, *, metrics=None):
    payload = {key: data.get(key) for key in ("username", "password")}
    if not all(isinstance(value, str) and value for value in payload.values()):
        raise Problem("Enter both your username and password to sign in.")
    result = api("login", {"key": data.get("key", "")}, payload=payload, metrics=metrics)
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token):
        raise Problem("OpenSubtitles did not return a valid login token.", 401, code="invalid_login")
    return {"token": token, **({"apiHost": VIP_HOST} if result.get("base_url") == VIP_HOST else {})}


def authenticate(data):
    return login_session(data)["token"]


def fetch_subtitle(url, *, metrics=None):
    # The signed download URL needs no API key or login token.
    if not isinstance(url, str):
        raise Problem("Invalid subtitle download link.", 502, code="provider_unavailable")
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
            raise Problem("Invalid subtitle download link.", 502, code="provider_unavailable")
        with observe_request(metrics), requests.get(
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
                    raise Problem("Invalid subtitle download redirect.", 502, code="provider_unavailable") from None
                continue
            check_backoff(response)
            if response.status_code != 200:
                break
            raw = bytearray()
            for chunk in response.iter_content(65536):
                raw.extend(chunk)
                if len(raw) > MAX_SUBTITLE:
                    raise Problem("Subtitle is too large to preview.")
            return bytes(raw)
    raise Problem("The subtitle file could not be downloaded.", 502, code="provider_unavailable")
