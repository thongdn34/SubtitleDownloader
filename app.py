"""Loopback-only web interface for the subtitle downloader."""

import argparse
import json
import math
import os
import re
import secrets
import subprocess
import webbrowser
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from threading import BoundedSemaphore, Event, Lock, Timer

import requests
from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    render_template,
    request,
    send_file,
)
from waitress import serve

import embedded_subtitles
import provider
from offline import DEFAULT_QUOTA, GIB, OfflineSaves, valid_key
from provider import Problem
from stremio import Stream
from subtitle_downloader import CONFIG_FILE, VIDEO_EXTENSIONS, calculate_hash

app = Flask(__name__)
APP_DIR = Path(__file__).resolve().parent
PORTABLE_VERSION = APP_DIR / "VERSION"
app.config["MAX_CONTENT_LENGTH"] = provider.MAX_SUBTITLE
app.config["OFFLINE_QUOTA"] = DEFAULT_QUOTA
app.config["OFFLINE_DIR"] = (
    Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
    / "Subframe"
    / "Offline"
)
WAITRESS_OPTIONS = {
    "host": "127.0.0.1",
    "threads": 8,
    "max_request_body_size": provider.MAX_SUBTITLE + 1024,
    "outbuf_high_watermark": 2 * 1024 * 1024,
}
languages = provider.LANGUAGES
movies = OrderedDict()
lock = Lock()
offline_saves = OfflineSaves()
# Keep a separate allowance for FFmpeg's internal Stremio reads. With eight
# Waitress threads, these three limits leave capacity for interactive requests.
ffmpeg_slots = BoundedSemaphore(2)
relay_slots = BoundedSemaphore(2)
stream_slots = BoundedSemaphore(3)
relay_token = secrets.token_urlsafe(24)
transcode_lock = Lock()
transcodes = {}


@dataclass
class Transcode:
    revision: int
    process: subprocess.Popen | None = None
    cancelled: bool = False
    finished: Event = field(default_factory=Event)


@app.before_request
def protect_local_files():
    if request.host.split(":")[0] not in {"127.0.0.1", "localhost"}:
        abort(403)
    if request.headers.get("Sec-Fetch-Site") == "cross-site":
        abort(403)
    if request.method == "POST":
        if request.headers.get("Origin") != request.host_url.rstrip("/"):
            abort(403)
        if request.headers.get("X-Subframe") != "1":
            abort(403)


@app.after_request
def protect_response(response):
    response.headers.update(
        {
            "Content-Security-Policy": (
                "default-src 'self'; script-src 'self'; media-src 'self' blob:; "
                "img-src 'self' data: https://images.metahub.space; "
                "connect-src 'self' https://link.stremio.com https://api.strem.io "
                "https://v3-cinemeta.strem.io https://cinemeta-catalogs.strem.io; "
                "object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            ),
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Cross-Origin-Resource-Policy": "same-origin",
        }
    )
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(Problem)
def report(error):
    data = {"error": str(error)}
    if error.code:
        data["code"] = error.code
    response = jsonify(data)
    if error.retry_after:
        response.headers["Retry-After"] = str(error.retry_after)
    return response, error.status


@app.errorhandler(requests.RequestException)
def offline(error):
    if isinstance(error, requests.Timeout):
        return jsonify(error="OpenSubtitles took too long to respond.", code="provider_timeout"), 504
    return jsonify(
        error="Could not reach OpenSubtitles. Check your connection and retry.",
        code="provider_unavailable",
    ), 502


@app.get("/how-it-works")
@app.get("/how-it-works.html")
@app.get("/")
def how_it_works():
    return render_template("how-it-works.html")


@app.get("/home")
@app.get("/player")
def home():
    try:
        language = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig")).get(
            "language"
        )
    except (OSError, ValueError, AttributeError):
        language = None
    return render_template(
        "index.html",
        languages=languages,
        chat_url=os.environ.get("SUBFRAME_CHAT_URL", ""),
        default=language
        if isinstance(language, str) and language in languages
        else "vi",
    )


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise Problem("Invalid request.")
    for key in (
        "key",
        "token",
        "path",
        "name",
        "hash",
        "language",
        "movie",
        "url",
        "title",
    ):
        if key in data and not isinstance(data[key], str):
            raise Problem("Invalid request.")
    return data


