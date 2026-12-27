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
    source: "Sample",
    data: {
      cues: [
        [0.1, duration / 2, first],
        [duration / 2, duration - 0.2, last],
      ],
    },
  },
}));

// Movie, caption and file data are read separately. History cursors only read
// enough thumbnails for the current page.
const stores = ["movies", "files", "captions"];
const pageSize = 8;
const sampleCache = "subframe-samples-v1";
let db, current, temporary, lastCaption, lastWrite, captured, failed;
const memory = new Map();
const video = $("video");

function indexed(entry) {
  const { caption, saveState, saving, offlineNotice, ...data } = entry;
  data.offlineUpdated = offlineReady(data) ? data.updated : undefined;
  return data;
}

function read(store, key, index) {
  return new Promise((resolve, reject) => {
    const table = db.transaction(store).objectStore(store);
    const request = index ? table.index(index).get(key) : table.get(key);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function transaction(names, update) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(names, "readwrite");
    tx.oncomplete = resolve;
    tx.onabort = () => reject(tx.error);
    try {
      update(tx);
    } catch (error) {
      tx.abort();
      reject(error);
    }
  });
}

export async function initLibrary() {
  try {
    db = await new Promise((resolve, reject) => {
      const request = indexedDB.open("subframe", 2);
      let blocked = false;
      request.onupgradeneeded = ({ oldVersion }) => {
        if (!oldVersion) for (const store of stores) request.result.createObjectStore(store);
        const movies = request.transaction.objectStore("movies");
        movies.createIndex("recent", ["updated", "id"]);
        movies.createIndex("offline", ["offlineUpdated", "id"]);
        movies.createIndex("source", "source");
        movies.createIndex("jobs", "job");
        if (oldVersion === 1) {
          movies.openCursor().onsuccess = ({ target }) => {
            const cursor = target.result;
            if (!cursor) return;
            const entry = cursor.value;
            if (entry.cached && entry.kind === "file") {
              try { entry.copyBytes = JSON.parse(entry.source)[1]; } catch {}
            }
            cursor.update(indexed(entry));
            cursor.continue();
          };
        }
      };
      request.onsuccess = () => {
        if (blocked) request.result.close();
        else resolve(request.result);
      };
      request.onerror = () => reject(request.error);
      request.onblocked = () => {
        blocked = true;
        reject(Error("Close other Subframe tabs to upgrade the library."));
      };
    });
    db.onversionchange = () => {
      db.close();
      db = null;
    };
  } catch {
    db = null;
  }
}

async function withCaption(entry) {
  if (db && !("caption" in entry)) entry.caption = await read("captions", entry.id);
  return entry;
}

export async function recordFor(source, title) {
  const existing = db ? await read("movies", source, "source") :
    [...memory.values()].find((entry) => entry.source === source);
  return existing ? withCaption(existing) : { id: crypto.randomUUID(), source, title };
}

async function restoreBrowserCopy(record) {
  if (!record.cached || !db) return;
  let file;
  await transaction(["movies", "files"], tx => {
    const copy = tx.objectStore("files").get(record.id);
    copy.onsuccess = () => {
      file = copy.result;
      if (file) return;
      const movies = tx.objectStore("movies");
      const lookup = movies.get(record.id);
      lookup.onsuccess = () => {
        const current = lookup.result;
        if (current?.cached) {
          Object.assign(current, { cached: false, copyBytes: 0, copyMissing: true });
          movies.put(indexed(current), record.id);
        }
        Object.assign(record, { cached: false, copyBytes: 0, copyMissing: current?.copyMissing === true });
      };
    };
  });
  return file;
}

export async function restore(id) {
  const record = db ? await read("movies", id) : memory.get(id);
  if (!record) {
    const sample = samples.find((item) => item.id === id);
    return sample && { entry: { ...sample } };
  }
  let file;
  if (record.kind === "file") {
    const saved = await restoreBrowserCopy(record);
    file = saved || (temporary?.id === id ? temporary.file : undefined);
  }
  const entry = await withCaption(record);
  if (entry.sample && !entry.caption) entry.caption = samples.find((item) => item.id === id)?.caption;
  return { entry, file };
}

