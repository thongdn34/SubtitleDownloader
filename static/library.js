import { $, hosted, clock, playbackInfo } from "./player.js";

const samples = [
  [
    "857195",
    "Beneath the Stars",
    6.72,
    "The night sky turns above the peaks.",
    "We wait for the first light.",
  ],
  [
    "3015510",
    "Chasing the Dawn",
    12,
    "The road ends here.",
    "Above us, the whole valley takes flight.",
  ],
  [
    "3571264",
    "The Blue Divide",
    12,
    "The waves carve a path through the rock.",
    "Then the tide draws back.",
  ],
  [
    "1851190",
    "Beyond Earth",
    16,
    "From here, there are no borders.",
    "Only the lights we leave on.",
  ],
].map(([id, title, duration, first, last]) => ({
  id,
  title,
  duration,
  sample: true,
  thumb: "/static/samples/" + id + ".webp",
  caption: {
    name: title + ".en.srt",
    data: {
      cues: [
        [0.1, duration / 2, first],
        [duration / 2, duration - 0.2, last],
      ],
    },
  },
}));

// Keep large files and timed text out of the library's metadata query.
let db;
const records = new Map();
const temporary = new Map();
const stores = ["movies", "files", "captions"];

function read(store, key) {
  return new Promise((resolve, reject) => {
    const table = db.transaction(store).objectStore(store);
    const request = key ? table.get(key) : table.getAll();
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function write(store, key, data) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, "readwrite");
    const table = tx.objectStore(store);
    if (data == null) table.delete(key);
    else table.put(data, key);
    tx.oncomplete = resolve;
    tx.onabort = () => reject(tx.error);
  });
}

export async function initLibrary() {
  try {
    db = await new Promise((resolve, reject) => {
      const request = indexedDB.open("subframe", 1);
      request.onupgradeneeded = () => {
        for (const store of stores) request.result.createObjectStore(store);
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    for (const entry of await read("movies")) records.set(entry.id, entry);
  } catch {
    db = null;
  }
  renderLibrary();
}

async function withCaption(entry) {
  if (db && !("caption" in entry)) {
    entry.caption = await read("captions", entry.id);
  }
  return entry;
}

export async function recordFor(source, title) {
  const existing = [...records.values()].find(
    (entry) => entry.source === source,
  );
  return existing
    ? withCaption(existing)
    : { id: crypto.randomUUID(), source, title };
}

export async function restore(id) {
  const record = records.get(id);
  if (!record) {
    const sample = samples.find((item) => item.id === id);
    return sample && { entry: { ...sample } };
  }
  const file =
    record.kind === "file"
      ? temporary.get(id) || (db && (await read("files", id)))
      : null;
  return { entry: await withCaption(record), file };
}

let current;
let lastCaption;
let lastWrite;
let captured;
let failed;
const video = $("video");

export function offlineReady(entry) {
  return entry.sample || entry.kind === "path" || entry.cached || entry.key;
}

export function availability(entry) {
  if (current !== entry) return;
  $("availability").hidden = !entry;
  if (!entry) return;
  $("saveOffline").hidden = !entry.link || !!entry.key;
  $("saveOffline").disabled = !!entry.saving || !db;
  $("offlineStatus").textContent =
    failed ||
    (!db
      ? "History unavailable · enable browser storage"
      : entry.saving
        ? "Saving… Keep Stremio and this tab open."
        : entry.key
          ? "Available offline · Saved stream"
          : entry.link
            ? "Streaming · Requires Stremio"
            : entry.sample
              ? "Available offline · Sample movie"
              : entry.kind === "path"
                ? "Available offline · Original file required"
                : entry.cached
                  ? "Available offline · Browser storage"
                  : "Preparing offline copy…");
}

export function watch(entry, file) {
  current = entry;
  lastCaption = entry && records.has(entry.id) ? entry.caption : undefined;
  lastWrite = 0;
  failed = "";
  captured = !!entry?.thumb;
  availability(current);
  if (!entry) return;
  entry.updated = Date.now();
  records.set(entry.id, entry);
  if (file && !entry.cached) {
    temporary.set(entry.id, file);
    if (db) {
      write("files", entry.id, file)
        .then(() => {
          temporary.delete(entry.id);
          const latest = records.get(entry.id);
          if (!latest) return;
          latest.cached = true;
          persist(latest);
          availability(latest);
          if (!$("homePage").hidden) renderLibrary();
        })
        .catch(() => {
          if (current?.id !== entry.id) return;
          failed = hosted ? "Offline copy unavailable · Check browser storage." :
            "Offline copy unavailable · Check browser storage or paste the full path.";
          availability(current);
        });
    }
  }
  checkpoint();
}

export function persist(entry) {
  if (!db) return Promise.resolve();
  const { caption, saving, ...metadata } = entry;
  return write("movies", entry.id, metadata).catch(() => {
    if (current === entry) {
      failed = "Cannot save history. Check available browser storage.";
      availability(entry);
    }
  });
}

function capture() {
  if (!current || current.sample || !video.videoWidth || video.readyState < 2)
    return;
  const canvas = document.createElement("canvas");
  canvas.width = 540;
  canvas.height = 304;
  const scale = Math.max(540 / video.videoWidth, 304 / video.videoHeight);
  const width = video.videoWidth * scale;
  const height = video.videoHeight * scale;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(video, (540 - width) / 2, (304 - height) / 2, width, height);
  current.thumb = canvas.toDataURL("image/jpeg", 0.8);
  captured = true;
}

export function checkpoint() {
  if (!current) return;
  lastWrite = Date.now();
  const state = playbackInfo();
  if (!state.duration) {
    delete state.duration;
    delete state.position;
  }
  Object.assign(current, state);
  if (db && state.caption !== lastCaption) {
    lastCaption = state.caption;
    write("captions", current.id, state.caption).catch(() => {
      failed = "Cannot save subtitles. Check available browser storage.";
      availability(current);
    });
  }
  persist(current);
}

export function stopWatching() {
  if (current) {
    capture();
    checkpoint();
  }
  watch(null);
}

video.addEventListener("loadeddata", () => {
  if (!captured) capture();
  checkpoint();
});
video.addEventListener("timeupdate", () => {
  if (current && Date.now() - lastWrite > 4000) {
    if (!current.sample && (!captured || video.currentTime > 0)) capture();
    checkpoint();
  }
});
for (const event of ["pause", "seeked", "ended"]) {
  video.addEventListener(event, checkpoint);
}
window.addEventListener("pagehide", checkpoint);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) checkpoint();
});
$("playerPage").addEventListener("click", () => {
  if (!current) return;
  const state = playbackInfo();
  if (
    current.delay !== state.delay ||
    current.visible !== state.visible ||
    current.caption !== state.caption
  )
    checkpoint();
});

