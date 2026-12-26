// Local subtitle files and subtitle downloads are decoded in the browser.
const maxBytes = 4 * 1024 * 1024;

function decode(buffer) {
  const bytes = new Uint8Array(buffer);
  if (bytes.length > maxBytes) throw Error("Choose a subtitle under 4 MB.");
  if (bytes[0] === 255 && bytes[1] === 254) return new TextDecoder("utf-16le").decode(bytes);
  if (bytes[0] === 254 && bytes[1] === 255) return new TextDecoder("utf-16be").decode(bytes);
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1252").decode(bytes);
  }
}

function seconds(value) {
  if (!/^(?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3}$/.test(value)) return NaN;
  return value.replace(",", ".").split(":").reduce((sum, part) => sum * 60 + Number(part), 0);
}

function stamp(ms) {
  const pair = (n) => String(n).padStart(2, "0");
  return pair(Math.floor(ms / 3600000)) + ":" + pair(Math.floor(ms / 60000) % 60) +
    ":" + pair(Math.floor(ms / 1000) % 60) + "," + String(ms % 1000).padStart(3, "0");
}

export function toSrt(cues, delayMs = 0) {
  const blocks = [];
  for (const [start, end, words] of cues) {
    if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
    const inTime = Math.max(0, Math.round(start * 1000) + delayMs);
    const outTime = Math.round(end * 1000) + delayMs;
    if (outTime <= inTime) continue;
    blocks.push([blocks.length + 1, stamp(inTime) + " --> " + stamp(outTime), words, ""].join("\n"));
  }
  return blocks.join("\n");
}

function timedBlocks(text) {
  const cues = [];
  for (const block of text.split(/\n[ \t]*\n/)) {
    const lines = block.trim().split("\n");
    if (/^(NOTE(?:\s|$)|STYLE$|REGION$)/.test(lines[0])) continue;
    const timing = lines[0].includes("-->") ? 0 : 1;
    const times = /^(\S+)\s*-->\s*(\S+)/.exec(lines[timing] || "");
    if (!times) continue;
    const words = lines.slice(timing + 1).join("\n").replace(/<[^>\n]+>/g, "")
      .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&nbsp;/g, " ").replace(/&amp;/g, "&");
    cues.push([seconds(times[1]), seconds(times[2]), words.trim()]);
  }
  return cues;
}

function assEvents(text) {
  const cues = [];
  let events = false;
  let fields = ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"];
  for (const line of text.split("\n")) {
    if (/^\s*\[/.test(line)) events = /^\s*\[events\]\s*$/i.test(line);
    if (!events) continue;
    if (/^Format:/i.test(line)) fields = line.slice(7).toLowerCase().split(",").map((part) => part.trim());
    if (!/^Dialogue:/i.test(line)) continue;
    const parts = line.slice(9).split(",");
    const idx = fields.indexOf("text");
    if (idx !== fields.length - 1 || parts.length < fields.length) continue;
    const words = parts.slice(idx).join(",").replace(/\{[^}]*\}/g, "")
      .replace(/\\[Nn]/g, "\n").replace(/\\h/g, " ").trim();
    cues.push([seconds(parts[fields.indexOf("start")]?.trim() || ""),
      seconds(parts[fields.indexOf("end")]?.trim() || ""), words]);
  }
  return cues;
}

export function parseSubtitle(buffer) {
  const text = decode(buffer).replace(/\r\n?/g, "\n");
  const parsed = /^\s*\[events\]/im.test(text) ? assEvents(text) : timedBlocks(text);
  const cues = parsed.filter(([start, end, words]) => Number.isFinite(start) && end > start && words);
  if (!cues.length) throw Error("No timed captions found. Choose an SRT, WebVTT, ASS or SSA file.");
  cues.sort((a, b) => a[0] - b[0]);
  return { cues, srt: toSrt(cues) };
}
