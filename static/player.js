import { toSrt } from "./subtitles.js";

export const hosted = document.documentElement.hasAttribute("data-hosted");
export const $ = (id) => document.getElementById(id);

export function setIcon(id, icon, label) {
  $(id)
    .querySelector("use")
    .setAttribute("href", "/static/icons.svg#" + icon);
  $(id).setAttribute("aria-label", label);
}

const video = $("video");
const screen = $("screen");
const seek = $("seek");
const backTen = $("backTen");
const forwardTen = $("forwardTen");
const track = video.addTextTrack("subtitles", "Subframe");
let movie, caption, duration, idleTimer;
let offset = 0;
let delay = 0;
let compatible = false;
let scrubbing = false;
let revision = 0, retryTimer, retryCount = 0, resumeOnRetry = false;

export function clock(value) {
  const n = Math.floor(value || 0);
  const pair = (v) => String(v).padStart(2, "0");
  return (
    (n >= 3600
      ? Math.floor(n / 3600) + ":" + pair(Math.floor(n / 60) % 60)
      : Math.floor(n / 60)) +
    ":" +
    pair(n % 60)
  );
}

function mediaDuration() {
  return compatible ? duration : video.duration;
}

function drawTime(position = offset + video.currentTime) {
  const total = mediaDuration();
  const valid = Number.isFinite(total) && total > 0;
  seek.disabled = backTen.disabled = forwardTen.disabled = !valid;
  seek.max = valid ? total : 1;
  seek.value = position;
  seek.style.setProperty("--position", (100 * position) / seek.max + "%");
  $("time").textContent = clock(position) + " / " + clock(valid ? total : 0);
}

function showCaptions(enabled) {
  track.mode = enabled ? "showing" : "hidden";
  $("captions").setAttribute("aria-pressed", String(enabled));
}

function rebuild() {
  const visible = track.mode === "showing";
  track.mode = "hidden";
  for (const cue of Array.from(track.cues)) track.removeCue(cue);
  for (const [start, end, text] of caption?.data.cues || []) {
    const shift = delay / 10 - offset;
    if (end + shift <= 0) continue;
    const plain = text
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
    const cue = new VTTCue(Math.max(0, start + shift), end + shift, plain);
    // Keep the last line above the custom seek bar, including on small screens.
    cue.snapToLines = false;
    cue.line = 78;
    cue.lineAlign = "end";
    track.addCue(cue);
  }
  showCaptions(visible);
  $("delay").value = (delay / 10).toFixed(1) + "s";
  $("exportStatus").hidden = true;
}

const trackSource = document.createElement("span");
trackSource.id = "trackSource";
trackSource.hidden = true;
trackSource.setAttribute("role", "status");
$("trackName").before(trackSource);

export function setSubtitle(next, saved) {
  caption = next;
  const { data, name, filename, source } = caption || {};
  delay = saved?.delay ?? 0;
  trackSource.hidden = !caption;
  trackSource.textContent = source || "";
  trackSource.dataset.source = source || "";
  $("trackName").textContent = name || "No subtitle selected";
  $("trackName").title = name || "";
  $("sync").hidden = !data;
  if ($("save").href) URL.revokeObjectURL($("save").href);
  $("save").removeAttribute("href");
  $("save").hidden = !filename;
  if (filename) {
    $("save").download = filename;
    $("save").href = URL.createObjectURL(
      new Blob([data.srt], { type: "application/x-subrip;charset=utf-8" }),
    );
  }
  rebuild();
  showCaptions(saved?.visible ?? Boolean(data));
  if (!saved && filename && movie && video.paused && !video.error) playVideo();
}

export function playbackInfo() {
  const length = mediaDuration();
  return {
    position: video.ended ? 0 : offset + video.currentTime,
    duration: Number.isFinite(length) ? length : 0,
    caption,
    delay,
    visible: track.mode === "showing",
    compatible,
  };
}

function videoError(message = "") {
  screen.classList.remove("buffering");
  $("videoError").textContent = message;
  $("videoError").hidden = !message;
}

function loadSource(start = 0, play = false, attempt = 0) {
  clearTimeout(retryTimer);
  retryCount = attempt;
  resumeOnRetry = play;
  videoError();
  offset = compatible ? start : 0;
  $("mode").querySelector("span").textContent = compatible
    ? "Compatibility"
    : movie.stream
      ? "Stremio"
      : "Local playback";
  $("switchMode").textContent = compatible
    ? "Use direct playback"
    : "Use compatibility mode";
  if (movie.stream) screen.classList.add("buffering");
  video.preload = compatible && !movie.stream ? "auto" : "metadata";
  video.src = compatible
    ? "/compatible/" + movie.movie + "?start=" + offset + "&revision=" + ++revision
    : movie.url;
  if (!compatible && start) video.currentTime = start;
  rebuild();
  drawTime(start);
  if (play) playVideo();
}

function seekTo(position) {
  scrubbing = false;
  if (seek.disabled) return;
  // FFmpeg needs to start before the end to return playable frames.
  const end = mediaDuration() - (compatible ? 0.25 : 0);
  const start = Math.max(0, Math.min(position, end));
  if (compatible) loadSource(start, !video.paused);
  else {
    video.currentTime = start;
    drawTime(start);
  }
  wake();
}

