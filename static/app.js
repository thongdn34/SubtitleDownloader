import { $, hosted, playbackInfo, setIcon, setMovie, setSubtitle } from "./player.js";
import { toggleMenu } from "./landing.js";
import { initEmbeddedSubtitles } from "./embedded-subtitles.js";
import { languageLabel, putMatch, readMatch, searchOptions } from "./search-options.js";
import { describeSubtitleFailure } from "./subtitle-recovery.js";
import { browserFileBytes, matchingBackupTrack } from "./library-backup.js";
import "./discovery.js";
import {
  availability,
  checkpoint,
  forget,
  formatSize,
  initLibrary,
  loadSample,
  pendingSaves,
  recordFor,
  removeSampleCopy,
  renderLibrary,
  restore,
  saveBrowserCopy,
  saveMatch,
  stopWatching,
  updateOffline,
  watch,
} from "./library.js";

let auth = { key: "" };
let movie, query, pendingOpen, pendingCaption, afterKey, refreshAccount, retryTimer;
let relinking;
let keySession = 0;
let results = [];
let generation = 0;
let requestId = 0;
let selection = 0;
let streaming = false;
const cache = new Map();
const downloading = new Map();
const showEmbeddedSubtitles = initEmbeddedSubtitles(post, useEmbeddedTrack);

function cacheSubtitle(fileId, data) {
  cache.set(fileId, data);
  if (cache.size > 20) cache.delete(cache.keys().next().value);
}

function downloadSubtitle(fileId) {
  if (!downloading.has(fileId)) {
    const request = post("download", { ...auth, id: fileId })
      .then((data) => {
        cacheSubtitle(fileId, data);
        return data;
      })
      .finally(() => downloading.delete(fileId));
    downloading.set(fileId, request);
  }
  return downloading.get(fileId);
}

function message(
  text = "",
  id = $("sourceDialog").open ? "sourceError" : "error",
) {
  $(id).textContent = text;
  $(id).hidden = !text;
}

async function post(endpoint, data) {
  const binary = data instanceof File;
  let response;
  try {
    response = await fetch("/api/" + endpoint, {
      method: "POST",
      headers: {
        "X-Subframe": "1",
        "Content-Type": binary ? "application/octet-stream" : "application/json",
      },
      body: binary ? data : JSON.stringify(data),
    });
  } catch (error) {
    if (!["search", "login", "download"].includes(endpoint)) throw error;
    throw Object.assign(Error("Could not reach the subtitle service."), {
      code: navigator.onLine ? "service_unavailable" : "offline",
    });
  }
  if (hosted && endpoint === "download" && response.ok) {
    const { parseSubtitle } = await import("./subtitles.js");
    return parseSubtitle(await response.arrayBuffer());
  }
  if (response.status === 413 && (endpoint === "local" || endpoint === "download"))
    throw Error("Choose a subtitle under 4 MB.");
  const result = response.headers.get("Content-Type")?.includes("application/json")
    ? await response.json().catch(() => null) : null;
  if (!response.ok) {
    const retry = response.headers.get("Retry-After");
    const seconds = /^[0-9]{1,5}$/.test(retry) ? Number(retry) : 0;
    throw Object.assign(Error(result?.error || "The subtitle service is unavailable."), {
      status: response.status, code: result?.code,
      retryAfter: seconds > 0 && seconds <= 86400 ? seconds : 0,
    });
  }
  if (!result) throw Error(hosted ? "The subtitle service is unavailable. Try again later." : "Restart the local server and try again.");
  return result;
}

function keyDialog(next, { activity = "search", error, account = false } = {}) {
  keySession++;
  afterKey = next;
  refreshAccount = error?.code === "auth_required";
  $("secret").value = auth.key;
  $("clear").hidden = !auth.key;
  $("keyUseLocal").hidden = !next;
  $("accountSettings").open = account || refreshAccount;
  $("keyPurpose").textContent = next
    ? "Copy your consumer API key from OpenSubtitles and paste it here to " + (activity === "search" ? "search for this video." : "preview this subtitle.")
    : "Use an OpenSubtitles consumer API key to find and download subtitles.";
  $("apply").textContent = next ? (activity === "search" ? "Use key and search" : "Use key and preview") : "Use key";
  $("apply").disabled = false;
  message(error ? describeSubtitleFailure(error).detail : "", "keyError");
  if (!$("credentials").open) $("credentials").showModal();
  $("secret").focus();
}

function clearSubtitleRecovery() {
  clearTimeout(retryTimer);
  $("subtitleRecovery").hidden = true;
  $("retrySubtitles").onclick = $("recoveryKey").onclick = null;
}

