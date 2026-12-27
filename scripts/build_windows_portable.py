"""Assemble the Windows x64 portable ZIP using the embeddable CPython runtime."""

import argparse
import hashlib
import re
import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSION = "3.14.11"
PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
PYTHON_PLATFORM = "x86_64-pc-windows-msvc"
APP_FILES = (
    "app.py", "embedded_subtitles.py", "offline.py", "opensubtitles.py", "provider.py", "stremio.py",
    "subtitle_downloader.py", "subtitle_matching.py", "languages.json",
)
VERSION_NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION_PATTERN = rf"{VERSION_NUMBER}\.{VERSION_NUMBER}\.{VERSION_NUMBER}(?:-beta\.{VERSION_NUMBER})?"


def install_python(runtime):
    url = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
    with urlopen(url, timeout=60) as response:
        archive = response.read()
    if hashlib.sha256(archive).hexdigest() != PYTHON_SHA256:
        raise SystemExit("The Windows Python archive does not match its expected SHA-256.")
    with ZipFile(BytesIO(archive)) as bundle:
        bundle.extractall(runtime)
    search_path, = runtime.glob("python*._pth")
    search_path.write_text(
        f"{search_path.stem}.zip\n.\n../app\n../app/packages\n", encoding="ascii"
    )


def install_dependencies(app):
    target = ["--python-version", PYTHON_VERSION, "--python-platform", PYTHON_PLATFORM]
    lock = app / "requirements.lock"
    subprocess.run([
        "uv", "pip", "compile", "--quiet", "requirements.txt", *target, "--only-binary", ":all:",
        "--no-emit-package", "imageio-ffmpeg", "--generate-hashes", "--no-header",
        "--output-file", str(lock),
    ], cwd=ROOT, check=True)
    subprocess.run([
        "uv", "pip", "install", *target, "--only-binary", ":all:",
        "--require-hashes", "--no-deps", "--target", str(app / "packages"), "-r", str(lock),
    ], cwd=ROOT, check=True)


def copy_app(app):
    assets = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "static", "templates"], cwd=ROOT,
    ).decode("utf-8").split("\0")
    for name in (*APP_FILES, *filter(None, assets)):
        source = ROOT / name
        if not source.is_file() or source.is_symlink():
            raise SystemExit(f"Expected a regular app file at {name}.")
        target = app / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="stable or beta version, for example 0.1.0 or 0.1.0-beta.1")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "windows")
    args = parser.parse_args()
    if not re.fullmatch(VERSION_PATTERN, args.version, re.ASCII):
        parser.error("use a version such as 0.1.0 or 0.1.0-beta.1")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    name = f"Subframe-{args.version}-windows-x64"
    with TemporaryDirectory(dir=output) as staging:
        package = Path(staging) / name
        app = package / "app"
        install_python(package / "runtime")
        copy_app(app)
        install_dependencies(app)
        (app / "VERSION").write_text(args.version + "\n", encoding="ascii")
        shutil.copyfile(ROOT / "scripts" / "windows" / "Start Subframe.bat", package / "Start Subframe.bat")
        shutil.copyfile(ROOT / "docs" / "windows-beta.md", package / "Windows guide.md")
        archive = Path(shutil.make_archive(str(Path(staging) / name), "zip", staging, name))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        checksum = archive.with_suffix(".zip.sha256")
        checksum.write_text(f"{digest}  {archive.name}\n", encoding="ascii")
        archive.replace(output / archive.name)
        checksum.replace(output / checksum.name)
    print(f"Built {output / archive.name}")


if __name__ == "__main__":
    main()