export function pendingSaves() {
  if (!db) return Promise.resolve([]);
  return new Promise((resolve, reject) => {
    const request = db.transaction("movies").objectStore("movies").index("jobs").getAll();
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

export function offlineReady(entry) {
  return Boolean((entry.sample && !hosted) || entry.kind === "path" || entry.cached || entry.key);
}

export function formatSize(bytes) {
  return bytes >= 1024 ** 3 ? (bytes / 1024 ** 3).toFixed(1) + " GiB" :
    (bytes / 1024 ** 2).toFixed(bytes ? 1 : 0) + " MiB";
}

export function availability(entry) {
  if (current !== entry) return;
  $("availability").hidden = !entry;
  if (!entry) return;
  const job = entry.saveState;
  $("saveOffline").hidden = !db || (!entry.link && entry.kind !== "file") ||
    !!entry.key || !!entry.cached || !!entry.job;
  $("saveOffline").disabled = !!entry.saving;
  $("cancelOffline").hidden = !entry.job;
  $("cancelOffline").disabled = job?.state === "cancelling";
  $("checkOffline").hidden = !entry.job || job?.state !== "unavailable";
  const progress = $("offlineProgress");
  progress.hidden = job?.state !== "saving";
  if (!progress.hidden) {
    progress.max = job.total;
    progress.value = job.received;
  }
  let status;
  if (!db) status = "History unavailable · enable browser storage";
  else if (job?.state === "unavailable") status = "Could not check the save. Keep Subframe running and check again.";
  else if (job?.state === "cancelling") status = "Cancelling offline save…";
  else if (job?.state === "saving") status = "Saving offline · " + formatSize(job.received) + " of " + formatSize(job.total);
  else if (entry.job) status = "Queued for offline saving";
  else if (entry.saving) status = "Saving offline…";
  else if (entry.key) status = "Available offline · Saved stream";
  else if (entry.saveInterrupted) status = "Offline save incomplete · Start a new save";
  else if (entry.copyMissing) status = entry.link
    ? "Saved stream missing · Save a new copy"
    : "Browser copy missing · Save a new copy";
  else if (entry.link) status = "Streaming · Requires Stremio";
  else if (entry.sample) status = offlineReady(entry) ? "Available offline · Sample movie" : "Sample movie";
  else if (entry.kind === "path") status = "Available offline · Original file required";
  else if (entry.cached) status = "Available offline · Browser storage";
  else status = "Local playback · Save a browser copy for offline use";
  $("offlineStatus").textContent = entry.offlineNotice || failed || status;
}

export function watch(entry, file) {
  lastCaption = entry?.caption;
  current = entry;
  lastWrite = 0;
  failed = "";
  captured = !!entry?.thumb;
  availability(current);
  if (!entry) return;
  entry.updated = Date.now();
  if (file && !entry.cached) temporary = { id: entry.id, file };
  checkpoint();
}

function writeMovie(entry, { patch, file, caption } = {}) {
  const snapshot = indexed(entry);
  const names = ["movies"];
  if (file !== undefined) names.push("files");
  if (caption !== undefined) names.push("captions");
  return transaction(names, (tx) => {
    const movies = tx.objectStore("movies");
    const read = movies.get(entry.id);
    read.onsuccess = () => {
      const existing = read.result;
      let next;
      if (patch) next = { ...(existing || snapshot), ...patch };
      else {
        next = snapshot;
        // Playback checkpoints from another tab must preserve explicit settings and copy changes.
        if (existing) {
          for (const key of ["cached", "copyBytes", "copyMissing", "saveInterrupted", "key", "job", "subtitleMatch"]) next[key] = existing[key];
        }
      }
      movies.put(indexed(next), entry.id);
    };
    if (file !== undefined) {
      const files = tx.objectStore("files");
      if (file) files.put(file, entry.id);
      else files.delete(entry.id);
    }
    if (caption !== undefined) {
      // Commit the selected track and its sync points with delay and playback state.
      const captions = tx.objectStore("captions");
      if (caption) captions.put(caption, entry.id);
      else captions.delete(entry.id);
    }
  });
}

export async function updateOffline(entry, patch, file) {
  if (db) await writeMovie(entry, { patch, file });
  Object.assign(entry, patch);
  if (current?.id === entry.id) {
    Object.assign(current, patch);
    availability(current);
  }
}

export async function saveMatch(entry, match) {
  entry.subtitleMatch = match;
  if (db) await writeMovie(entry, { patch: { subtitleMatch: match } });
}

export async function saveBrowserCopy(entry, file) {
  if (!db) throw Error("Enable browser storage to save a copy.");
  try {
    await updateOffline(entry, { cached: true, copyBytes: file.size, copyMissing: false }, file);
  } catch (error) {
    if (error?.name === "QuotaExceededError")
      throw Error("Browser storage is full. Remove an offline copy or free disk space and try again.");
    throw Error("Could not save an offline copy. Check browser storage settings and available space.");
  }
  if (temporary?.id === entry.id) temporary = undefined;
}

function persist(entry, caption) {
  if (!db) {
    memory.set(entry.id, entry);
    if (memory.size > pageSize) memory.delete(memory.keys().next().value);
    return Promise.resolve();
  }
  return writeMovie(entry, { caption }).catch(() => {
    if (current === entry) {
      if (caption !== undefined && caption === lastCaption) lastCaption = undefined;
      failed = caption === undefined
        ? "Cannot save history. Check available browser storage."
        : "Cannot save subtitles. Check available browser storage.";
      availability(entry);
    }
  });
}

function samplePath(id) {
  return "/static/samples/" + id + ".mp4";
}

export async function loadSample(entry) {
  const path = samplePath(entry.id);
  if (!hosted) return { url: path };
  const cache = await globalThis.caches?.open(sampleCache).catch(() => null);
  const saved = await cache?.match(path);
  if (entry.cached && !saved) await updateOffline(entry, { cached: false, copyMissing: true });
  const response = saved || await fetch(path).catch(() => {
    throw Error("This sample is not available offline. Connect to the internet and open it again.");
  });
  if (!response.ok) throw Error("Could not load the sample movie.");
  const blob = await response.blob();
  let cached = !!saved;
  if (!saved && cache) {
    try {
      await cache.put(path, new Response(blob));
      cached = true;
    } catch {}
  }
  return { url: URL.createObjectURL(blob), cached };
}

export async function removeSampleCopy(entry) {
  if (!hosted) return;
  const cache = await caches.open(sampleCache);
  await cache.delete(samplePath(entry.id));
  await updateOffline(entry, { cached: false, copyMissing: false });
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
  const caption = state.caption !== lastCaption ? state.caption ?? null : undefined;
  lastCaption = state.caption;
  persist(current, caption);
}

export function stopWatching() {
  if (current) {
    if (!captured) capture();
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
    if (!captured && video.currentTime > 0) capture();
    checkpoint();
  }
});
for (const event of ["pause", "seeked", "ended", "subtitlechange"]) {
  video.addEventListener(event, checkpoint);
}
window.addEventListener("pagehide", checkpoint);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) checkpoint();
});

