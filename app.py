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
from pathlib import Path, PureWindowsPath
from threading import Lock, Timer

import requests
from flask import (
    Flask,
    Response,
    abort,
    g,
    jsonify,
    render_template,
    request,
    send_file,
)
from imageio_ffmpeg import get_ffmpeg_exe
from waitress import serve

import provider
from provider import Problem
from stremio import Stream, local_request, video_type
from subtitle_downloader import CONFIG_FILE, VIDEO_EXTENSIONS, calculate_hash

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = provider.MAX_SUBTITLE
app.config["OFFLINE_DIR"] = (
    Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
    / "Subframe"
    / "Offline"
)
languages = json.loads(
    Path(__file__).with_name("languages.json").read_text(encoding="utf8")
)
movies = OrderedDict()
lock = Lock()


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
                "default-src 'self'; media-src 'self' blob:; "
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
    if request.endpoint == "how_it_works" and hasattr(g, "page_nonce"):
        nonce = f"'nonce-{g.page_nonce}'"
        response.headers["Content-Security-Policy"] += (
            f"; script-src {nonce} "
            "https://cdn.jsdelivr.net/npm/three@0.164.1/build/three.module.min.js; "
            f"style-src {nonce} https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com"
        )
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(Problem)
def report(error):
    return jsonify(error=str(error)), error.status


@app.errorhandler(requests.RequestException)
def offline(_error):
    return jsonify(
        error="Could not reach OpenSubtitles. Check your connection and retry."
    ), 502


@app.get("/how-it-works")
@app.get("/how-it-works.html")
@app.get("/")
def how_it_works():
    g.page_nonce = secrets.token_urlsafe(24)
    return render_template("how-it-works.html", nonce=g.page_nonce)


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
    folder = app.config["OFFLINE_DIR"]
    suffix = Path(source.name).suffix.lower()
    key = secrets.token_hex(24) + (suffix if suffix in VIDEO_EXTENSIONS else ".mkv")
    temp = folder / (key + ".part")
    with local_request("GET", source.url, timeout=60) as upstream:
        if upstream.status_code != 200:
            raise Problem("Stremio could not provide the complete video.", 502)
        video_type(upstream)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with temp.open("xb") as target:
                for block in upstream.iter_content(256 * 1024):
                    if target.tell() + len(block) > source.size:
                        raise Problem("The stream size changed. Reopen the movie.")
                    target.write(block)
                if target.tell() != source.size:
                    raise Problem("Incomplete stream. Try saving again.")
            temp.rename(folder / key)
        except requests.RequestException:
            raise Problem("Stream interrupted. Check Stremio and try again.", 502)
        except OSError:
            raise Problem("Could not save the movie. Check free disk space.")
        finally:
            temp.unlink(missing_ok=True)
    return {"key": key}


def offline_path():
    key = body().get("key", "")
    if not re.fullmatch(r"[a-f0-9]{48}\.[a-z0-9]+", key) or (
        Path(key).suffix not in VIDEO_EXTENSIONS
    ):
        raise Problem("Invalid offline movie.")
    return app.config["OFFLINE_DIR"] / key


@app.post("/api/offline/open")
def open_offline():
    path = offline_path()
    if not path.is_file():
        raise Problem("Offline copy missing. Reopen the stream in Stremio.", 404)
    return {"id": register_movie(path, calculate_hash(path))}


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
        return path.media(request.method, request.headers.get("Range"))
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
            "-i",
            f"http://127.0.0.1:{port}/media/{identifier}",
        ]
    return ["-protocol_whitelist", "file,pipe", "-i", str(source)]


def ffmpeg(*args):
    return [get_ffmpeg_exe(), "-nostdin", "-hide_banner", *args]


@app.get("/duration/<identifier>")
def duration(identifier):
    source = ffmpeg_input(identifier)
    try:
        # FFmpeg exits nonzero when asked for metadata without an output file.
        probe = subprocess.run(
            ffmpeg(*source), capture_output=True, timeout=25, check=False
        )
    except subprocess.TimeoutExpired:
        raise Problem("Video still buffering. Try compatibility mode again shortly.")
    except OSError:
        raise Problem("Could not start FFmpeg.")
    match = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", probe.stderr)
    if not match or b"Video:" not in probe.stderr:
        raise Problem("Cannot decode this video with FFmpeg.")
    hours, minutes, seconds = map(float, match.groups())
    return {"duration": hours * 3600 + minutes * 60 + seconds}


@app.get("/compatible/<identifier>")
def compatible(identifier):
    source = ffmpeg_input(identifier)
    start = request.args.get("start", 0, type=float)
    if not math.isfinite(start) or start < 0:
        abort(400)

    def stream():
        command = ffmpeg(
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
        )
        with subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        ) as proc:
            try:
                while block := proc.stdout.read(65536):
                    yield block
            finally:
                if proc.poll() is None:
                    proc.kill()

    return Response(stream(), mimetype="video/mp4")


@app.post("/api/login")
def sign_in():
    return provider.login(body())


@app.post("/api/search")
def find_subtitles():
    data = body()
    if data.get("language") not in languages:
        raise Problem("Select a subtitle language.")
    if data.get("movie"):
        path, movie_hash = movie(data["movie"])
        name = path.name
        if isinstance(path, Stream) or path.parent == app.config["OFFLINE_DIR"]:
            title = data.get("title", "").strip() or getattr(path, "title", "")
            if not title or len(title) > 250 or "://" in title:
                raise Problem("Enter a movie title to search for stream subtitles.")
            # A manually corrected title takes priority over the detected movie.
            if (
                isinstance(path, Stream)
                and title == path.title
                and data.get("method") != "title"
            ):
                movie_hash = path.movie_hash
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
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}/"
    if args.open and already_running(url):
        webbrowser.open(url)
        raise SystemExit
    print(f"Starting Subframe at {url}  (Ctrl+C to stop)", flush=True)
    if args.open:
        Timer(1, webbrowser.open, args=[url]).start()
    serve(
        app,
        host="127.0.0.1",
        port=args.port,
        threads=8,
        max_request_body_size=provider.MAX_SUBTITLE + 1024,
        outbuf_high_watermark=2097152,
    )
