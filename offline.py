"""Bounded background saves for the desktop Stremio player."""

import re
import secrets
import shutil
from logging import getLogger
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from threading import Event, Lock, Thread

import requests

from opensubtitles import Problem
from stremio import local_request, video_type
from subtitle_downloader import VIDEO_EXTENSIONS

GIB = 1024**3
DEFAULT_QUOTA = 40 * GIB
FREE_RESERVE = GIB // 2
MAX_PENDING = 4
ACTIVE = {"queued", "saving", "cancelling"}
logger = getLogger(__name__)


def valid_key(key):
    return bool(
        re.fullmatch(r"[a-f0-9]{48}\.[a-z0-9]+", key)
        and Path(key).suffix in VIDEO_EXTENSIONS
    )


class Cancelled(Exception):
    pass


@dataclass
class Save:
    path: Path
    url: str
    total: int
    cancel: Event
    state: str = "queued"
    received: int = 0
    error: str = ""

    def snapshot(self):
        result = {
            "job": self.path.name, "state": self.state,
            "received": self.received, "total": self.total,
        }
        if self.state == "saved":
            result["key"] = self.path.name
        if self.error:
            result["error"] = self.error
        return result


class OfflineSaves:
    def __init__(self):
        self.lock = Lock()
        self.jobs = OrderedDict()
        self.worker = None

    def usage(self, folder, excluding=()):
        saved = partial = 0
        if folder.is_dir():
            for file in folder.iterdir():
                if file.name in excluding:
                    continue
                key = file.name.removesuffix(".part")
                if not valid_key(key):
                    continue
                try:
                    details = file.stat()
                except FileNotFoundError:
                    continue
                if not S_ISREG(details.st_mode):
                    continue
                if key == file.name:
                    saved += details.st_size
                else:
                    partial += details.st_size
        return saved, partial

    def start(self, source, folder, quota):
        with self.lock:
            active = [job for job in self.jobs.values() if job.state in ACTIVE]
            for job in self.jobs.values():
                if job.path.parent == folder and job.url == source.url and (
                    job.state in {"queued", "saving"}
                    or (job.state == "saved" and job.path.is_file())
                ):
                    return job.snapshot()
            if len(active) >= MAX_PENDING:
                raise Problem("The offline queue is full. Try again when a save finishes.", 429, code="offline_queue_full")
            pending = [job for job in active if job.path.parent == folder]
            try:
                folder.mkdir(parents=True, exist_ok=True)
                saved, partial = self.usage(
                    folder, {job.path.name + ".part" for job in pending}
                )
                reserved = source.size + sum(job.total for job in pending)
                remaining = reserved - sum(job.received for job in pending)
                free = shutil.disk_usage(folder).free
            except OSError:
                raise Problem("Could not check offline storage. Check the folder and its permissions.") from None
            if saved + partial + reserved > quota:
                raise Problem("Offline storage limit reached. Remove a saved copy or free space used by unfinished saves.", 409, code="offline_quota")
            if remaining + FREE_RESERVE > free:
                raise Problem("Not enough free disk space to save this stream.", 409, code="offline_disk_space")

            suffix = Path(source.name).suffix.lower()
            key = secrets.token_hex(24) + (suffix if suffix in VIDEO_EXTENSIONS else ".mkv")
            job = Save(folder / key, source.url, source.size, Event())
            self.jobs[job.path] = job
            if len(self.jobs) > 64:
                for path, finished in self.jobs.items():
                    if finished.state not in ACTIVE:
                        del self.jobs[path]
                        break
            if self.worker is None:
                self.worker = Thread(target=self._drain, name="Subframe offline saves", daemon=True)
                self.worker.start()
            return job.snapshot()

    def status(self, path, cancel=False):
        with self.lock:
            job = self.jobs.get(path)
            try:
                details = path.stat()
                if S_ISREG(details.st_mode):
                    size = details.st_size
                    return {"job": path.name, "state": "saved", "received": size, "total": size, "key": path.name}
            except FileNotFoundError:
                pass
            except OSError:
                raise Problem("Could not access desktop offline storage. Check its permissions.", 503, code="offline_unavailable") from None
            if not job or job.state == "saved":
                if not job and path.with_name(path.name + ".part").is_file():
                    raise Problem(
                        "This save was interrupted. Reopen the stream and choose Save offline to start again.",
                        404, code="offline_interrupted",
                    )
                raise Problem("The offline save is gone. Start a new save to retry.", 404, code="offline_save_missing")
            if cancel and job.state in {"queued", "saving"}:
                job.cancel.set()
                job.state = "cancelled" if job.state == "queued" else "cancelling"
            return job.snapshot()

    def _drain(self):
        while True:
            with self.lock:
                job = next((job for job in self.jobs.values() if job.state == "queued"), None)
                if job is None:
                    self.worker = None
                    return
                job.state = "saving"
            try:
                self._save(job)
            except Exception:
                logger.error("Unexpected failure saving an offline movie.")

    def _save(self, job):
        part = job.path.with_name(job.path.name + ".part")
        state, error = "failed", "Could not save the stream. Try again."
        part_created = False
        try:
            if job.cancel.is_set():
                raise Cancelled
            if job.total + FREE_RESERVE > shutil.disk_usage(job.path.parent).free:
                raise Problem("Not enough free disk space to save this stream.")
            # Bound idle reads so cancelling a stalled stream releases the worker.
            with local_request("GET", job.url, timeout=12) as upstream:
                if upstream.status_code != 200:
                    raise Problem("Stremio could not provide the complete video.")
                video_type(upstream)
                with part.open("xb", buffering=0) as target:
                    part_created = True
                    for block in upstream.iter_content(256 * 1024):
                        if job.cancel.is_set():
                            raise Cancelled
                        if job.received + len(block) > job.total:
                            raise Problem("The stream size changed. Reopen the movie.")
                        if target.write(block) != len(block):
                            raise OSError("Incomplete disk write")
                        with self.lock:
                            job.received += len(block)
            with self.lock:
                if job.cancel.is_set():
                    raise Cancelled
                if job.received != job.total:
                    raise Problem("Incomplete stream. Try saving again.")
                part.rename(job.path)
                job.state = "saved"
            return
        except Cancelled:
            state, error = "cancelled", ""
        except Problem as exc:
            error = str(exc)
        except requests.RequestException:
            error = "Stream interrupted. Check Stremio and try again."
        except OSError:
            error = "Could not save the movie. Check free disk space."
        finally:
            if part_created and job.state != "saved":
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove an unfinished offline copy.")
            with self.lock:
                if job.state != "saved":
                    job.state = "cancelled" if job.cancel.is_set() else state
                    job.error = "" if job.state == "cancelled" else error