export async function forget(entry) {
  if (db) await transaction(stores, (tx) => {
    for (const store of stores) tx.objectStore(store).delete(entry.id);
  });
  memory.delete(entry.id);
  if (temporary?.id === entry.id) temporary = undefined;
  renderLibrary();
}

let offline = false;
let showSamples = false;
let list = false;
let pages = [null];
let nextPage;
let renderRequest = 0;

function historyPage(before) {
  if (!db) {
    const all = [...memory.values()].sort((a, b) => b.updated - a.updated);
    return Promise.resolve({ count: all.length, entries: offline ? all.filter(offlineReady) : all });
  }
  return new Promise((resolve, reject) => {
    const movies = db.transaction("movies").objectStore("movies");
    const total = movies.count();
    const index = movies.index(offline ? "offline" : "recent");
    const cursor = index.openCursor(before ? IDBKeyRange.upperBound(before, true) : null, "prev");
    const entries = [];
    let last;
    cursor.onsuccess = () => {
      const row = cursor.result;
      if (!row || entries.length === pageSize) {
        resolve({ count: total.result, entries, next: row ? last : undefined });
        return;
      }
      entries.push(row.value);
      last = row.key;
      row.continue();
    };
    cursor.onerror = total.onerror = ({ target }) => reject(target.error);
  });
}

async function sampleRows() {
  const cache = hosted && await globalThis.caches?.open(sampleCache).catch(() => null);
  return Promise.all(samples.map(async (sample) => {
    const watched = db ? await read("movies", sample.id) : memory.get(sample.id);
    const item = { ...sample, ...watched };
    if (hosted) item.cached = !!await cache?.match(samplePath(sample.id));
    return { item, watched: !!watched };
  }));
}

async function storageSummary() {
  const labels = [];
  try {
    const storage = await navigator.storage?.estimate();
    if (storage) labels.push("Browser storage · " + formatSize(storage.usage || 0));
  } catch {}
  if (!hosted) {
    try {
      const response = await fetch("/api/offline/usage");
      if (response.ok) {
        const { saved, partial, quota } = await response.json();
        labels.push("Desktop offline storage · " + formatSize(saved + partial) + " of " + formatSize(quota));
        if (partial) labels.push(formatSize(partial) + " in unfinished saves");
      }
    } catch {}
  }
  return labels.join(" · ");
}

