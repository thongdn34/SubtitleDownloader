import base64
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import requests


# ============================================================
# Configuration
# ============================================================

SCRIPT_DIR = Path(__file__).resolve().parent
CONFIG_FILE = SCRIPT_DIR / "config.json"

VIDEO_EXTENSIONS = {
    ".mkv",
    ".mp4",
    ".avi",
    ".mov",
    ".wmv",
    ".webm",
    ".m4v",
}

API_BASE = "https://api.opensubtitles.com/api/v1"
USER_AGENT = "WindowsSubtitleDownloader v1.0"

session = requests.Session()


# ============================================================
# Config
# ============================================================

def load_config():
    if not CONFIG_FILE.exists():
        print(f"ERROR: Missing {CONFIG_FILE}")
        sys.exit(1)

    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config = json.load(f)

    required = [
        "api_key",
        "username",
        "password",
        "movie_folder",
    ]

    for key in required:
        if not config.get(key):
            print(f"ERROR: Missing config value: {key}")
            sys.exit(1)

    return config


# ============================================================
# OpenSubtitles authentication
# ============================================================

def login(config):
    print("Logging in to OpenSubtitles...")

    headers = {
        "Api-Key": config["api_key"],
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
    }

    payload = {
        "username": config["username"],
        "password": config["password"],
    }

    response = session.post(
        f"{API_BASE}/login",
        headers=headers,
        json=payload,
        timeout=30,
    )

    if response.status_code != 200:
        print("ERROR: OpenSubtitles login failed")
        print(response.text)
        sys.exit(1)

    data = response.json()

    token = data.get("token")

    if not token:
        print("ERROR: No authentication token returned")
        sys.exit(1)

    print("Login successful")

    return token


def get_headers(config, token):
    return {
        "Api-Key": config["api_key"],
        "Authorization": f"Bearer {token}",
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
    }


# ============================================================
# OpenSubtitles movie hash
# ============================================================

def calculate_hash(file_path):
    """
    OpenSubtitles hash algorithm.

    Reads:
      - file size
      - first 64 KiB
      - last 64 KiB

    This avoids reading the entire movie file.
    """

    file_size = os.path.getsize(file_path)

    if file_size < 65536:
        return None

    hash_value = file_size

    with open(file_path, "rb") as f:
        first_chunk = f.read(65536)

        hash_value += sum(
            int.from_bytes(
                first_chunk[i:i + 8],
                byteorder="little",
                signed=False,
            )
            for i in range(0, len(first_chunk), 8)
            if len(first_chunk[i:i + 8]) == 8
        )

        f.seek(max(file_size - 65536, 0))

        last_chunk = f.read(65536)

        hash_value += sum(
            int.from_bytes(
                last_chunk[i:i + 8],
                byteorder="little",
                signed=False,
            )
            for i in range(0, len(last_chunk), 8)
            if len(last_chunk[i:i + 8]) == 8
        )

    return format(hash_value & 0xFFFFFFFFFFFFFFFF, "016x")


# ============================================================
# Subtitle search
# ============================================================

def search_by_hash(config, token, file_path):
    movie_hash = calculate_hash(file_path)

    if not movie_hash:
        return []

    headers = get_headers(config, token)

    params = {
        "moviehash": movie_hash,
        "languages": config.get("language", "vi"),
        "moviebytesize": os.path.getsize(file_path),
    }

    response = session.get(
        f"{API_BASE}/subtitles",
        headers=headers,
        params=params,
        timeout=30,
    )

    if response.status_code != 200:
        print(
            f"Hash search failed: "
            f"{response.status_code}"
        )
        return []

    return response.json().get("data", [])


# ============================================================
# Extract title from filename
# ============================================================

def clean_filename(filename):
    name = Path(filename).stem

    # Remove common release information
    patterns = [
        r"\b\d{4}\b",
        r"\b2160p\b",
        r"\b1080p\b",
        r"\b720p\b",
        r"\b480p\b",
        r"\b4K\b",
        r"\bWEB[-_. ]?DL\b",
        r"\bWEB[-_. ]?Rip\b",
        r"\bBluRay\b",
        r"\bBRRip\b",
        r"\bHDRip\b",
        r"\bHDTV\b",
        r"\bDVDRip\b",
        r"\bREMUX\b",
        r"\bHEVC\b",
        r"\bx264\b",
        r"\bx265\b",
        r"\bH264\b",
        r"\bH265\b",
        r"\bAAC\b",
        r"\bDDP\d*\.?\d*\b",
        r"\bDTS\b",
    ]

    for pattern in patterns:
        name = re.sub(pattern, " ", name, flags=re.IGNORECASE)

    # TV episode
    name = re.sub(
        r"\bS\d{1,2}E\d{1,3}\b.*",
        "",
        name,
        flags=re.IGNORECASE,
    )

    name = name.replace(".", " ")
    name = name.replace("_", " ")

    name = re.sub(r"\s+", " ", name)

    return name.strip()