function showSubtitleRecovery(error, activity, retry) {
  clearSubtitleRecovery();
  const state = describeSubtitleFailure(error);
  $("recoveryTitle").textContent = state.title;
  $("recoveryDetail").textContent = state.detail;
  const key = $("recoveryKey");
  const offerAccount = state.code === "provider_quota" && !auth.token;
  key.hidden = !state.key && !offerAccount;
  key.textContent = state.key || "Sign in to OpenSubtitles";
  key.onclick = () => keyDialog(retry, { activity, error: state.key ? error : undefined, account: offerAccount });
  const retryButton = $("retrySubtitles");
  retryButton.hidden = !state.retry;
  retryButton.textContent = activity === "search" ? "Retry search" : "Retry preview";
  retryButton.onclick = retry;
  retryButton.disabled = Boolean(state.retry && error.retryAfter);
  if (retryButton.disabled) {
    retryTimer = setTimeout(() => {
      retryButton.disabled = false;
      $("recoveryDetail").textContent = "You can retry now or load a subtitle file.";
    }, error.retryAfter * 1000);
  }
  $("subtitleRecovery").hidden = false;
  if (activity === "search") $("subtitleRecovery").scrollIntoView({ block: "nearest", behavior: "instant" });
}

function changeAuth(next) {
  auth = next;
  const dot = $("key").querySelector("i");
  dot.classList.toggle("ready", Boolean(auth.key));
  dot.title = auth.token
    ? "Signed in"
    : auth.key
      ? "Key set for this tab"
      : "No key set";
  $("key").querySelector("span").textContent = auth.token
    ? "Signed in"
    : "API key";
}

$("key").onclick = () => keyDialog();
$("help").onclick = () => $("guide").showModal();
document.querySelectorAll(".close").forEach((button) => {
  button.onclick = () => button.closest("dialog").close();
});
$("credentials").onclose = () => {
  if ($("credentials").open) return;
  keySession++;
  $("settings").reset();
  $("accountSettings").open = false;
  afterKey = null;
};
$("settings").onsubmit = async (event) => {
  event.preventDefault();
  const key = $("secret").value.trim();
  if (!key) return message("Enter your API key.", "keyError");
  const username = $("username").value.trim();
  const password = $("password").value;
  const session = keySession;
  const resume = afterKey;
  message("", "keyError");
  $("apply").disabled = true;
  try {
    const reuse = auth.key === key && !refreshAccount;
    let token = reuse ? auth.token : undefined;
    let apiHost = reuse ? auth.apiHost : undefined;
    if (username || password) {
      const data = await post("login", { key, username, password });
      token = data.token;
      apiHost = data.apiHost;
    }
    if (session !== keySession || !$("credentials").open) return;
    changeAuth({ key, token, apiHost });
    $("credentials").close();
    message();
    resume?.();
  } catch (error) {
    if (session === keySession && $("credentials").open) message(describeSubtitleFailure(error).detail, "keyError");
  } finally {
    if (session === keySession) $("apply").disabled = false;
  }
};
$("keyUseLocal").onclick = () => {
  $("credentials").close();
  $("subtitle").click();
};
$("clear").onclick = () => {
  changeAuth({ key: "" });
  $("credentials").close();
};

async function hashFile(file) {
  if (!file || file.size < 65536) return "";
  let hash = BigInt(file.size);
  for (const start of [0, file.size - 65536]) {
    const chunk = new DataView(
      await file.slice(start, start + 65536).arrayBuffer(),
    );
    for (let i = 0; i < 65536; i += 8) hash += chunk.getBigUint64(i, true);
  }
  return BigInt.asUintN(64, hash).toString(16).padStart(16, "0");
}

function busy(value) {
  $("search").disabled = $("more").disabled = value;
  $("search").querySelector("span").textContent = value
    ? "Searching…"
    : "Search subtitles";
  setIcon(
    "search",
    value ? "loader-circle" : "search",
    value ? "Searching" : "Search subtitles",
  );
}

function empty(title, detail) {
  $("empty").hidden = false;
  $("list").hidden = $("more").hidden = true;
  $("empty").querySelector("h3").textContent = title;
  $("empty").querySelector("p").textContent = detail;
}

function resetResults() {
  clearSubtitleRecovery();
  requestId++;
  results = [];
  query = null;
  busy(false);
  $("count").textContent = "0";
  $("list").replaceChildren();
  empty(
    "No subtitles yet",
    streaming
      ? "Load a Stremio stream and search for subtitles."
      : "Choose a movie and search to see available subtitles here.",
  );
}