@app.post("/api/open")
def open_movie():
    value = body().get("path", "").strip().strip('"')
    path = Path(value)
    if not path.is_absolute() or value.startswith(("\\\\", "//")) or "\0" in value:
        raise Problem("Paste the full local path to a movie file.")
    try:
        path = path.resolve(strict=True)
        if path.suffix.lower() not in VIDEO_EXTENSIONS or not path.is_file():
            raise Problem("Choose an MP4, MKV, MOV, AVI, WMV, WebM or M4V video file.")
        movie_hash = calculate_hash(path)
    except (OSError, ValueError, RuntimeError):
        raise Problem("Cannot open this movie. Check the path and file permissions.")
    return {"id": register_movie(path, movie_hash), "name": path.name}


@app.post("/api/stream")
def open_stream():
    source = Stream.open(body().get("url", ""))
    return {
        "id": register_movie(source),
        "name": source.name,
        "title": source.title,
        "size": source.size,
    }


def register_movie(source, movie_hash=None):
    identifier = secrets.token_urlsafe(24)
    with lock:
        movies[identifier] = (source, movie_hash)
        if len(movies) > 64:
            movies.popitem(last=False)
    return identifier


def movie(identifier):
    with lock:
        if identifier not in movies:
            raise Problem("Reopen your movie to continue.", 404)
        movies.move_to_end(identifier)
        return movies[identifier]


@app.post("/api/offline/save")
def save_stream():
    source, _ = movie(body().get("movie"))
    if not isinstance(source, Stream) or not source.size:
        raise Problem("A Stremio stream with a known size is required.")
    return offline_saves.start(source, app.config["OFFLINE_DIR"], app.config["OFFLINE_QUOTA"]), 202


def offline_path():
    key = body().get("key", "")
    if not valid_key(key):
        raise Problem("Invalid offline movie.")
    return app.config["OFFLINE_DIR"] / key


@app.post("/api/offline/status")
def offline_status():
    return offline_saves.status(offline_path())


@app.post("/api/offline/cancel")
def cancel_offline():
    return offline_saves.status(offline_path(), cancel=True)


@app.get("/api/offline/usage")
def offline_usage():
    try:
        saved, partial = offline_saves.usage(app.config["OFFLINE_DIR"])
    except OSError:
        raise Problem("Could not check offline storage.", 503) from None
    return {"saved": saved, "partial": partial, "quota": app.config["OFFLINE_QUOTA"]}


@app.post("/api/offline/open")
def open_offline():
    path = offline_path()
    try:
        if not path.is_file():
            raise FileNotFoundError
        movie_hash = calculate_hash(path)
    except FileNotFoundError:
        raise Problem("Offline copy missing. Reopen the stream in Stremio.", 404, code="offline_copy_missing") from None
    except OSError:
        raise Problem("Could not read the offline copy. Check its permissions.", 503, code="offline_unavailable") from None
    return {"id": register_movie(path, movie_hash)}


@app.post("/api/offline/remove")
def remove_offline():
    try:
        offline_path().unlink(missing_ok=True)
    except OSError:
        raise Problem("Close any players using this movie and try again.")
    return {"removed": True}


@app.get("/media/<identifier>")
def media(identifier):
    path, _ = movie(identifier)
    if isinstance(path, Stream):
        internal = request.headers.get("X-Subframe-Relay") == relay_token
        slots = relay_slots if internal else stream_slots
        if not slots.acquire(blocking=False):
            raise Problem("Stremio playback is busy. Close another stream and retry.", 503)
        try:
            response = path.media(request.method, request.headers.get("Range"))
        except Exception:
            slots.release()
            raise
        response.call_on_close(slots.release)
        return response
    if not path.is_file():
        abort(404)
    return send_file(
        path,
        conditional=True,
        mimetype={
            ".m4v": "video/mp4",
            ".mkv": "video/x-matroska",
            ".mov": "video/quicktime",
        }.get(path.suffix.lower()),
    )