def search_by_title(config, token, file_path):
    title = clean_filename(file_path.name)

    if not title:
        return []

    print(f"Title search: {title}")

    headers = get_headers(config, token)

    params = {
        "query": title,
        "languages": config.get("language", "vi"),
    }

    response = session.get(
        f"{API_BASE}/subtitles",
        headers=headers,
        params=params,
        timeout=30,
    )

    if response.status_code != 200:
        print(
            f"Title search failed: "
            f"{response.status_code}"
        )
        return []

    return response.json().get("data", [])


# ============================================================
# Subtitle selection
# ============================================================

def subtitle_score(item):
    attributes = item.get("attributes", {})

    score = 0

    # Hash match gets the highest priority.
    if attributes.get("moviehash_match"):
        score += 1000

    # Trusted subtitle
    if attributes.get("trusted"):
        score += 100

    # Download count
    score += min(
        int(attributes.get("download_count", 0)) // 100,
        50,
    )

    # Ratings
    try:
        score += int(
            float(attributes.get("ratings", 0))
        )
    except Exception:
        pass

    # Prefer non-HI subtitles
    if attributes.get("hearing_impaired") is False:
        score += 10

    return score


def choose_subtitle(results):
    if not results:
        return None

    results = sorted(
        results,
        key=subtitle_score,
        reverse=True,
    )

    for item in results:
        attributes = item.get("attributes", {})

        files = attributes.get("files", [])

        if not files:
            continue

        return item

    return None


# ============================================================
# Download subtitle
# ============================================================

def download_subtitle(config, token, subtitle, video_path):
    attributes = subtitle.get("attributes", {})
    files = attributes.get("files", [])

    if not files:
        print("No subtitle file available")
        return False

    file_id = files[0].get("file_id")

    if not file_id:
        print("No subtitle file_id")
        return False

    headers = get_headers(config, token)

    payload = {
        "file_id": file_id,
    }

    response = session.post(
        f"{API_BASE}/download",
        headers=headers,
        json=payload,
        timeout=30,
    )

    if response.status_code != 200:
        print(
            "Subtitle download failed:",
            response.status_code,
            response.text,
        )
        return False

    data = response.json()

    download_link = data.get("link")

    if not download_link:
        print("No download link returned")
        return False

    subtitle_response = session.get(
        download_link,
        timeout=30,
    )

    if subtitle_response.status_code != 200:
        print("Could not download subtitle file")
        return False

    file_name = video_path.stem + ".vi.srt"
    output_path = video_path.parent / file_name

    # Avoid overwriting an existing subtitle
    if output_path.exists():
        print(f"Subtitle already exists: {output_path.name}")
        return True

    with open(output_path, "wb") as f:
        f.write(subtitle_response.content)

    print(f"Downloaded: {output_path.name}")

    return True


# ============================================================
# Process video
# ============================================================

def process_video(config, token, video_path):
    print()
    print("=" * 70)
    print(f"Video: {video_path.name}")

    subtitle_path = video_path.with_name(
        video_path.stem + ".vi.srt"
    )

    if subtitle_path.exists():
        print("Subtitle already exists. Skipping.")
        return

    print("Searching by movie hash...")

    results = search_by_hash(
        config,
        token,
        video_path,
    )

    if results:
        print(
            f"Found {len(results)} subtitle(s) "
            "using hash."
        )
    else:
        print(
            "No hash match. "
            "Falling back to title search..."
        )

        results = search_by_title(
            config,
            token,
            video_path,
        )

    if not results:
        print("No Vietnamese subtitle found.")
        return

    subtitle = choose_subtitle(results)

    if not subtitle:
        print("No usable subtitle found.")
        return

    attributes = subtitle.get("attributes", {})

    print(
        "Selected:",
        attributes.get("feature_details", {}).get(
            "title",
            "Unknown",
        ),
    )

    print(
        "Language:",
        attributes.get("language"),
    )

    print(
        "Uploader:",
        attributes.get("uploader", {}).get(
            "name",
            "Unknown",
        ),
    )

    download_subtitle(
        config,
        token,
        subtitle,
        video_path,
    )


# ============================================================
# Find videos
# ============================================================

def find_videos(folder, recursive=True):
    if recursive:
        files = folder.rglob("*")
    else:
        files = folder.glob("*")

    return [
        path
        for path in files
        if path.is_file()
        and path.suffix.lower() in VIDEO_EXTENSIONS
    ]


# ============================================================
# Main
# ============================================================

def main():
    config = load_config()

    movie_folder = Path(
        config["movie_folder"]
    ).expanduser()

    if not movie_folder.exists():
        print(
            f"ERROR: Movie folder does not exist:"
            f" {movie_folder}"
        )
        sys.exit(1)

    token = login(config)

    recursive = config.get(
        "recursive",
        True,
    )

    videos = find_videos(
        movie_folder,
        recursive,
    )

    print()
    print(
        f"Found {len(videos)} video file(s)."
    )

    for video in videos:
        try:
            process_video(
                config,
                token,
                video,
            )

        except Exception as e:
            print(
                f"ERROR processing {video.name}: {e}"
            )

    print()
    print("Finished.")


if __name__ == "__main__":
    main()