function clearTrack() {
  selection++;
  setSubtitle(null);
}

function clearMovie() {
  stopWatching();
  generation++;
  pendingOpen = movie = null;
  relinking = undefined;
  showEmbeddedSubtitles(null);
  drawPlayerStart();
  drawBackupTrack();
  putMatch(null);
  connecting(false);
  clearTrack();
  setMovie(null);
  resetResults();
  $("movieTitle").textContent = "Player";
  message();
}

function loadAtPosition(data, entry) {
  setMovie({
    ...data,
    position: entry.position,
    duration: entry.duration,
    compatible: entry.compatible,
  });
}

function selectMovie(data, entry) {
  if ($("sourceDialog").open) $("sourceDialog").close();
  const url = "/player?id=" + encodeURIComponent(entry.id);
  if (location.pathname + location.search !== url) {
    history.pushState(null, "", url);
  }
  showPage(true);
  movie = data;
  movie.entry = entry;
  relinking = undefined;
  showEmbeddedSubtitles(movie);
  drawPlayerStart();
  drawBackupTrack();
  putMatch(entry);
  $("movieTitle").textContent = entry.title;
  loadAtPosition(data, entry);
  if (entry.caption) {
    const caption = entry.caption;
    // Only OpenSubtitles tracks had a generated download filename in older history.
    caption.source ??= caption.filename ? "OpenSubtitles" : "Local";
    if (caption.fileId) cacheSubtitle(caption.fileId, caption.data);
    setSubtitle(caption, entry);
  }
  watch(entry, movie.file);
  if (entry.sample) {
    empty("Try the sample captions", "Press Play to see the included captions, then adjust their timing or export them.");
  } else {
    empty("Add subtitles", "Load a subtitle file or search OpenSubtitles for this video.");
    if (pendingCaption) {
      const file = pendingCaption;
      pendingCaption = undefined;
      drawPlayerStart();
      loadLocal(file);
    }
  }
}

function displayName(name) {
  return (
    name
      .replace(/\.[^.]+$/, "")
      .replace(/[._]+/g, " ")
      .trim() || name
  );
}

function sourceMode(stream) {
  if (streaming === stream) return;
  streaming = stream;
  $("path").value = "";
  $("streamTitle").value = "";
  $("pathField").hidden = stream;
  $("streamForm").hidden = $("titleField").hidden = !stream;
  $("matchTitleField").hidden = stream;
  $("fileMode").setAttribute("aria-pressed", String(!stream));
  $("streamMode").setAttribute("aria-pressed", String(stream));
  clearMovie();
  if (stream) $("streamUrl").focus();
}

function connecting(active) {
  $("connect").disabled = active;
  $("connect").querySelector("span").textContent = active
    ? "Loading…"
    : "Load stream";
}

function openStream(saved) {
  if (movie || pendingOpen) return pendingOpen;
  saved ??= relinking?.kind === "stream" ? relinking : undefined;
  const url = $("streamUrl").value.trim();
  if (!url) {
    message("Paste a local Stremio stream link first.");
    $("streamUrl").focus();
    return;
  }
  const current = generation;
  message();
  connecting(true);
  pendingOpen = post("stream", { url })
    .then(async ({ id, name, title, size }) => {
      if (generation !== current) return;
      if (!$("streamTitle").value.trim()) $("streamTitle").value = title;
      const entry =
        saved ||
        (await recordFor(url, title || displayName(name) || "Stremio stream"));
      if (generation !== current) return;
      Object.assign(entry, { source: url, link: url, name, size, kind: "stream" });
      if (saved) $("streamTitle").value = entry.title;
      selectMovie(
        {
          movie: id,
          name: name || "Stream.mkv",
          url: "/media/" + id,
          stream: true,
        },
        entry,
      );
      if (!$("streamTitle").value.trim()) {
        empty(
          "Stream loaded",
          "Enter a movie title above to search for subtitles.",
        );
        $("streamTitle").focus();
      }
    })
    .catch((error) => {
      if (generation === current) message(error.message);
    })
    .finally(() => {
      if (generation === current) {
        connecting(false);
        pendingOpen = null;
      }
    });
  return pendingOpen;
}

$("fileMode").onclick = () => sourceMode(false);
$("streamMode").onclick = () => sourceMode(true);
$("streamForm").onsubmit = (event) => {
  event.preventDefault();
  if (movie) {
    clearMovie();
    $("streamTitle").value = "";
  }
  openStream();
};
$("streamUrl").oninput = () => {
  changeSourceInput();
  $("streamTitle").value = "";
};
$("streamTitle").oninput = () => {
  if (movie && $("streamTitle").value.trim()) {
    movie.entry.title = $("streamTitle").value.trim();
    $("movieTitle").textContent = movie.entry.title;
    checkpoint();
  }
  message();
  resetResults();
};