export function setMovie(next) {
  clearTimeout(retryTimer);
  video.pause();
  playbackState();
  if (movie?.url.startsWith("blob:")) URL.revokeObjectURL(movie.url);
  movie = next;
  compatible = false;
  scrubbing = false;
  duration = 0;
  screen.classList.toggle("loaded", Boolean(movie));
  $("bigplay").setAttribute(
    "aria-label",
    movie
      ? "Play movie"
      : $("streamForm").hidden
        ? "Choose movie to play"
        : "Load Stremio stream",
  );
  if (movie) {
    compatible = Boolean(movie.movie && movie.compatible && movie.duration);
    duration = movie.duration || 0;
    loadSource(movie.position || 0);
  } else {
    video.removeAttribute("src");
    video.load();
    videoError();
    offset = 0;
    drawTime();
    $("mode").querySelector("span").textContent = $("streamForm").hidden
      ? "Local playback"
      : "Stremio";
    $("switchMode").textContent = "Use compatibility mode";
  }
}

async function switchMode() {
  const current = movie;
  if (!current?.movie) {
    videoError(
      "For compatibility mode, load a Stremio stream or paste the movie’s full path.",
    );
    return;
  }
  if (!compatible) {
    try {
      screen.classList.add("buffering");
      const res = await fetch("/duration/" + current.movie);
      const data = await res.json();
      if (current !== movie || compatible) return;
      if (!res.ok) return videoError(data.error);
      duration = data.duration;
    } catch {
      if (current === movie)
        videoError("Unable to read this movie with FFmpeg.");
      return;
    }
  }
  compatible = !compatible;
  loadSource(offset + video.currentTime, !video.paused);
}

async function playVideo() {
  if (compatible) resumeOnRetry = true;
  try {
    await video.play();
  } catch (error) {
    if (error.name === "NotAllowedError")
      videoError("Press play to start the movie.");
  }
}

function toggle() {
  if (!movie) {
    if (!$("streamForm").hidden) return $("streamForm").requestSubmit();
    return $("movies").click();
  }
  if (video.paused) {
    if (compatible && (video.ended || video.error)) return loadSource(video.ended ? 0 : offset, true);
    playVideo();
  } else {
    resumeOnRetry = false;
    video.pause();
  }
}

function wake() {
  screen.classList.remove("idle");
  clearTimeout(idleTimer);
  if (!video.paused)
    idleTimer = setTimeout(() => {
      if (!scrubbing && !video.paused) screen.classList.add("idle");
    }, 2200);
}

function playbackState() {
  const paused = video.paused;
  $("bigplay").hidden = !paused;
  setIcon("play", paused ? "play" : "pause", paused ? "Play" : "Pause");
  wake();
}

video.onerror = () => {
  if (!movie || !video.error) return;
  if (compatible && retryCount < 2) {
    const start = offset;
    clearTimeout(retryTimer);
    retryTimer = setTimeout(() => loadSource(start, resumeOnRetry, retryCount + 1), 250);
    return;
  }
  if (!compatible && movie.movie) switchMode();
  else
    videoError(
      hosted
        ? "This browser cannot play this file. Try an MP4 with H.264 video and AAC audio."
        : compatible
        ? "FFmpeg could not play this movie. Close other compatibility players and press Play to retry."
        : "Unsupported format. Paste the full movie path to try local FFmpeg playback.",
    );
};
video.onloadedmetadata = () => {
  screen.classList.remove("buffering");
  drawTime();
};
video.onwaiting = () => {
  if (movie?.stream) screen.classList.add("buffering");
};
video.oncanplay = video.onplaying = () => screen.classList.remove("buffering");
video.ontimeupdate = () => {
  if (!scrubbing) drawTime();
};
video.onplay = video.onpause = video.onended = playbackState;
video.onclick = $("play").onclick = $("bigplay").onclick = toggle;
screen.onpointermove = screen.onfocusin = wake;
seek.oninput = () => {
  scrubbing = true;
  drawTime(Number(seek.value));
};
seek.onchange = () => seekTo(Number(seek.value));
backTen.onclick = () => seekTo(offset + video.currentTime - 10);
forwardTen.onclick = () => seekTo(offset + video.currentTime + 10);
$("mute").onclick = () => {
  video.muted = !video.muted;
  setIcon(
    "mute",
    video.muted ? "volume-x" : "volume-2",
    video.muted ? "Unmute" : "Mute",
  );
};
$("full").onclick = async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else if (screen.requestFullscreen) await screen.requestFullscreen();
  else video.webkitEnterFullscreen?.();
};
document.onfullscreenchange = () => {
  const full = document.fullscreenElement;
  setIcon(
    "full",
    full ? "minimize" : "maximize",
    full ? "Exit fullscreen" : "Fullscreen",
  );
};
$("mode").onclick = () => $("playback").showModal();
$("switchMode").onclick = () => {
  $("playback").close();
  switchMode();
};
$("captions").onclick = () => {
  if (caption) showCaptions(track.mode !== "showing");
  else $("subtitle").click();
};
$("earlier").onclick = () => {
  delay--;
  rebuild();
};
$("later").onclick = () => {
  delay++;
  rebuild();
};
$("reset").onclick = () => {
  delay = 0;
  rebuild();
};
$("exportSrt").onclick = () => {
  if (!caption) return;
  const srt = toSrt(caption.data.cues, delay * 100);
  if (!srt) {
    $("exportStatus").textContent = "The current delay places every subtitle before the start of the video.";
    $("exportStatus").hidden = false;
    return;
  }
  const name = (caption.filename || caption.name || "subtitles")
    .replace(/\.(srt|vtt|ass|ssa)$/i, "").replace(/[<>:"/\\|?*\x00-\x1f]/g, "_")
    .slice(0, 180).replace(/[. ]+$/, "");
  const link = document.createElement("a");
  link.download = (name || "subtitles") + ".adjusted.srt";
  const url = URL.createObjectURL(new Blob([srt], { type: "application/x-subrip;charset=utf-8" }));
  link.href = url;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
