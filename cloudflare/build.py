# /// script
# requires-python = ">=3.10"
# dependencies = ["Jinja2==3.1.6"]
# ///
"""Render the shared player templates and version its offline assets."""

import hashlib
import json
import shutil
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist"
OUT.mkdir(exist_ok=True)
templates = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=True)
languages = json.loads((ROOT / "languages.json").read_text())

for page in ("home", "player"):
    html = templates.get_template("index.html").render(
        hosted=True, request={"path": "/" + page}, languages=languages, default="vi", chat_url=""
    )
    (OUT / f"{page}.html").write_text(html, encoding="utf-8")
intro = templates.get_template("how-it-works.html").render(hosted=True)
(OUT / "index.html").write_text(intro, encoding="utf-8")
shutil.copytree(ROOT / "static", OUT / "static", dirs_exist_ok=True)
shutil.copyfile(ROOT / "cloudflare/_headers", OUT / "_headers")
(OUT / "_redirects").write_text("/how-it-works / 301\n/how-it-works.html / 301\n")
paths = ["/", "/home", "/player"]
sample_videos = []
digest = hashlib.sha256()
for filename in ("index.html", "home.html", "player.html"):
    digest.update((OUT / filename).read_bytes())
for asset in sorted((ROOT / "static").rglob("*")):
    if asset.is_file():
        path = "/" + asset.relative_to(ROOT).as_posix()
        if path.startswith("/static/samples/") and asset.suffix == ".mp4":
            sample_videos.append(path)
        else:
            paths.append(path)
        digest.update(path.encode())
        digest.update(asset.read_bytes())
worker = (ROOT / "cloudflare/offline.js").read_text()
digest.update(worker.encode())
(OUT / "sw.js").write_text(
    worker.replace("__VERSION__", digest.hexdigest()[:16])
    .replace("__ASSETS__", json.dumps(paths))
    .replace("__SAMPLE_VIDEOS__", json.dumps(sample_videos))
)