function openPath(saved) {
  if (hosted || streaming) return;
  if (movie || pendingOpen) return pendingOpen;
  saved ??= ["file", "path"].includes(relinking?.kind) ? relinking : undefined;
  const path = $("path").value.trim();
  if (!path) return;
  const current = generation;
  pendingOpen = post("open", { path })
    .then(async ({ id, name }) => {
      if (generation === current) {
        message();
        const source = path.replace(/^"|"$/g, "");
        const entry = saved || (await recordFor(source, displayName(name)));
        if (generation !== current) return;
        Object.assign(entry, { source, path: source, kind: "path", name });
        selectMovie({ movie: id, name, url: "/media/" + id }, entry);
      }
    })
    .catch((error) => {
      if (generation !== current) return;
      if (saved?.kind === "path") startRelink(saved);
      message(error.message);
    })
    .finally(() => {
      if (generation === current) pendingOpen = null;
    });
  return pendingOpen;
}

async function browse(file, saved) {
  if (!file) return;
  const relink = !saved && ["file", "path"].includes(relinking?.kind);
  if (relink) saved = relinking;
  const name = file.name || saved?.name;
  if (!/\.(mkv|mp4|avi|mov|wmv|webm|m4v)$/i.test(name))
    return message("Choose a movie file.");
  const expectedBytes = relink && browserFileBytes(saved);
  if (expectedBytes && expectedBytes !== file.size)
    return message("This file has a different size. Choose the original movie to resume playback.");
  if (streaming) sourceMode(false);
  else clearMovie();
  $("path").value = name;
  const source = JSON.stringify([name, file.size, file.lastModified]);
  const current = generation;
  const entry = saved || (await recordFor(source, displayName(name)));
  if (current !== generation) return;
  Object.assign(entry, { source, kind: "file", name, path: undefined });
  selectMovie({ file, name, url: URL.createObjectURL(file) }, entry);
}

function startRelink(entry) {
  relinking = entry;
  $("movieTitle").textContent = entry.title;
  drawPlayerStart();
}

function changeSourceInput() {
  const saved = relinking;
  clearMovie();
  if (saved) startRelink(saved);
}

$("path").oninput = changeSourceInput;
$("path").onchange = () => openPath();
$("path").onpaste = (event) => {
  const text = event.clipboardData?.getData("text/plain").trim();
  if (/^http:\/\/(?:127\.0\.0\.1|localhost):11470\//i.test(text)) {
    event.preventDefault();
    sourceMode(true);
    $("streamUrl").value = text;
    openStream();
  } else setTimeout(openPath, 0);
};
$("browse").onclick = () => $("movies").click();
$("movies").onchange = (e) => {
  browse(e.target.files[0]);
  e.target.value = "";
};
$("searchOptions").addEventListener("settingschange", ({ detail }) => {
  if (detail === "match" && movie) {
    try {
      saveMatch(movie.entry, readMatch()).catch(() => message("Could not save this movie’s search overrides."));
    } catch {
      // Keep partial episode input in the form until both numbers are valid.
    }
  }
  message();
  resetResults();
});
$("sort").onchange = render;

const matchReasonLabels = new Map([
  ["hash", "Hash match"],
  ["episode", "Season and episode match"],
  ["title", "Title match"],
  ["year", "Release year match"],
  ["release", "Release filename match"],
  ["different_episode", "Different season or episode"],
  ["different_year", "Different release year"],
]);