def ffmpeg_input(identifier):
    source, _ = movie(identifier)
    if isinstance(source, Stream):
        # Reuse the validated range relay. Never hand the submitted URL to FFmpeg.
        port = int(request.environ["SERVER_PORT"])
        return [
            "-protocol_whitelist",
            "http,tcp",
            "-format_whitelist",
            "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,avi,asf,mpegts,mpeg",
            "-rw_timeout",
            "20000000",
            "-headers",
            f"X-Subframe-Relay: {relay_token}\r\n",
            "-i",
            f"http://127.0.0.1:{port}/media/{identifier}",
        ]
    return ["-protocol_whitelist", "file,pipe", "-i", str(source)]


def ffmpeg_executable():
    if PORTABLE_VERSION.is_file():
        path = Path(os.environ.get("IMAGEIO_FFMPEG_EXE") or APP_DIR.parent / "ffmpeg.exe")
        if path.is_absolute() and path.is_file():
            return str(path)
        raise Problem(
            "Put ffmpeg.exe next to Start Subframe.bat, then try compatibility mode again.", 503
        )
    from imageio_ffmpeg import get_ffmpeg_exe

    try:
        return get_ffmpeg_exe()
    except RuntimeError:
        raise Problem("Could not find FFmpeg. Check the local installation.", 503) from None


@app.post("/api/embedded/<action>")
def embedded_track(action):
    if action not in {"tracks", "extract"}:
        abort(404)
    data = body()
    path, _ = movie(data.get("movie"))
    index = data.get("track")
    if action == "extract" and (type(index) is not int or index < 0):
        raise Problem("Choose an embedded subtitle track.")
    source = embedded_subtitles.local_input(path)
    if not ffmpeg_slots.acquire(blocking=False):
        raise Problem("FFmpeg is busy. Try again or close another player.", 503)
    try:
        executable = ffmpeg_executable()
        if action == "extract":
            return embedded_subtitles.extract_track(executable, source, index)
        return {"tracks": embedded_subtitles.list_tracks(executable, source)}
    finally:
        ffmpeg_slots.release()


@app.get("/duration/<identifier>")
def duration(identifier):
    source = ffmpeg_input(identifier)
    if not ffmpeg_slots.acquire(blocking=False):
        raise Problem("Compatibility playback is busy. Close another player and retry.", 503)
    try:
        # FFmpeg exits nonzero when asked for metadata without an output file.
        probe = subprocess.run(
            [ffmpeg_executable(), "-nostdin", "-hide_banner", *source],
            capture_output=True, timeout=25, check=False,
        )
    except subprocess.TimeoutExpired:
        raise Problem("Video still buffering. Try compatibility mode again shortly.")
    except OSError:
        raise Problem("Could not start FFmpeg.")
    finally:
        ffmpeg_slots.release()
    match = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", probe.stderr)
    if not match or b"Video:" not in probe.stderr:
        raise Problem("Cannot decode this video with FFmpeg.")
    hours, minutes, seconds = map(float, match.groups())
    return {"duration": hours * 3600 + minutes * 60 + seconds}


