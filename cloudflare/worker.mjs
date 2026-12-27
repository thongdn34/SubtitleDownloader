import languages from "../languages.json" with { type: "json" };

const apiBase = "https://api.opensubtitles.com/api/v1/";
const userAgent = "WindowsSubtitleDownloader v1.0";
const maxSubtitle = 4 * 1024 * 1024;
const maxApiJson = 1024 * 1024;
const redirects = new Set([301, 302, 303, 307, 308]);
const responseHeaders = { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" };

class Problem extends Error {
  constructor(message, status = 400, { code, retryAfter } = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

async function readLimited(message, limit, tooLarge = new Problem("File or request too large.", 413)) {
  if (Number(message.headers.get("Content-Length")) > limit) {
    await message.body?.cancel();
    throw tooLarge;
  }
  if (!message.body) return new Uint8Array();
  const reader = message.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > limit) {
        await reader.cancel();
        throw tooLarge;
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  return bytes;
}

async function api(endpoint, auth, signal, { params, payload } = {}) {
  const url = new URL(endpoint, apiBase);
  const headers = { "Api-Key": auth.key, "User-Agent": userAgent, Accept: "application/json" };
  if (auth.token && endpoint !== "login") {
    headers.Authorization = "Bearer " + auth.token;
    if (auth.apiHost === "vip-api.opensubtitles.com") url.hostname = auth.apiHost;
  }
  if (params) {
    url.search = new URLSearchParams(params);
    url.searchParams.sort();
  }
  if (payload) headers["Content-Type"] = "application/json";
  for (let attempt = 0; attempt < 4; attempt++) {
    const response = await fetch(url, {
      method: payload ? "POST" : "GET", headers, body: JSON.stringify(payload),
      redirect: "manual", signal,
    });
    if (!response.ok) await response.body?.cancel();
    if (endpoint === "subtitles" && redirects.has(response.status)) {
      const location = response.headers.get("Location");
      if (!location) throw new Problem("Missing OpenSubtitles search redirect.", 502);
      const target = new URL(location, url);
      if (target.origin !== url.origin || target.pathname !== url.pathname || target.username || target.password)
        throw new Problem("Unexpected OpenSubtitles redirect.", 502);
      url.search = target.search;
      continue;
    }
    if ([401, 403].includes(response.status)) {
      const code = endpoint === "login" ? "invalid_login" : auth.token ? "auth_required" : "invalid_key";
      throw new Problem("OpenSubtitles rejected your credentials.", 401, { code });
    }
    if ([406, 429].includes(response.status)) {
      const value = response.headers.get("Retry-After");
      const seconds = /^[0-9]{1,5}$/.test(value) ? Number(value) : 0;
      throw new Problem("OpenSubtitles quota reached.", 429, {
        code: "provider_quota", retryAfter: seconds > 0 && seconds <= 86400 ? seconds : undefined,
      });
    }
    if (params?.moviehash && [400, 404, 422].includes(response.status)) return { data: [] };
    if (!response.ok) throw new Problem("OpenSubtitles returned HTTP " + response.status + ".", 502, { code: "provider_unavailable" });
    const bytes = await readLimited(response, maxApiJson, new Problem("OpenSubtitles returned too much data.", 502));
    const result = JSON.parse(new TextDecoder().decode(bytes));
    if (!result || typeof result !== "object" || Array.isArray(result))
      throw new Problem("Unexpected response from OpenSubtitles.", 502);
    return result;
  }
  throw new Problem("Too many OpenSubtitles redirects.", 502);
}

function titleParams(filename) {
  const stem = filename.replace(/\.[^.]+$/, "").replace(/[._]/g, " ").trim();
  const episode = /\bS(\d{1,2})\s*E(\d{1,3})\b/i.exec(stem);
  const year = /\b(?:19|20)\d{2}\b/.exec(stem.slice(1));
  let title = episode ? stem.slice(0, episode.index) : year ? stem.slice(0, year.index + 1) : stem;
  title = title.replace(/\b(?:(?:2160|1080|720|480)p?|4k|web[- ]?(?:dl|rip)|blu[- ]?ray|brrip|hdrip|hdtv|dvdrip|remux|hevc|[xh]26[45]|aac|ddp[\d.]*|dts)\b/gi, " ")
    .replace(/\s+/g, " ").trim().replace(/^[ ([.\-]+|[ ([.\-]+$/g, "");
  const params = { query: title || stem };
  if (episode) Object.assign(params, { season_number: Number(episode[1]), episode_number: Number(episode[2]) });
  return params;
}

function matchParams(match) {
  if (!match || typeof match !== "object" || Array.isArray(match) ||
      Object.keys(match).some(key => !["title", "season", "episode"].includes(key)))
    throw new Problem("Invalid subtitle search override.");
  const params = {};
  if (Object.hasOwn(match, "title")) {
    const title = typeof match.title === "string" ? match.title.trim() : "";
    if (!title || [...title].length > 250 || title.includes("://") || /[\x00-\x1f\x7f]/.test(title))
      throw new Problem("Enter a valid title for subtitle search.");
    params.query = title;
  }
  if (Object.hasOwn(match, "season") || Object.hasOwn(match, "episode")) {
    const { season, episode } = match;
    if (!Number.isInteger(season) || season < 0 || season > 99 ||
        !Number.isInteger(episode) || episode < 1 || episode > 999)
      throw new Problem("Enter a season from 0 to 99 and an episode from 1 to 999.");
    Object.assign(params, { season_number: season, episode_number: episode });
  }
  return params;
}

function ranked(result) {
  const score = (a) => (a.moviehash_match ? 1000 : 0) + (a.trusted ? 100 : 0) +
    Math.min(50, Math.floor((a.download_count || 0) / 100)) + Math.trunc(Number(a.ratings) || 0) +
    (a.hearing_impaired === false ? 10 : 0);
  const attrs = (result.data || []).map(item => item.attributes).filter(a => a?.files?.length);
  const files = new Map();
  for (const a of attrs.sort((a, b) => score(b) - score(a))) {
    for (const file of a.files) {
      const id = Number(file.file_id);
      if (!Number.isSafeInteger(id) || id < 1 || files.has(id)) continue;
      files.set(id, { id, name: file.file_name || a.release || "Subtitle " + id, language: a.language,
        downloads: a.download_count || 0, uploader: a.uploader?.name, match: !!a.moviehash_match,
        trusted: !!a.trusted, hi: !!a.hearing_impaired, date: a.upload_date || "" });
    }
  }
  return [...files.values()];
}

async function search(data, signal) {
  const { name, hash, languages: selected = [data.language], hearingImpaired = "include", match = {}, page = 1 } = data;
  if (typeof name !== "string" || !name.trim() || name.length > 512 ||
      (hash && (typeof hash !== "string" || !/^[a-f\d]{16}$/.test(hash))))
    throw new Problem("Choose a movie first.");
  if (!Number.isInteger(page) || page < 1 || page > 10000) throw new Problem("Invalid page.");
  if (!Array.isArray(selected) || selected.length < 1 || selected.length > 5 ||
      selected.some(code => typeof code !== "string" || !Object.hasOwn(languages, code)))
    throw new Problem("Select one to five subtitle languages.");
  if (!["include", "only", "exclude"].includes(hearingImpaired))
    throw new Problem("Invalid hearing-impaired preference.");
  const override = matchParams(match);
  const params = { languages: [...new Set(selected)].sort().join(",") };
  if (hearingImpaired !== "include") params.hearing_impaired = hearingImpaired;
  if (page > 1) params.page = page;
  if (hash && !Object.keys(override).length && data.method !== "title") {
    const result = await api("subtitles", data, signal, { params: { ...params, moviehash: hash } });
    const files = ranked(result);
    if (files.length || page > 1) return { files, method: "hash", more: page < result.total_pages };
  }
  const title = { ...titleParams(name), ...override };
  title.query = title.query.toLowerCase();
  const result = await api("subtitles", data, signal, { params: { ...params, ...title } });
  return { files: ranked(result), method: "title", more: page < result.total_pages };
}

async function download(data, signal) {
  if (!Number.isSafeInteger(data.id) || data.id < 1) throw new Problem("Invalid subtitle file.");
  const { link } = await api("download", data, signal, { payload: { file_id: data.id, sub_format: "srt" } });
  let url = new URL(link);
  for (let attempt = 0; attempt < 4; attempt++) {
    if (url.protocol !== "https:" || url.port || url.username || url.password ||
        !/(^|\.)opensubtitles\.(com|org)$/.test(url.hostname))
      throw new Problem("Invalid subtitle download link.", 502);
    const response = await fetch(url, { headers: { "User-Agent": userAgent }, redirect: "manual", signal });
    if (!response.ok) await response.body?.cancel();
    if (redirects.has(response.status)) {
      const location = response.headers.get("Location");
      if (!location) break;
      url = new URL(location, url);
      continue;
    }
    if (!response.ok) break;
    return new Response(await readLimited(response, maxSubtitle), {
      headers: { ...responseHeaders, "Content-Type": "application/octet-stream" },
    });
  }
  throw new Problem("The subtitle file could not be downloaded.", 502);
}

async function login(data, signal) {
  if (typeof data.username !== "string" || !data.username || typeof data.password !== "string" || !data.password)
    throw new Problem("Enter your username and password.");
  const { token, base_url } = await api("login", data, signal, { payload: { username: data.username, password: data.password } });
  if (!token) throw new Problem("OpenSubtitles did not return a login token.", 401, { code: "invalid_login" });
  return { token, apiHost: base_url === "vip-api.opensubtitles.com" ? base_url : undefined };
}

const routes = new Map([["/api/search", search], ["/api/login", login], ["/api/download", download]]);

async function checkRateLimit(limiter, path, request) {
  let response;
  try {
    // Pages supplies this header at ingress. Use a shared bucket if it is absent.
    response = await limiter.fetch("https://subtitle-limiter.internal" + path, {
      method: "POST",
      body: request.headers.get("CF-Connecting-IP") || "unknown",
      signal: AbortSignal.timeout(2000),
    });
  } catch {
    throw new Problem("The subtitle service is temporarily unavailable.", 503, { code: "service_unavailable" });
  }
  if (response.status === 429) throw new Problem("Too many requests. Try again in a minute.", 429, { code: "rate_limited", retryAfter: 60 });
  if (response.status !== 204) throw new Problem("The subtitle service is temporarily unavailable.", 503, { code: "service_unavailable" });
}

export default {
  async fetch(request, env) {
    const started = Date.now();
    let path, upstreamSignal;
    let status = 200;
    try {
      const url = new URL(request.url);
      const handler = routes.get(url.pathname);
      if (!handler) throw new Problem("Page not found.", 404);
      if (request.method !== "POST") throw new Problem("Use POST.", 405);
      if (request.headers.get("Origin") !== url.origin || request.headers.get("X-Subframe") !== "1")
        throw new Problem("Open this request from Subframe.", 403);
      if (request.headers.get("Content-Type")?.split(";", 1)[0].trim().toLowerCase() !== "application/json")
        throw new Problem("Expected JSON.", 415);
      path = url.pathname;
      await checkRateLimit(env?.SUBTITLE_LIMITER, path, request);
      let data;
      const bytes = await readLimited(request, 16384);
      try { data = JSON.parse(new TextDecoder().decode(bytes)); }
      catch { throw new Problem("Invalid request."); }
      if (typeof data?.key !== "string" || !/^[!-~]{1,512}$/.test(data.key))
        throw new Problem("Enter a valid OpenSubtitles API key.", 401, { code: "invalid_key" });
      if (data.token && (typeof data.token !== "string" || !/^[!-~]{1,8192}$/.test(data.token)))
        throw new Problem("Sign in to OpenSubtitles again.", 401, { code: "auth_required" });
      upstreamSignal = AbortSignal.timeout(25000);
      const result = await handler(data, upstreamSignal);
      return result instanceof Response ? result : Response.json(result, { headers: responseHeaders });
    } catch (error) {
      const problem = error instanceof Problem ? error : upstreamSignal?.aborted
        ? new Problem("OpenSubtitles took too long to respond. Try again later.", 504, { code: "provider_timeout" })
        : new Problem("Could not reach OpenSubtitles. Try again later.", 502, { code: "provider_unavailable" });
      status = problem.status;
      const headers = new Headers(responseHeaders);
      if (problem.retryAfter) headers.set("Retry-After", String(problem.retryAfter));
      return Response.json({ error: problem.message, code: problem.code }, { status, headers });
    } finally {
      if (path) console.info({ event: "subtitle_api", path, status, durationMs: Date.now() - started });
    }
  },
};