function render() {
  if (!results.length) return;
  const caption = playbackInfo().caption;
  let activeId = caption?.fileId;
  if (caption?.source === "OpenSubtitles" && !activeId) {
    const matches = results.filter((file) => file.name === caption.name);
    if (matches.length === 1) activeId = matches[0].id;
  }
  const order = [...results];
  if ($("sort").value === "match")
    order.sort((a, b) => (b.matchScore ?? 0) - (a.matchScore ?? 0));
  if ($("sort").value === "downloads")
    order.sort((a, b) => b.downloads - a.downloads);
  if ($("sort").value === "date")
    order.sort((a, b) => b.date.localeCompare(a.date));
  $("list").replaceChildren();
  $("count").textContent = results.length;
  $("more").hidden = !query?.more;
  $("empty").hidden = true;
  $("list").hidden = false;
  for (const file of order) {
    const active = activeId === file.id;
    const downloaded = cache.has(file.id);
    const status = active ? "Selected" : downloaded ? "Downloaded" : "Preview";
    const icon = active ? "circle-check" : downloaded ? "check" : "play";
    const row = document.createElement("button");
    row.className = "result";
    row.id = "subtitle-result-" + file.id;
    row.setAttribute("aria-pressed", String(active));
    row.dataset.status = status;
    row.title = status + " · OpenSubtitles · " + file.name;
    row.innerHTML =
      '<div><strong></strong><small><svg class="icon" aria-hidden="true"><use href="/static/icons.svg#download"></use></svg></small></div><svg class="icon" aria-hidden="true"><use></use></svg>';
    row.querySelector("strong").textContent = file.name;
    const reasons = file.matchReasons?.map(reason => matchReasonLabels.get(reason)) ??
      (file.match ? ["Hash match"] : []);
    row
      .querySelector("small")
      .append(
        [
          Number(file.downloads).toLocaleString(),
          languageLabel(file.language),
          ...reasons,
          file.trusted && "Trusted",
          file.hi && "HI",
          file.uploader,
        ]
          .filter(Boolean)
          .join(" · "),
      );
    row
      .querySelector(":scope > svg use")
      .setAttribute("href", "/static/icons.svg#" + icon);
    row.onclick = () => preview(file);
    $("list").append(row);
  }
}

async function search(more = false) {
  const current = generation;
  await (streaming ? openStream() : openPath());
  if (current !== generation || $("search").disabled || (more && !query?.more)) return;
  if (!movie) {
    if (hosted) {
      message("Choose a movie or drop one into the player first.");
      $("browse").focus();
    } else if (!streaming && !$("path").value.trim()) {
      message("Browse for a movie or paste its full path first.");
      $("path").focus();
    }
    return;
  }
  const title = $("streamTitle").value.trim();
  if (streaming && !title) {
    message("Enter a movie title to search for stream subtitles.");
    $("streamTitle").focus();
    return;
  }
  let options;
  try {
    options = searchOptions();
  } catch (error) {
    $("searchOptions").open = true;
    message(error.message);
    return;
  }
  if (!auth.key) {
    const requested = requestId;
    return keyDialog(() => {
      if (current === generation && requested === requestId) search(more);
    });
  }
  clearSubtitleRecovery();
  message();
  if (!more) {
    resetResults();
    empty("Searching OpenSubtitles…", "Looking for a match for your movie.");
  }
  const id = ++requestId;
  busy(true);
  try {
    const source = movie.movie
      ? { movie: movie.movie }
      : { name: movie.name, hash: options.match || query?.method === "title" ? "" : await hashFile(movie.file) };
    if (streaming) source.title = title;
    if (id !== requestId) return;
    const page = more ? query.page + 1 : 1;
    const data = await post("search", {
      ...auth,
      ...source,
      ...options,
      page,
      method: query?.method,
    });
    if (id !== requestId) return;
    query = { page, method: data.method, more: data.more };
    const byId = new Map(results.map(item => [item.id, item]));
    for (const file of data.files) {
      const previous = byId.get(file.id);
      if (!previous || (file.matchScore ?? 0) > (previous.matchScore ?? 0))
        byId.set(file.id, file);
    }
    results = [...byId.values()];
    if (data.needsTitle) {
      empty(
        "Add a title to search",
        streaming
          ? "Enter the movie or series title in the stream title field."
          : "Enter the movie or series title in Search options.",
      );
      if (!streaming) $("searchOptions").open = true;
    } else if (!results.length)
      empty(
        "No matches found",
        "Try another language or edit the title in Search options.",
      );
    else render();
  } catch (error) {
    if (id !== requestId) return;
    if (!more) $("empty").hidden = true;
    showSubtitleRecovery(error, "search", () => {
      if (id === requestId) search(more);
    });
  } finally {
    if (id === requestId) busy(false);
  }
}

$("find").onsubmit = (event) => {
  event.preventDefault();
  search();
};
$("more").onclick = () => search(true);