export async function forget(entry) {
  if (db)
    await Promise.all(stores.map((store) => write(store, entry.id, null)));
  records.delete(entry.id);
  temporary.delete(entry.id);
  renderLibrary();
}

let expanded = false;
let offline = false;
let showSamples = false;
let list = false;
export function renderLibrary() {
  const grid = $("moviesGrid");
  grid.replaceChildren();
  grid.classList.toggle("as-list", list);
  const watched = [...records.values()].sort((a, b) => b.updated - a.updated);
  const visible = watched.filter((item) => !offline || offlineReady(item));
  const recent = visible.slice(0, expanded ? visible.length : 4);
  if (!watched.length) {
    offline = showSamples = false;
    $("offlineOnly").setAttribute("aria-pressed", "false");
  }
  const history = watched.length && !showSamples;
  const items = history
    ? recent
    : samples.map((item) => records.get(item.id) || item);
  $("libraryTitle").textContent = history
    ? "Continue watching"
    : "Sample movies";
  $("library")
    .querySelector("h2 use")
    .setAttribute(
      "href",
      "/static/icons.svg#" + (history ? "history" : "clapperboard"),
    );
  $("sampleToggle").hidden = !watched.length;
  $("sampleToggle").textContent = showSamples ? "History" : "Samples";
  $("offlineOnly").hidden = !history;
  $("expandHistory").hidden = !history || visible.length <= 4;
  $("noOffline").hidden = !!items.length;
  $("expandHistory").textContent = expanded
    ? "Show fewer"
    : "View all (" + visible.length + ")";
  for (const item of items) {
    const node = $("tile").content.cloneNode(true);
    const link = node.querySelector("a");
    link.dataset.route = "";
    link.href = "/player?id=" + encodeURIComponent(item.id);
    link.querySelector("img").src = item.thumb || "/static/sunset.webp";
    link.querySelector("h3").textContent = item.title;
    link.querySelector(".runtime").textContent = item.duration
      ? clock(item.duration)
      : "Play";
    const progress = link.querySelector("progress");
    progress.hidden = !item.position || !item.duration;
    progress.value = item.position / item.duration || 0;
    const saved = offlineReady(item);
    const type = item.sample ? "Sample" : item.link ? "Stremio" : "Local file";
    const detail =
      item.position && item.duration
        ? clock(item.duration - item.position) + " left"
        : type;
    link.querySelector("small").textContent =
      (saved ? "Offline" : item.link ? "Stream" : "Reopen file") +
      " · " +
      detail;
    if (!saved)
      link
        .querySelector(".caption use")
        .setAttribute("href", "/static/icons.svg#radio");
    const button = node.querySelector("button");
    button.hidden = !records.has(item.id);
    button.setAttribute("aria-label", "Remove " + item.title + " from history");
    button.onclick = () => {
      $("forget").showModal();
      $("confirmRemoval").onclick = () => {
        $("forget").close();
        grid.dispatchEvent(new CustomEvent("forget", { detail: item }));
      };
    };
    grid.append(node);
  }
}

$("sampleToggle").onclick = () => {
  showSamples = !showSamples;
  renderLibrary();
};
$("offlineOnly").onclick = () => {
  offline = !offline;
  $("offlineOnly").setAttribute("aria-pressed", offline);
  renderLibrary();
};
$("expandHistory").onclick = () => {
  expanded = !expanded;
  renderLibrary();
};
$("gridView").onclick = $("listView").onclick = (event) => {
  list = event.currentTarget === $("listView");
  $("listView").setAttribute("aria-pressed", list);
  $("gridView").setAttribute("aria-pressed", !list);
  renderLibrary();
};
