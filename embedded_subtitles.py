"""List and extract timed text from local MP4 and Matroska files."""

import os
import re
import subprocess
from pathlib import Path
from threading import Event, Timer

from provider import MAX_SUBTITLE, Problem, parse_subtitle

FORMATS = {".mkv": "matroska", ".mp4": "mov"}
TEXT_CODECS = {"ass", "ssa", "subrip", "webvtt", "mov_text", "text"}
STREAM = re.compile(
    r"^  Stream #0:(\d+)(?:\[0x[\da-f]+\])?(?:\(([^)]*)\))?: (\w+): (\w+)(.*)$"
)
TITLE = re.compile(r"^      (?:title|name)\s*: (.+)$", re.IGNORECASE)


def local_input(path):
    if not isinstance(path, Path) or path.suffix.lower() not in FORMATS:
        raise Problem("Open a local MKV or MP4 by its full path to use embedded subtitles.")
    try:
        path = path.resolve(strict=True)
        if not path.is_file():
            raise FileNotFoundError
    except (OSError, RuntimeError):
        raise Problem("The local video could not be read. Reopen it and try again.", 404) from None
    if str(path).startswith(("\\\\", "//")) or path.suffix.lower() not in FORMATS:
        raise Problem("Choose an MKV or MP4 on your local drive.")

    container = FORMATS[path.suffix.lower()]
    args = [
        "-nostdin", "-hide_banner", "-nostats",
        "-max_alloc", str(64 * 1024 * 1024), "-max_streams", "128",
        "-protocol_whitelist", "file", "-f", container, "-nofind_stream_info",
    ]
    if container == "mov":
        args.extend(["-enable_drefs", "0", "-use_absolute_path", "0"])
    return [*args, "-i", "file:" + str(path)]


def run_ffmpeg(command, *, timeout, limit, capture_log=False):
    expired = Event()
    env = {**os.environ, "AV_LOG_FORCE_NOCOLOR": "1"}
    env.pop("FFREPORT", None)
    try:
        with subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if capture_log else subprocess.DEVNULL,
            env=env,
        ) as process:
            def expire():
                expired.set()
                if process.poll() is None:
                    process.kill()

            timer = Timer(timeout, expire)
            timer.daemon = True
            timer.start()
            try:
                output = process.stdout.read(limit + 1)
                if len(output) > limit:
                    message = (
                        "This video's track information is too large."
                        if capture_log else "This subtitle track exceeds 4 MiB."
                    )
                    raise Problem(message, 413)
                result = process.wait()
                if expired.is_set():
                    raise Problem("FFmpeg took too long to read the embedded subtitles.", 504)
                return result, output
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()
    except OSError:
        raise Problem("Could not start FFmpeg for embedded subtitles.", 503) from None


def list_tracks(executable, source):
    # Without an output, FFmpeg prints the input streams without decoding frames.
    _, output = run_ffmpeg(
        [executable, "-loglevel", "info", *source],
        timeout=8, limit=256 * 1024, capture_log=True,
    )
    report = output.decode("utf-8", "replace")
    if "Input #0," not in report or "At least one output file must be specified" not in report:
        raise Problem("FFmpeg could not read the tracks in this video.")

    tracks = []
    track = None
    for line in report.partition("\n  Duration: ")[2].split("\n"):
        stream = STREAM.match(line.rstrip("\r"))
        if stream:
            index, language, kind, codec, detail = stream.groups()
            track = None
            if kind == "Subtitle":
                track = {
                    "index": int(index),
                    "language": language if language and re.fullmatch(r"[a-zA-Z]{2,3}", language) else "",
                    "codec": codec,
                    "supported": codec in TEXT_CODECS,
                    "default": "(default)" in detail,
                    "forced": "(forced)" in detail,
                    "title": "",
                }
                tracks.append(track)
        elif line.startswith("  Stream #"):
            track = None
        elif track is not None and (title := TITLE.match(line.rstrip("\r"))):
            track["title"] = title[1].strip()[:120]
    return tracks


def extract_track(executable, source, index):
    track = next((item for item in list_tracks(executable, source) if item["index"] == index), None)
    if track is None:
        raise Problem("This subtitle track is unavailable. Reopen the video and try again.", 404)
    if not track["supported"]:
        raise Problem("Choose a text subtitle track. This embedded format is unsupported.", 422)
    result, output = run_ffmpeg(
        [
            executable, "-loglevel", "error", *source, "-map", f"0:{index}",
            "-vn", "-an", "-dn", "-c:s", "srt", "-f", "srt", "pipe:1",
        ],
        timeout=40, limit=MAX_SUBTITLE,
    )
    if result:
        raise Problem("FFmpeg could not read this subtitle track. Try another track or a subtitle file.")
    if not output:
        raise Problem("No timed captions found in this track.")
    return parse_subtitle(output)