async function preview(file) {
  const row = $("subtitle-result-" + file.id);
  if (!row || row.disabled) return;
  const id = ++selection;
  clearSubtitleRecovery();
  message();
  if (!cache.has(file.id) && !auth.key) {
    return keyDialog(() => {
      if (id === selection) preview(file);
    }, { activity: "preview" });
  }
  row.disabled = true;
  row.querySelector("small").textContent = "Loading subtitle…";
  try {
    const data = cache.get(file.id) ?? (await downloadSubtitle(file.id));
    if (id !== selection) return;
    const stem = movie.stream
      ? $("streamTitle").value.trim()
      : movie.name.replace(/\.[^.]+$/, "");
    const filename =
      stem.replace(/[<>:"/\\|?*]/g, "_") +
      "." +
      (file.language || $("language").value) +
      ".srt";
    await loadCaption({
      data,
      name: file.name,
      filename,
      source: "OpenSubtitles",
      fileId: file.id,
    }, id);
  } catch (error) {
    if (id !== selection) return;
    showSubtitleRecovery(error, "preview", () => {
      if (id === selection) preview(file);
    });
  } finally {
    if (results.length) render();
  }
}

function drawPlayerStart() {
  $("playerStart").hidden = !!movie;
  $("playerStartHint").textContent = relinking
    ? relinking.kind === "stream"
      ? hosted ? "Open this backup in the desktop player to reconnect the Stremio stream." :
        "Paste the Stremio link for this movie to resume playback."
      : hosted ? "Browse for the original movie in its new location to resume playback." :
        "Browse for the original movie or paste its new path to resume playback."
    : "Try a sample with captions, or load a subtitle file and choose your video.";
  $("pendingCaption").hidden = !pendingCaption;
  $("pendingCaptionStatus").textContent = pendingCaption
    ? "Ready to load " + pendingCaption.name + ". Choose a video to use it with."
    : "";
}

function drawBackupTrack() {
  $("restoredTrack").hidden = !movie?.entry.backupTrack;
}

function applyCaption(caption, savedTrack) {
  if (savedTrack) {
    delete movie.entry.backupTrack;
    caption = { ...caption, syncPoints: savedTrack.syncPoints };
  }
  setSubtitle(caption, savedTrack);
  checkpoint();
  drawBackupTrack();
}

async function loadCaption(caption, id) {
  const savedTrack = await matchingBackupTrack(movie.entry, caption);
  if (id !== selection) return;
  applyCaption(caption, savedTrack);
}

async function useEmbeddedTrack(track, name) {
  const id = ++selection;
  clearSubtitleRecovery();
  message();
  try {
    const data = await post("embedded/extract", { movie: movie.movie, track });
    if (id !== selection) return;
    await loadCaption({ data, name, source: "Embedded" }, id);
    if (results.length) render();
  } catch (error) {
    if (id === selection) throw error;
  }
}

async function loadLocal(file) {
  if (!file) return;
  const id = ++selection;
  clearSubtitleRecovery();
  message();
  try {
    if (file.size > 4 * 1024 * 1024)
      throw Error("Choose a subtitle under 4 MB.");
    if (!movie) {
      pendingCaption = file;
      drawPlayerStart();
      $(streaming ? "streamUrl" : "browse").focus();
      return;
    }
    const data = hosted
      ? (await import("./subtitles.js")).parseSubtitle(await file.arrayBuffer())
      : await post("local", file);
    if (id !== selection) return;
    await loadCaption({ data, name: file.name, source: "Local" }, id);
    if (id === selection && results.length) render();
  } catch (error) {
    if (id === selection) message(error.message);
  }
}

$("remove").onclick = () => {
  clearTrack();
  checkpoint();
  if (results.length) render();
};
function chooseLocalSubtitle() {
  $("subtitle").click();
}

$("load").onclick = $("chooseFirstSubtitle").onclick = $("recoveryLocal").onclick = chooseLocalSubtitle;
$("clearPendingCaption").onclick = () => {
  pendingCaption = undefined;
  drawPlayerStart();
  $("chooseFirstSubtitle").focus();
};
$("subtitle").onchange = (event) => {
  loadLocal(event.target.files[0]);
  event.target.value = "";
};
document.ondragover = (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  document.body.classList.add("drag");
};
document.ondragleave = (event) => {
  if (!event.relatedTarget) document.body.classList.remove("drag");
};
document.ondrop = (event) => {
  event.preventDefault();
  document.body.classList.remove("drag");
  const file = event.dataTransfer.files[0];
  if (/\.(vtt|srt|ass|ssa)$/i.test(file?.name)) {
    loadLocal(file);
  } else browse(file);
};

function showPage(player) {
  $("homePage").hidden = player;
  $("playerPage").hidden = !player;
  document.title = "Subframe · " + (player ? "Player" : "Home");
  document.querySelectorAll("nav a").forEach((link) => {
    const active =
      link.pathname === location.pathname && link.hash === location.hash;
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  if (!player) renderLibrary();
  const anchor =
    location.hash && document.getElementById(location.hash.slice(1));
  if (anchor && $("homePage").contains(anchor)) anchor.scrollIntoView();
  else window.scrollTo({ top: 0, behavior: "instant" });
}

async function route() {
  toggleMenu(false);
  const player = location.pathname === "/player";
  const id = new URLSearchParams(location.search).get("id");
  if (player && movie && (!id || movie.entry.id === id)) {
    history.replaceState(null, "", "/player?id=" + movie.entry.id);
    showPage(true);
    return;
  }
  clearMovie();
  sourceMode(false);
  $("path").value = $("streamUrl").value = "";
  showPage(player);
  if (!player || !id) return;
  const current = generation;
  try {
    const saved = await restore(id);
    if (current !== generation) return;
    if (!saved)
      throw Error(
        "Movie no longer in history. Open a file or stream to continue.",
      );
    const { file, entry } = saved;
    if ((entry.kind === "file" && !entry.source) || (entry.kind === "stream" && !entry.link)) {
      if (entry.kind === "stream" && !hosted) sourceMode(true);
      startRelink(entry);
      return;
    }
    if (entry.sample) {
      const name = entry.title + ".mp4";
      $("path").value = name;
      const { url, cached } = await loadSample(entry);
      const savedTrack = await matchingBackupTrack(entry, entry.caption);
      if (current !== generation) {
        if (url.startsWith("blob:")) URL.revokeObjectURL(url);
        return;
      }
      selectMovie({ name, url }, entry);
      if (savedTrack) applyCaption(entry.caption, savedTrack);
      $("bigplay").focus({ preventScroll: true });
      if (hosted) await updateOffline(entry, { cached, copyMissing: entry.copyMissing && !cached });
    } else if (entry.path) {
      $("path").value = entry.path;
      await openPath(entry);
    } else if (entry.link) {
      sourceMode(true);
      $("streamUrl").value = entry.link;
      $("streamTitle").value = entry.title;
      const token = generation;
      if (entry.job && !entry.key) {
        const saved = await post("offline/status", { key: entry.job }).catch(error =>
          error.status === 404 ? { state: "missing", error: error.message } : null,
        );
        if (token !== generation) return;
        if (saved?.state === "saved") await updateOffline(entry, {
          key: saved.key, job: undefined, copyMissing: false, saveInterrupted: false,
        });
        else if (saved?.state === "missing") {
          await updateOffline(entry, { job: undefined, saveInterrupted: true });
          entry.offlineNotice = saved.error;
        }
        else followSave(entry);
      }
      if (token !== generation) return;
      if (!entry.key) return openStream(entry);
      try {
        const data = await post("offline/open", { key: entry.key });
        if (token !== generation) return;
        selectMovie(
          { movie: data.id, name: entry.name, url: "/media/" + data.id },
          entry,
        );
      } catch (error) {
        if (token !== generation) return;
        if (error.status === 404) {
          await updateOffline(entry, { key: undefined, copyMissing: true });
          if (token !== generation) return;
          await openStream(entry);
          if (token === generation && !movie)
            message("The offline copy is missing. Start playback in Stremio and reload this movie to recover it.");
          return;
        }
        message(error.message);
      }
    } else if (file) browse(file, entry);
    else {
      startRelink(entry);
      throw Error(entry.copyMissing
        ? "Your browser removed this offline copy. Browse for the original video to restore playback and save it again."
        : "Browse for the original file to resume this movie.");
    }
  } catch (error) {
    if (current === generation) message(error.message);
  }
}

$("openFile").onclick = () => $("movies").click();
function sourceDialog(stream) {
  $("sourceLabel").textContent = stream ? "Stremio link" : "Open by file path";
  $("sourceHint").textContent = stream
    ? "Paste the stream link from Stremio desktop"
    : "Paste the full path to your movie";
  $("sourceValue").placeholder = stream
    ? "http://127.0.0.1:11470/…"
    : "C:\\Movies\\Film.mp4";
  $("sourceValue").value = "";
  $("sourceDialog").showModal();
  sourceMode(stream);
  message();
  $("sourceValue").focus();
}

$("fromPath").onclick = () => sourceDialog(false);
$("fromStream").onclick = () => sourceDialog(true);
$("sourceDialog").onclose = () => {
  if ($("playerPage").hidden) clearMovie();
  $("openSource").disabled = false;
};
$("sourceForm").onsubmit = async (event) => {
  event.preventDefault();
  const value = $("sourceValue").value.trim();
  if (!value) return message("Enter a movie path or Stremio link.");
  $("openSource").disabled = true;
  if (streaming) $("streamUrl").value = value;
  else $("path").value = value;
  await (streaming ? openStream() : openPath());
  $("openSource").disabled = false;
};

const monitoredSaves = new Set();

function saveProgress(entry, state) {
  entry.saveState = state;
  if (movie?.entry.id === entry.id) {
    movie.entry.saveState = state;
    availability(movie.entry);
  }
}

async function switchToSavedMovie(entry, key) {
  const playingMovie = movie;
  if (playingMovie?.entry.id !== entry.id || !playingMovie.stream) return;
  const local = await post("offline/open", { key });
  if (movie !== playingMovie) return;
  const playing = !$("video").paused;
  checkpoint();
  Object.assign(movie, { movie: local.id, url: "/media/" + local.id, stream: false });
  loadAtPosition(movie, movie.entry);
  if (playing) $("play").click();
}

async function followSave(entry) {
  const job = entry.job;
  if (!job || monitoredSaves.has(job)) return;
  monitoredSaves.add(job);
  let failures = 0;
  try {
    while (true) {
      let result;
      try {
        result = await post("offline/status", { key: job });
      } catch (error) {
        if (error.status === 404) result = { state: "failed", error: error.message };
      }
      if (!result && ++failures >= 3) {
        saveProgress(entry, { state: "unavailable" });
        return;
      }
      if (result) {
        failures = 0;
        saveProgress(entry, result);
        if (["saved", "cancelled", "failed"].includes(result.state)) {
          await updateOffline(entry, {
            job: undefined, key: result.key, saveInterrupted: result.state === "failed",
            ...(result.key ? { copyMissing: false } : {}),
          });
          saveProgress(entry, undefined);
          renderLibrary();
          if (result.state === "saved") await switchToSavedMovie(entry, result.key);
          if (result.error) message(result.error);
          return;
        }
      }
      await new Promise((resolve) => setTimeout(resolve, result ? 750 : 2500));
    }
  } catch (error) {
    message(error.message);
  } finally {
    monitoredSaves.delete(job);
  }
}

$("saveOffline").onclick = async () => {
  if (!movie) return;
  const { entry, movie: id, file } = movie;
  if (entry.saving || entry.job || entry.key || entry.cached) return;
  if (!file && !entry.size) return message("Stremio did not provide a size. Try a different stream.");
  if (!file && !window.confirm("Save a " + formatSize(entry.size) + " copy for offline playback?")) return;
  message();
  entry.offlineNotice = "";
  entry.saving = true;
  availability(entry);
  try {
    if (file) await saveBrowserCopy(entry, file);
    else {
      const result = await post("offline/save", { movie: id });
      await updateOffline(entry, { job: result.job, saveInterrupted: false });
      saveProgress(entry, result);
      followSave(entry);
    }
  } catch (error) {
    entry.offlineNotice = file || error.status
      ? error.message : "Could not start the offline save. Check that Subframe is running and try again.";
  } finally {
    entry.saving = false;
    availability(entry);
    renderLibrary();
  }
};

async function cancelSave(entry) {
  if (!entry?.job) return;
  try {
    const result = await post("offline/cancel", { key: entry.job });
    saveProgress(entry, result);
    followSave(entry);
  } catch (error) {
    message(error.message);
  }
}

$("cancelOffline").onclick = () => cancelSave(movie?.entry);
$("checkOffline").onclick = () => {
  if (!movie?.entry.job) return;
  saveProgress(movie.entry, null);
  followSave(movie.entry);
};
$("moviesGrid").addEventListener("cancel-save", ({ detail }) => cancelSave(detail));
$("moviesGrid").addEventListener("remove-copy", async ({ detail: entry }) => {
  try {
    if (entry.key) {
      await post("offline/remove", { key: entry.key });
      await updateOffline(entry, { key: undefined, copyMissing: false });
    } else if (entry.sample) {
      await removeSampleCopy(entry);
    } else {
      await updateOffline(entry, { cached: false, copyBytes: 0, copyMissing: false }, null);
    }
    renderLibrary();
  } catch (error) {
    message(error.message);
  }
});

$("moviesGrid").addEventListener("forget", async ({ detail: entry }) => {
  message();
  if (entry.job || entry.saving)
    return message("Cancel the offline save or wait for it to finish before removing this movie.");
  try {
    if (entry.key) await post("offline/remove", { key: entry.key });
    if (entry.sample && entry.cached) await removeSampleCopy(entry);
    await forget(entry);
  } catch (error) {
    message(error.message);
  }
});

document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-route]");
  if (
    !link ||
    event.button ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    event.altKey
  )
    return;
  event.preventDefault();
  if (link.href !== location.href) history.pushState(null, "", link.href);
  route();
});

window.addEventListener("popstate", route);
if (hosted && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
await initLibrary();
route();
if (!hosted) pendingSaves().then((entries) => entries.forEach(followSave)).catch(() => {});
