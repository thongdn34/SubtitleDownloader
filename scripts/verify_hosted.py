"""Run the built Pages smoke checks on Linux, macOS or Windows."""

import os
import signal
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryFile
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://127.0.0.1:8788"


def wait_for_preview(process):
    deadline = time.monotonic() + 90
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with urlopen(ORIGIN + "/", timeout=1) as response:
                if response.status == 200:
                    return
        except (URLError, OSError):
            time.sleep(0.5)
    raise RuntimeError("The local Pages preview did not start.")


def stop_preview(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        os.killpg(process.pid, signal.SIGTERM)
    process.wait(timeout=15)


def main():
    version = os.environ.get("WRANGLER_VERSION", "4.177.0")
    prefix = ["cmd.exe", "/d", "/c", "npx.cmd"] if os.name == "nt" else ["npx"]
    command = [*prefix, "--yes", f"wrangler@{version}", "pages", "dev",
               "--config", "wrangler.jsonc", "--config", "cloudflare/rate-limiter.jsonc",
               "--ip", "127.0.0.1", "--port", "8788"]
    env = {**os.environ, "SUBFRAME_HOSTED_TEST_URL": ORIGIN}
    with TemporaryFile() as log:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=os.name != "nt")
        try:
            wait_for_preview(process)
            subprocess.run([
                "uv", "run", "--no-project", "--with", "pytest", "--with", "playwright",
                "python", "-m", "pytest", "-q", "tests/hosted_smoke.py",
            ], cwd=ROOT, env=env, check=True)
            subprocess.run([
                "uv", "run", "--no-project", "--with-requirements", "requirements.txt",
                "--with", "playwright", "python", "scripts/hosted_baseline.py",
                "--origin", ORIGIN, "--runs", "1",
            ], cwd=ROOT, env=env, check=True)
        except (RuntimeError, subprocess.CalledProcessError):
            log.seek(0)
            print(log.read().decode("utf-8", errors="replace")[-16000:], flush=True)
            raise
        finally:
            stop_preview(process)


if __name__ == "__main__":
    main()