@app.get("/compatible/<identifier>")
def compatible(identifier):
    source = ffmpeg_input(identifier)
    start = request.args.get("start", 0, type=float)
    revision = request.args.get("revision", 0, type=int)
    if not math.isfinite(start) or start < 0:
        abort(400)
    executable = ffmpeg_executable()
    if request.method == "HEAD":
        return Response(mimetype="video/mp4")

    # A newer seek replaces the encoder for the same movie handle.
    busy = "Compatibility playback is busy. Close another player or try again."
    with transcode_lock:
        previous = transcodes.get(identifier)
        if previous:
            if revision < previous.revision:
                abort(409)
            previous.cancelled = True
            if previous.process and previous.process.poll() is None:
                previous.process.kill()
    if previous and not previous.finished.wait(0.25):
        raise Problem(busy, 503)
    transcode = Transcode(revision)
    with transcode_lock:
        if identifier in transcodes or not ffmpeg_slots.acquire(blocking=False):
            raise Problem(busy, 503)
        transcodes[identifier] = transcode

    def release():
        with transcode_lock:
            if transcodes.get(identifier) is transcode:
                del transcodes[identifier]
                ffmpeg_slots.release()
                transcode.finished.set()

    def stream():
        try:
            yield from encode()
        finally:
            release()

    def encode():
        command = [
            executable,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            str(start),
            *source,
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-vf",
            "scale=-2:min(720\\,trunc(ih/2)*2)",
            "-c:v",
            "libx264",
            "-threads",
            "3",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "30",
            "-c:a",
            "aac",
            "-ac",
            "2",
            "-movflags",
            "frag_keyframe+empty_moov+default_base_moof",
            "-f",
            "mp4",
            "pipe:1",
        ]
        with transcode_lock:
            if transcode.cancelled:
                return
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            transcode.process = proc
        with proc:
            try:
                while block := proc.stdout.read(65536):
                    yield block
            finally:
                if proc.poll() is None:
                    proc.kill()

    response = Response(stream(), mimetype="video/mp4")
    response.call_on_close(release)
    return response


@app.post("/api/login")
def sign_in():
    return provider.login(body())


@app.post("/api/search")
def find_subtitles():
    data = body()
    if data.get("movie"):
        path, movie_hash = movie(data["movie"])
        name = path.name
        if isinstance(path, Stream) or path.parent == app.config["OFFLINE_DIR"]:
            title = data.get("title", "").strip() or getattr(path, "title", "")
            match = data.get("match")
            custom_title = isinstance(match, dict) and "title" in match
            if not custom_title and (not title or len(title) > 250 or "://" in title):
                raise Problem("Enter a movie title to search for stream subtitles.")
            # A manually corrected title takes priority over the detected movie.
            if (
                isinstance(path, Stream)
                and title == path.title
                and not match
                and data.get("method") != "title"
            ):
                movie_hash = path.movie_hash
            if not isinstance(path, Stream) or not name or title != path.title:
                name = title + ".mkv"
    else:
        name = PureWindowsPath(data.get("name", "")).name
        movie_hash = data.get("hash", "")
        if not name or (movie_hash and not re.fullmatch("[0-9a-f]{16}", movie_hash)):
            raise Problem("Choose a movie first.")
    return provider.search(data, name, movie_hash)


@app.post("/api/download")
def download():
    return provider.download(body())


@app.post("/api/local")
def local_captions():
    return provider.parse_subtitle(request.get_data())


def already_running(url):
    try:
        page = requests.get(url, timeout=0.6, allow_redirects=False)
        return page.ok and "<title>Subframe" in page.text
    except requests.RequestException:
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--open", action=argparse.BooleanOptionalAction, default=False)
    version = (
        PORTABLE_VERSION.read_text(encoding="utf-8").strip()
        if PORTABLE_VERSION.is_file()
        else "source checkout"
    )
    parser.add_argument("--version", action="version", version=f"Subframe {version}")
    parser.add_argument("--offline-quota-gib", type=int, default=DEFAULT_QUOTA // GIB)
    args = parser.parse_args()
    if args.offline_quota_gib <= 0:
        parser.error("--offline-quota-gib must be greater than zero")
    app.config["OFFLINE_QUOTA"] = args.offline_quota_gib * GIB
    url = f"http://127.0.0.1:{args.port}/"
    if args.open and already_running(url):
        webbrowser.open(url)
        raise SystemExit
    print(f"Starting Subframe at {url}  (Ctrl+C to stop)", flush=True)
    if args.open:
        Timer(1, webbrowser.open, args=[url]).start()
    serve(app, port=args.port, **WAITRESS_OPTIONS)