function drawTile(item, watched) {
  const node = $("tile").content.cloneNode(true);
  const link = node.querySelector("a");
  link.dataset.route = "";
  link.href = "/player?id=" + encodeURIComponent(item.id);
  link.querySelector("img").src = item.thumb || "/static/sunset.webp";
  link.querySelector("h3").textContent = item.title;
  link.querySelector(".runtime").textContent = item.duration ? clock(item.duration) : "Play";
  const progress = link.querySelector("progress");
  progress.hidden = !item.position || !item.duration;
  progress.value = item.position / item.duration || 0;
  const saved = offlineReady(item);
  const type = item.sample ? "Sample" : item.link ? "Stremio" : "Local file";
  const detail = item.position && item.duration ? clock(item.duration - item.position) + " left" : type;
  const status = item.job ? "Saving" : saved ? "Offline" : item.link ? "Stream" : item.sample ? "Online" : "Reopen file";
  const bytes = item.key ? item.size : item.copyBytes;
  link.querySelector("small").textContent = [status, detail, bytes && formatSize(bytes)].filter(Boolean).join(" · ");
  if (!saved) link.querySelector(".caption use").setAttribute("href", "/static/icons.svg#radio");

  const grid = $("moviesGrid");
  const remove = node.querySelector(".forget-movie");
  remove.hidden = !watched;
  remove.setAttribute("aria-label", "Remove " + item.title + " from history");
  remove.onclick = () => {
    $("forget").showModal();
    $("confirmRemoval").onclick = () => {
      $("forget").close();
      grid.dispatchEvent(new CustomEvent("forget", { detail: item }));
    };
  };
  const copy = node.querySelector(".remove-copy");
  copy.hidden = !item.job && !(offline && (item.key || item.cached));
  const action = item.job ? "Cancel save for " : "Remove offline copy of ";
  copy.title = item.job ? "Cancel save" : "Remove offline copy";
  copy.setAttribute("aria-label", action + item.title);
  copy.onclick = () => grid.dispatchEvent(new CustomEvent(item.job ? "cancel-save" : "remove-copy", { detail: item }));
  return node;
}

export async function renderLibrary() {
  if ($("homePage").hidden) return;
  const request = ++renderRequest;
  let page, items;
  try {
    page = await historyPage(pages.at(-1));
    if (request !== renderRequest) return;
    if (!page.entries.length && pages.length > 1) {
      pages.pop();
      return renderLibrary();
    }
    items = page.count && !showSamples
      ? page.entries.map((item) => ({ item, watched: true }))
      : await sampleRows();
  } catch {
    page = { count: 0, entries: [] };
    items = samples.map((item) => ({ item, watched: false }));
  }
  if (request !== renderRequest || $("homePage").hidden) return;
  if (!page.count) {
    offline = showSamples = false;
    $("offlineOnly").setAttribute("aria-pressed", "false");
  }
  const history = page.count && !showSamples;
  nextPage = page.next;
  const grid = $("moviesGrid");
  grid.classList.toggle("as-list", list);
  grid.replaceChildren(...items.map(({ item, watched }) => drawTile(item, watched)));
  $("libraryTitle").textContent = history ? "Continue watching" : "Sample movies";
  $("library").querySelector("h2 use").setAttribute("href", "/static/icons.svg#" + (history ? "history" : "clapperboard"));
  $("sampleToggle").hidden = !page.count;
  $("sampleToggle").textContent = showSamples ? "History" : "Samples";
  $("offlineOnly").hidden = !history;
  $("expandHistory").hidden = !history || !nextPage;
  $("previousHistory").hidden = !history || pages.length <= 1;
  $("noOffline").hidden = !!items.length;
  $("offlineUsage").hidden = !history || !offline;
  if (history && offline) {
    const usage = await storageSummary();
    if (request === renderRequest) $("offlineUsage").textContent = usage;
  }
}

$("sampleToggle").onclick = () => {
  showSamples = !showSamples;
  pages = [null];
  renderLibrary();
};
$("offlineOnly").onclick = () => {
  offline = !offline;
  pages = [null];
  $("offlineOnly").setAttribute("aria-pressed", offline);
  renderLibrary();
};
$("expandHistory").onclick = () => {
  if (!nextPage) return;
  pages.push(nextPage);
  renderLibrary();
};
$("previousHistory").onclick = () => {
  if (pages.length > 1) pages.pop();
  renderLibrary();
};
$("gridView").onclick = $("listView").onclick = (event) => {
  list = event.currentTarget === $("listView");
  $("gridView").setAttribute("aria-pressed", !list);
  $("listView").setAttribute("aria-pressed", list);
  renderLibrary();
};
