import { adjustedCues, formatTimecode, parseTimecode, toSrt, validSyncPoints } from "./subtitles.js";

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
const syncFields = [1, 2].map(number => ({
  subtitle: $("subtitleTime" + number),
  video: $("videoTime" + number),
  playhead: $("usePlayhead" + number),
}));
let movie, caption, duration, idleTimer;
let offset = 0;
let delay = 0;
let captionLine = 78;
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
  for (const { playhead } of syncFields) playhead.disabled = !valid;
  seek.max = valid ? total : 1;
  seek.value = position;
  seek.style.setProperty("--position", (100 * position) / seek.max + "%");
  $("time").textContent = clock(position) + " / " + clock(valid ? total : 0);
}

function showCaptions(enabled) {
  track.mode = enabled ? "showing" : "hidden";
  $("captions").setAttribute("aria-pressed", String(enabled));
}

function positionCaptions() {
  const { top, height } = screen.getBoundingClientRect();
  if (!height) return;
  // Keep the last line above the seek control on narrow and fullscreen layouts.
  const line = Math.max(48, Math.min(86, (seek.getBoundingClientRect().top - top - 8) / height * 100));
  if (line === captionLine) return;
  captionLine = line;
  for (const cue of track.cues || []) cue.line = line;
}

if ("ResizeObserver" in window) {
  const resize = new ResizeObserver(positionCaptions);
  resize.observe(screen);
  resize.observe($("controls"));
}

function rebuild() {
  const visible = track.mode === "showing";
  track.mode = "hidden";
  for (const cue of Array.from(track.cues)) track.removeCue(cue);
  for (const [start, end, text] of adjustedCues(caption?.data.cues || [], delay * 100, caption?.syncPoints)) {
    const endInVideo = end / 1000 - offset;
    if (endInVideo <= 0) continue;
    const plain = text
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
    const cue = new VTTCue(Math.max(0, start / 1000 - offset), endInVideo, plain);
    cue.snapToLines = false;
    cue.line = captionLine;
    cue.lineAlign = "end";
    cue.size = 90;
    track.addCue(cue);
  }
  showCaptions(visible);
  $("delay").value = (delay / 10).toFixed(1) + "s";
  $("exportStatus").hidden = true;
}

function setDriftStatus(message = "") {
  $("driftStatus").textContent = message;
  $("driftStatus").hidden = !message;
}

function drawDrift() {
  const active = validSyncPoints(caption?.syncPoints);
  $("driftActive").hidden = !active;
  $("clearDrift").disabled = !active;
}

function fillDriftFields() {
  const points = validSyncPoints(caption?.syncPoints) ? caption.syncPoints : null;
  const cues = caption?.data.cues ?? [];
  const starts = [cues[0]?.[0], cues.at(-1)?.[0]];
  for (const [index, fields] of syncFields.entries()) {
    const start = points?.[index][0] ?? Math.max(0, Math.round(1000 * starts[index]));
    fields.subtitle.value = Number.isSafeInteger(start) ? formatTimecode(start) : "";
    fields.video.value = points ? formatTimecode(points[index][1]) : "";
  }
  drawDrift();
  setDriftStatus();
}

function timingChanged() {
  rebuild();
  video.dispatchEvent(new Event("subtitlechange"));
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
  $("driftSync").hidden = !data;
  $("driftSync").open = false;
  fillDriftFields();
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
video.onclick = $("bigplay").onclick = () => {
  if (movie) screen.focus({ preventScroll: true });
  toggle();
};
$("play").onclick = toggle;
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
  if (!caption) return $("subtitle").click();
  showCaptions(track.mode !== "showing");
  video.dispatchEvent(new Event("subtitlechange"));
};
$("earlier").onclick = () => {
  delay--;
  timingChanged();
};
$("later").onclick = () => {
  delay++;
  timingChanged();
};
$("reset").onclick = () => {
  delay = 0;
  timingChanged();
};
$("driftForm").oninput = () => setDriftStatus();
for (const fields of syncFields) {
  fields.playhead.onclick = () => {
    fields.video.value = formatTimecode(Math.round((offset + video.currentTime) * 1000));
    setDriftStatus();
  };
}
$("driftForm").onsubmit = (event) => {
  event.preventDefault();
  if (!caption) return;
  const points = syncFields.map(fields => [parseTimecode(fields.subtitle.value), parseTimecode(fields.video.value)]);
  if (points.some(point => point.some(Number.isNaN)))
    return setDriftStatus("Enter all four times. Use a time such as 00:01:23.450 or enter seconds.");
  if (!validSyncPoints(points))
    return setDriftStatus("The second subtitle and video times must both be later than the first.");
  caption = { ...caption, syncPoints: points };
  delay = 0;
  drawDrift();
  timingChanged();
  setDriftStatus("Two-point sync applied.");
};
$("clearDrift").onclick = () => {
  if (!caption) return;
  caption = { ...caption, syncPoints: null };
  fillDriftFields();
  timingChanged();
  syncFields[0].subtitle.focus();
  setDriftStatus("Two-point sync cleared.");
};
$("exportSrt").onclick = () => {
  if (!caption) return;
  const srt = toSrt(caption.data.cues, delay * 100, caption.syncPoints);
  if (!srt) {
    $("exportStatus").textContent = "The current timing leaves no subtitle cues to export.";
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

const shortcutButtons = new Map([
  [" ", $("play")], ["k", $("play")], ["arrowleft", backTen], ["arrowright", forwardTen],
  ["m", $("mute")], ["c", $("captions")], ["f", $("full")],
]);
screen.addEventListener("keydown", (event) => {
  if (!movie || event.defaultPrevented || event.isComposing ||
      event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
      event.target.closest("input, textarea, select, [contenteditable]")) return;
  if (event.key === " " && event.target.closest("button, a")) return;
  const button = shortcutButtons.get(event.key.toLowerCase());
  if (!button || button.disabled) return;
  event.preventDefault();
  if (event.repeat) return;
  button.click();
  wake();
});

const appearanceKey = "subframe.captionAppearance";
const appearance = { size: $("captionSize"), contrast: $("captionContrast") };
function drawAppearance() {
  video.dataset.captionSize = appearance.size.value;
  video.dataset.captionContrast = appearance.contrast.value;
}
function restoreAppearance() {
  try {
    const preferences = JSON.parse(localStorage.getItem(appearanceKey));
    for (const [key, select] of Object.entries(appearance)) {
      if ([...select.options].some(option => option.value === preferences?.[key]))
        select.value = preferences[key];
    }
  } catch {}
  drawAppearance();
}
for (const select of Object.values(appearance)) select.onchange = () => {
  drawAppearance();
  try {
    localStorage.setItem(appearanceKey, JSON.stringify({ size: appearance.size.value, contrast: appearance.contrast.value }));
  } catch {}
};
window.addEventListener("subframe-profile-restored", restoreAppearance);
restoreAppearance();
