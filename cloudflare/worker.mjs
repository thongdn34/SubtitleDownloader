import languages from "../languages.json" with { type: "json" };
import { ambiguousTitle, rankedFiles, titleParams } from "./matching.mjs";

const apiBase = "https://api.opensubtitles.com/api/v1/";
const vipHost = "vip-api.opensubtitles.com";
const userAgent = "WindowsSubtitleDownloader v1.0";
const maxSubtitle = 4 * 1024 * 1024;
const maxApiJson = 1024 * 1024;
const redirects = new Set([301, 302, 303, 307, 308]);
const responseHeaders = { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" };
const searchCache = new Map();
const searchCacheEntries = 128;
const searchCacheBytes = 32 * 1024;
const searchCacheTtl = 60;
const latencyLimits = [50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000];
let cacheSecret;
const encoder = new TextEncoder();

class Problem extends Error {
  constructor(message, status = 400, { code, retryAfter } = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

function latencyBucket(ms) {
  const limit = latencyLimits.find(limit => ms <= limit);
  return limit ? `le_${limit}ms` : "gt_25000ms";
}

async function observeRequest(metrics, operation) {
  metrics.providerRequests++;
  const started = Date.now();
  try {
    return await operation();
  } catch (error) {
    if (error instanceof Problem && error.code === "provider_quota") metrics.providerQuotaErrors++;
    throw error;
  } finally {
    const bucket = latencyBucket(Date.now() - started);
    metrics.providerLatencyBuckets[bucket] = (metrics.providerLatencyBuckets[bucket] ?? 0) + 1;
  }
}

function retrySeconds(value) {
  const text = value?.trim();
  let seconds;
  if (/^[0-9]{1,5}$/.test(text)) {
    seconds = Number(text);
  } else if (/^[A-Z][a-z]{2}, [0-9]{2} [A-Z][a-z]{2} [0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2} GMT$/.test(text)) {
    const when = new Date(text);
    if (when.toUTCString() === text) seconds = Math.ceil((when.getTime() - Date.now()) / 1000);
  }
  return seconds > 0 && seconds <= 86400 ? seconds : undefined;
}

function checkBackoff(response, apiResponse = false) {
  if (response.status === 429 || (apiResponse && response.status === 406)) {
    throw new Problem("OpenSubtitles quota reached.", 429, {
      code: "provider_quota", retryAfter: retrySeconds(response.headers.get("Retry-After")),
    });
  }
  if (response.status === 503) {
    throw new Problem("OpenSubtitles is temporarily unavailable.", 502, {
      code: "provider_unavailable", retryAfter: retrySeconds(response.headers.get("Retry-After")),
    });
  }
}

function searchCacheLifetime(headers) {
  const control = headers.get("Cache-Control") ?? "";
  if (/["\\]/.test(control)) return 0;
  const directives = control.toLowerCase().split(",").map(value => value.trim());
  const names = directives.map(value => value.split("=")[0].trim());
  if (!directives.includes("public") || ["no-store", "no-cache", "private"].some(name => names.includes(name)) ||
      headers.has("Set-Cookie") || /no-cache/i.test(headers.get("Pragma") ?? "") ||
      (headers.get("Vary") ?? "").split(",").some(name =>
        !["", "api-key", "authorization", "user-agent", "accept"].includes(name.trim().toLowerCase()))) return 0;
  const ages = directives.filter((_, i) => names[i] === "max-age");
  if (ages.length !== 1 || !/^max-age=[0-9]{1,9}$/.test(ages[0])) return 0;
  let lifetime = Number(ages[0].split("=")[1]);
  const sharedAges = directives.filter((_, i) => names[i] === "s-maxage");
  if (sharedAges.length) {
    if (sharedAges.length !== 1 || !/^s-maxage=[0-9]{1,9}$/.test(sharedAges[0])) return 0;
    lifetime = Math.min(lifetime, Number(sharedAges[0].split("=")[1]));
  }
  const age = (headers.get("Age") ?? "0").trim();
  return /^[0-9]{1,9}$/.test(age) ? Math.min(searchCacheTtl, lifetime - Number(age)) : 0;
}

function projectFields(source, names, secrets) {
  const fields = {};
  for (const field of names.split(" ")) {
    if (!Object.hasOwn(source, field)) continue;
    const value = source[field];
    if (value !== null && !["string", "number", "boolean"].includes(typeof value))
      throw new TypeError("Unexpected metadata type");
    if (typeof value === "string" && (value.length > 512 || value.includes("//") ||
        secrets.some(secret => secret && value.includes(secret))))
      throw new TypeError("Unexpected metadata text");
    fields[field] = value;
  }
  return fields;
}

function cacheableMetadata(result, secrets) {
  // Only keep fields read by the ranker. Never keep nested provider objects wholesale.
  if (Object.keys(result).some(key => !["data", "total_pages", "page", "per_page", "total_count"].includes(key)))
    return;
  const pages = Object.hasOwn(result, "total_pages") ? result.total_pages : 1;
  if (!Number.isSafeInteger(pages) || pages < 0 || !Array.isArray(result.data)) return;
  try {
    const data = result.data.map(({ attributes: attrs }) => {
      const metadata = projectFields(attrs,
        "language release download_count ratings moviehash_match trusted hearing_impaired upload_date", secrets);
      metadata.files = attrs.files.map(file => projectFields(file, "file_id file_name", secrets));
      for (const [name, fields] of [["feature_details", "parent_title title movie_name year season_number episode_number"],
                                    ["uploader", "name"]]) {
        if (attrs[name] && typeof attrs[name] === "object") metadata[name] = projectFields(attrs[name], fields, secrets);
      }
      return { attributes: metadata };
    });
    const projected = JSON.stringify({ data, total_pages: pages });
    if (encoder.encode(projected).length <= searchCacheBytes) return projected;
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
  }
}

async function searchCacheKey(url, key, token) {
  // Keep the scope opaque and specific to this isolate, credential set and tier.
  cacheSecret ??= crypto.subtle.generateKey({ name: "HMAC", hash: "SHA-256", length: 256 }, false, ["sign"]);
  const scope = encoder.encode(JSON.stringify([url.href, key, token || ""]));
  const digest = await crypto.subtle.sign("HMAC", await cacheSecret, scope);
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
}

function cachedSearch(key) {
  const entry = searchCache.get(key);
  searchCache.delete(key);
  if (entry?.expires > Date.now()) {
    searchCache.set(key, entry);
    return JSON.parse(entry.metadata);
  }
}

function rememberSearch(key, started, headers, result, secrets) {
  const lifetime = searchCacheLifetime(headers);
  if (lifetime <= 0) return;
  const expires = started + lifetime * 1000;
  const metadata = cacheableMetadata(result, secrets);
  if (!metadata || expires <= Date.now()) return;
  searchCache.delete(key);
  searchCache.set(key, { expires, metadata });
  if (searchCache.size > searchCacheEntries) searchCache.delete(searchCache.keys().next().value);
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

async function providerFetch(url, init, metrics, apiResponse) {
  return observeRequest(metrics, async () => {
    const response = await fetch(url, { ...init, redirect: "manual", cache: "no-store" });
    if (!response.ok) {
      await response.body?.cancel();
      checkBackoff(response, apiResponse);
      return { response };
    }
    const bytes = apiResponse
      ? await readLimited(response, maxApiJson, new Problem("OpenSubtitles returned too much data.", 502, { code: "provider_unavailable" }))
      : await readLimited(response, maxSubtitle);
    return { response, bytes };
  });
}

async function api(endpoint, auth, signal, metrics, { params, payload } = {}) {
  const url = new URL(endpoint, apiBase);
  const headers = { "Api-Key": auth.key, "User-Agent": userAgent, Accept: "application/json" };
  const token = endpoint !== "login" ? auth.token : undefined;
  if (token) {
    headers.Authorization = "Bearer " + token;
    if (auth.apiHost === vipHost) url.hostname = vipHost;
  }
  if (params) {
    url.search = new URLSearchParams(params);
    url.searchParams.sort();
  }
  if (payload) headers["Content-Type"] = "application/json";
  const cacheKey = endpoint === "subtitles" && !payload ? await searchCacheKey(url, auth.key, token) : undefined;
  const cached = cacheKey && cachedSearch(cacheKey);
  if (cached) {
    metrics.cacheHits++;
    return cached;
  }
  for (let attempt = 0; attempt < 4; attempt++) {
    const started = Date.now();
    const { response, bytes } = await providerFetch(url, {
      method: payload ? "POST" : "GET", headers, body: JSON.stringify(payload), signal,
    }, metrics, true);
    if (endpoint === "subtitles" && redirects.has(response.status)) {
      const location = response.headers.get("Location");
      if (!location) throw new Problem("Missing OpenSubtitles search redirect.", 502, { code: "provider_unavailable" });
      const target = new URL(location, url);
      if (target.origin !== url.origin || target.pathname !== url.pathname || target.username || target.password)
        throw new Problem("Unexpected OpenSubtitles redirect.", 502, { code: "provider_unavailable" });
      url.search = target.search;
      continue;
    }
    if ([401, 403].includes(response.status)) {
      const code = endpoint === "login" ? "invalid_login" : token ? "auth_required" : "invalid_key";
      throw new Problem("OpenSubtitles rejected your credentials.", 401, { code });
    }
    if (params?.moviehash && [400, 404, 422].includes(response.status)) return { data: [] };
    if (response.status !== 200)
      throw new Problem("OpenSubtitles returned HTTP " + response.status + ".", 502, { code: "provider_unavailable" });
    const result = JSON.parse(new TextDecoder().decode(bytes));
    if (!result || typeof result !== "object" || Array.isArray(result))
      throw new Problem("Unexpected response from OpenSubtitles.", 502, { code: "provider_unavailable" });
    if (cacheKey && attempt === 0) rememberSearch(cacheKey, started, response.headers, result, [auth.key, token]);
    return result;
  }
  throw new Problem("Too many OpenSubtitles redirects.", 502, { code: "provider_unavailable" });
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

async function search(data, signal, metrics) {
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
  const details = { ...titleParams(name), ...override };
  const manualTitle = Object.hasOwn(override, "query");
  if (manualTitle) delete details.year;
  if (!manualTitle && ambiguousTitle(details.query)) details.query = "";
  const release = manualTitle ? "" : name;
  const params = { languages: [...new Set(selected)].sort().join(",") };
  if (hearingImpaired !== "include") params.hearing_impaired = hearingImpaired;
  if (page > 1) params.page = page;
  if (hash && !Object.keys(override).length && data.method !== "title") {
    const result = await api("subtitles", data, signal, metrics, { params: { ...params, moviehash: hash } });
    const files = rankedFiles(result.data, details, release);
    if (files.length || page > 1) return { files, method: "hash", more: Number.isInteger(result.total_pages) && page < result.total_pages };
  }
  if (!details.query)
    return { files: [], method: "title", more: false, needsTitle: true };
  // Keep the broader provider search so alternate catalog years remain available.
  const { year, ...title } = details;
  title.query = title.query.toLowerCase();
  const result = await api("subtitles", data, signal, metrics, { params: { ...params, ...title } });
  return { files: rankedFiles(result.data, details, release), method: "title", more: Number.isInteger(result.total_pages) && page < result.total_pages };
}

async function download(data, signal, metrics) {
  if (!Number.isSafeInteger(data.id) || data.id < 1) throw new Problem("Invalid subtitle file.");
  const { link } = await api("download", data, signal, metrics, { payload: { file_id: data.id, sub_format: "srt" } });
  let url = new URL(link);
  for (let attempt = 0; attempt < 4; attempt++) {
    if (url.protocol !== "https:" || url.port || url.username || url.password ||
        !/(^|\.)opensubtitles\.(com|org)$/.test(url.hostname))
      throw new Problem("Invalid subtitle download link.", 502, { code: "provider_unavailable" });
    const { response, bytes } = await providerFetch(url, { headers: { "User-Agent": userAgent }, signal }, metrics, false);
    if (redirects.has(response.status)) {
      const location = response.headers.get("Location");
      if (!location) break;
      url = new URL(location, url);
      continue;
    }
    if (response.status !== 200) break;
    return new Response(bytes, {
      headers: { ...responseHeaders, "Content-Type": "application/octet-stream" },
    });
  }
  throw new Problem("The subtitle file could not be downloaded.", 502, { code: "provider_unavailable" });
}

async function login(data, signal, metrics) {
  if (typeof data.username !== "string" || !data.username || typeof data.password !== "string" || !data.password)
    throw new Problem("Enter your username and password.");
  const { token, base_url } = await api("login", data, signal, metrics, { payload: { username: data.username, password: data.password } });
  if (typeof token !== "string" || !/^[!-~]{1,8192}$/.test(token))
    throw new Problem("OpenSubtitles did not return a valid login token.", 401, { code: "invalid_login" });
  return { token, apiHost: base_url === vipHost ? vipHost : undefined };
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
    let status = 200, outcome = "ok";
    const metrics = { providerRequests: 0, providerQuotaErrors: 0, providerLatencyBuckets: {}, cacheHits: 0 };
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
      const result = await handler(data, upstreamSignal, metrics);
      if (handler === search) outcome = result.needsTitle ? "needs_title" : result.files.length ? "match" : "no_match";
      return result instanceof Response ? result : Response.json(result, { headers: responseHeaders });
    } catch (error) {
      const problem = error instanceof Problem ? error : upstreamSignal?.aborted
        ? new Problem("OpenSubtitles took too long to respond. Try again later.", 504, { code: "provider_timeout" })
        : new Problem("Could not reach OpenSubtitles. Try again later.", 502, { code: "provider_unavailable" });
      status = problem.status;
      outcome = problem.code ?? "request_error";
      const headers = new Headers(responseHeaders);
      if (problem.retryAfter) headers.set("Retry-After", String(problem.retryAfter));
      return Response.json({ error: problem.message, code: problem.code }, { status, headers });
    } finally {
      if (path) console.info({
        event: "subtitle_api", path, status, outcome, durationBucket: latencyBucket(Date.now() - started), ...metrics,
      });
    }
  },
};
