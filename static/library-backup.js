import { $, hosted } from "./player.js";
import { validSyncPoints } from "./subtitles.js";
import { subtitlePreferences } from "./search-options.js";

const format = "subframe-profile";
const version = 1;
const maxBytes = 8 * 1024 * 1024;
const maxMovies = 10000;
const themeKey = "subframe.theme";
const subtitleKey = "subframe.subtitlePreferences";
const appearanceKey = "subframe.captionAppearance";
const themes = ["dark", "light", "system"];
const hearingImpaired = ["include", "only", "exclude"];
const kinds = ["local", "sample", "stream"];
const idPattern = /^(?:[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}|legacy-[\da-f]{64})$/i;
const digestPattern = /^[\da-f]{64}$/;
const encoder = new TextEncoder();

function readRequest(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function preferences(theme, subtitles, appearance) {
  const languages = new Set(Array.from($("language").options, option => option.value));
  const output = {};
  if (themes.includes(theme)) output.theme = theme;
  if (languages.has(subtitles?.language)) {
    output.subtitles = {
      language: subtitles.language,
      hearingImpaired: hearingImpaired.includes(subtitles.hearingImpaired) ? subtitles.hearingImpaired : "include",
      extra: Array.isArray(subtitles.extra)
        ? [...new Set(subtitles.extra)].filter(code => code !== subtitles.language && languages.has(code)).slice(0, 4)
        : [],
    };
  }
  if (["small", "standard", "large"].includes(appearance?.size) &&
      ["standard", "high"].includes(appearance?.contrast))
    output.appearance = { size: appearance.size, contrast: appearance.contrast };
  return output;
}

function currentPreferences() {
  const theme = $("themeOptions").querySelector('[aria-pressed="true"]')?.dataset.mode;
  return preferences(theme, subtitlePreferences(), {
    size: $("captionSize").value, contrast: $("captionContrast").value,
  });
}

function safeTitle(value) {
  // A history title can be free-form. Reject path- and link-like titles as well
  // as excluding the separate path, link, name and source fields.
  if (typeof value !== "string" || value.length > 250 ||
      /[\\/\x00-\x1f\x7f]|^(?:[A-Za-z]|https?|file|magnet|stremio):/i.test(value.trim())) return "";
  return value.trim();
}

function matchSettings(match) {
  const output = {};
  const title = safeTitle(match?.title);
  if (title) output.title = title;
  const { season, episode } = match || {};
  if (Number.isInteger(season) && season >= 0 && season <= 99 &&
      Number.isInteger(episode) && episode >= 1 && episode <= 999)
    Object.assign(output, { season, episode });
  return Object.keys(output).length ? output : undefined;
}

function trackSettings(track) {
  if (typeof track?.fingerprint !== "string" || !digestPattern.test(track.fingerprint)) return;
  return {
    fingerprint: track.fingerprint,
    delay: Number.isSafeInteger(track.delay) && Math.abs(track.delay) <= Number.MAX_SAFE_INTEGER / 100 ? track.delay : 0,
    visible: track.visible !== false,
    syncPoints: validSyncPoints(track.syncPoints) ? track.syncPoints : undefined,
  };
}

function movieMetadata(item, sampleTitles) {
  const title = item.kind === "sample" ? sampleTitles.get(item.id) : safeTitle(item.title);
  const duration = Number.isFinite(item.duration) && item.duration > 0 ? item.duration : 0;
  return {
    id: item.id,
    kind: item.kind,
    title: title || (item.kind === "stream" ? "Stremio stream" : "Local movie"),
    updated: Number.isSafeInteger(item.updated) && item.updated >= 0 ? item.updated : 0,
    duration,
    position: Number.isFinite(item.position) && item.position >= 0 ? Math.min(duration, item.position) : 0,
    fileBytes: item.kind === "local" && Number.isSafeInteger(item.fileBytes) && item.fileBytes > 0 ? item.fileBytes : undefined,
    subtitleMatch: matchSettings(item.subtitleMatch),
    track: trackSettings(item.track),
  };
}

async function digest(value) {
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", encoder.encode(value)));
  return Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
}

async function captionFingerprint(caption) {
  const cues = caption?.data?.cues;
  if (!Array.isArray(cues) || !cues.length) return;
  // Bind timing to the parsed track, independently of its name and source.
  return digest(JSON.stringify(cues.map(([start, end, words]) => [start, end, words])));
}

export async function matchingBackupTrack(entry, caption) {
  const saved = entry.backupTrack;
  if (!saved) return;
  const fingerprint = await captionFingerprint(caption).catch(() => undefined);
  if (fingerprint === saved.fingerprint) return saved;
}

export function browserFileBytes(entry) {
  if (entry.fileBytes) return entry.fileBytes;
  if (entry.kind === "file") {
    try { return JSON.parse(entry.source)?.[1]; } catch {}
  }
}

async function exportMovie(record, id, caption, sampleTitles) {
  const kind = record.sample && sampleTitles.has(id) ? "sample" :
    record.kind === "stream" ? "stream" :
    ["path", "file"].includes(record.kind) ? "local" : undefined;
  if (!kind) return;
  const fingerprint = await captionFingerprint(caption);
  const track = record.backupTrack ?? (fingerprint ? {
    fingerprint, delay: record.delay, visible: record.visible, syncPoints: caption.syncPoints,
  } : undefined);
  return movieMetadata({
    id: kind === "sample" || (typeof id === "string" && idPattern.test(id)) ? id : "legacy-" + await digest(JSON.stringify(id)),
    kind,
    title: record.title,
    updated: record.updated,
    duration: record.duration,
    position: record.position,
    fileBytes: browserFileBytes(record),
    subtitleMatch: record.subtitleMatch,
    track,
  }, sampleTitles);
}

async function exportProfile(db, samples) {
  if (!db) throw Error("Enable browser storage to back up this profile.");
  const prefs = currentPreferences();
  const sampleTitles = new Map(samples.map(sample => [sample.id, sample.title]));
  const sampleCaptions = new Map(samples.map(sample => [sample.id, sample.caption]));
  const history = [];
  let after;
  for (;;) {
    // Fetch history in batches to keep thumbnails and working captions out of
    // memory once their metadata has been projected.
    const movies = db.transaction("movies").objectStore("movies");
    const range = after === undefined ? undefined : IDBKeyRange.lowerBound(after, true);
    const [keys, batch] = await Promise.all([
      readRequest(movies.getAllKeys(range, 16)),
      readRequest(movies.getAll(range, 16)),
    ]);
    if (!keys.length) break;
    const captions = db.transaction("captions").objectStore("captions");
    const records = await Promise.all(batch.map(async (record, index) => {
      const id = keys[index];
      const caption = await readRequest(captions.get(id));
      return exportMovie(record, id, caption || (record.sample && sampleCaptions.get(id)), sampleTitles);
    }));
    history.push(...records.filter(Boolean));
    if (history.length > maxMovies) throw Error("This profile exceeds the backup limit of 10,000 movies.");
    after = keys.at(-1);
  }
  history.sort((a, b) => b.updated - a.updated);
  return { format, version, preferences: prefs, history };
}

async function readProfile(file, samples) {
  if (file.size > maxBytes) throw Error("Choose a profile backup under 8 MB.");
  let data;
  try {
    data = JSON.parse(await file.text());
  } catch {
    throw Error("Choose a valid Subframe JSON backup.");
  }
  if (data?.format !== format) throw Error("Choose a Subframe profile backup.");
  if (data.version !== version) throw Error("This Subframe backup version is unsupported.");
  const sampleTitles = new Map(samples.map(sample => [sample.id, sample.title]));
  if (!Array.isArray(data.history) || data.history.length > maxMovies)
    throw Error("The backup has an invalid movie list.");
  const seen = new Set();
  const history = data.history.map(item => {
    if (!kinds.includes(item?.kind) || typeof item.id !== "string" ||
        !(item.kind === "sample" ? sampleTitles.has(item.id) : idPattern.test(item.id)) || seen.has(item.id))
      throw Error("The backup contains an invalid movie entry.");
    seen.add(item.id);
    return movieMetadata(item, sampleTitles);
  });
  return {
    format, version, history,
    preferences: preferences(data.preferences?.theme, data.preferences?.subtitles, data.preferences?.appearance),
  };
}

function importHistory(db, history) {
  if (!db) throw Error("Enable browser storage to restore this profile.");
  return new Promise((resolve, reject) => {
    const tx = db.transaction("movies", "readwrite");
    const movies = tx.objectStore("movies");
    let added = 0;
    tx.oncomplete = () => resolve(added);
    tx.onabort = () => reject(tx.error);
    for (const { kind, track, ...item } of history) {
      const request = movies.getKey(item.id);
      request.onsuccess = () => {
        if (request.result !== undefined) return;
        const entry = { ...item, kind: kind === "local" ? "file" : kind, backupTrack: track };
        if (kind === "sample") {
          entry.sample = true;
          if (!hosted) entry.offlineUpdated = entry.updated;
        }
        movies.add(entry, item.id);
        added++;
      };
    }
  });
}

export function setupLibraryBackup(getDb, samples, refresh) {
  const dialog = $("libraryBackup");
  const status = $("backupStatus");
  const review = $("backupReview");
  const contents = $("backupContents");
  const prepare = $("prepareBackup");
  const choose = $("chooseBackup");
  const input = $("backupFile");
  const download = $("downloadBackup");
  const restore = $("restoreBackup");
  let pending, selected, fileData;

  function clearReview() {
    selected = fileData = undefined;
    review.open = false;
    contents.textContent = status.textContent = "";
    review.hidden = download.hidden = restore.hidden = true;
  }

  function showReview(data, importing) {
    const json = JSON.stringify(data, null, 2) + "\n";
    const blob = new Blob([json], { type: "application/json" });
    if (blob.size > maxBytes) throw Error("This profile exceeds the 8 MB backup limit.");
    selected = data;
    fileData = blob;
    status.textContent = data.history.length + (data.history.length === 1 ? " movie" : " movies") +
      (importing ? " ready to restore. Existing history entries with the same ID will be kept." : " ready to back up.");
    contents.textContent = json;
    review.hidden = false;
    download.hidden = importing;
    restore.hidden = !importing;
  }

  async function run(action, failure) {
    if (pending) return;
    pending = true;
    prepare.disabled = choose.disabled = download.disabled = restore.disabled = true;
    try {
      await action();
    } catch (error) {
      status.textContent = error instanceof Error && !(error instanceof DOMException) ? error.message : failure;
    } finally {
      pending = false;
      prepare.disabled = choose.disabled = download.disabled = restore.disabled = false;
      if (!dialog.open) clearReview();
    }
  }

  $("openBackup").onclick = () => {
    if (!pending) clearReview();
    dialog.showModal();
  };
  dialog.addEventListener("close", () => {
    if (!pending && !dialog.open) clearReview();
  });
  prepare.onclick = () => run(async () => {
    clearReview();
    status.textContent = "Preparing profile backup…";
    showReview(await exportProfile(getDb(), samples), false);
  }, "Could not read the profile for backup.");
  choose.onclick = () => input.click();
  input.onchange = () => {
    const file = input.files[0];
    input.value = "";
    if (!file) return;
    return run(async () => {
      clearReview();
      showReview(await readProfile(file, samples), true);
    }, "Could not read the backup file.");
  };
  download.onclick = () => {
    if (!fileData) return;
    const url = URL.createObjectURL(fileData);
    const link = document.createElement("a");
    link.href = url;
    link.download = "subframe-profile-v" + version + ".json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  };
  restore.onclick = () => run(async () => {
    if (!selected) return;
    const { history, preferences: prefs } = selected;
    const added = await importHistory(getDb(), history);
    clearReview();
    let settingsApplied = true;
    try {
      if (prefs.theme) localStorage.setItem(themeKey, prefs.theme);
      if (prefs.subtitles) localStorage.setItem(subtitleKey, JSON.stringify(prefs.subtitles));
      if (prefs.appearance) localStorage.setItem(appearanceKey, JSON.stringify(prefs.appearance));
    } catch {
      settingsApplied = false;
    }
    window.dispatchEvent(new Event("subframe-profile-restored"));
    refresh();
    const existing = history.length - added;
    status.textContent = "Restored " + added + (added === 1 ? " movie." : " movies.") +
      (existing ? " Kept " + existing + (existing === 1 ? " existing movie." : " existing movies.") : "") +
      (settingsApplied ? "" : " Browser storage blocked restoring some preferences.");
  }, "Could not restore the profile. Check available browser storage.");
}
