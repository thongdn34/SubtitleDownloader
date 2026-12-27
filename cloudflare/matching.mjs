// Filename hints and result ranking mirrored by subtitle_matching.py.
const extension = /\.(?:mp4|mkv|avi|mov|wmv|webm|m4v|srt|vtt|ass|ssa|sub)$/i;
const releaseTag = /\b(?:(?:2160|1080|720|480)p?|4k|web[- ]?(?:dl|rip)|blu[- ]?ray|brrip|hdrip|hdtv|dvdrip|remux|imax|hevc|[xh]26[45]|aac|ddp[0-9.]*|dts)\b/i;
const episodeMarker = /\b(?:s(?:eason\s*)?([0-9]{1,2})\s*e(?:pisode\s*)?([0-9]{1,3})|([0-9]{1,2})x([0-9]{1,3}))\b/i;
const specialMarker = /\s+(?:specials?|ova)\s*([0-9]{1,3})\b/i;
const releaseYear = /(?:\s+|\s*[\[(])((?:18|19|20)[0-9]{2})[)\]]*$/;
const titleConnector = /\b(?:after|before|from|in|of|since|to|until|year)$/i;
const generic = /^(?:untitled(?: ?[0-9]+)?|(?:clip|file|recording|sample|video|vid|img) ?[0-9]+(?: [0-9]+)*|movie 0[0-9]+|0[0-9]+|[0-9]{5,})$/;

function stem(name) {
  return name.split(/[/\\]/).at(-1).replace(extension, "");
}

function normalized(name) {
  if (typeof name !== "string") return "";
  return name.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "")
    .replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

export function titleParams(name) {
  let text = stem(name).replace(/[._]+/g, " ").replace(/\s+/g, " ").trim();
  text = text.replace(/^\[[^\[\]]+\]\s*(?=[^\s[0-9])/, "");
  const tag = releaseTag.exec(text);
  if (tag) text = text.slice(0, tag.index).replace(/[ ([.\-]+$/g, "");
  const episode = episodeMarker.exec(text);
  const special = episode ? null : specialMarker.exec(text);
  let title = text.slice(0, (episode || special)?.index ?? text.length)
    .replace(/^[ -]+|[ ([.\-]+$/g, "").replace(/\s+BR$/i, "");
  const params = {};
  const year = releaseYear.exec(title);
  if (year && Number(year[1]) >= 1888 && Number(year[1]) <= new Date().getFullYear() + 1 &&
      (/^[([]/.test(year[0].trimStart()) || !titleConnector.test(title.slice(0, year.index)))) {
    title = title.slice(0, year.index);
    params.year = Number(year[1]);
  }
  params.query = title.replace(/^[ ([.\-)\]]+|[ ([.\-)\]]+$/g, "");
  if (episode) {
    const season = Number(episode[1] ?? episode[3]);
    const number = Number(episode[2] ?? episode[4]);
    if (number > 0) Object.assign(params, { season_number: season, episode_number: number });
  } else if (Number(special?.[1]) > 0) {
    Object.assign(params, { season_number: 0, episode_number: Number(special[1]) });
  }
  return params;
}

export function ambiguousTitle(title) {
  const text = normalized(title);
  return !text || generic.test(text) || releaseTag.exec(text)?.[0] === text;
}

function integer(value) {
  if (typeof value === "string" && /^[0-9]{1,16}$/.test(value)) value = Number(value);
  return Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function quality(attrs, downloads) {
  const raw = attrs.ratings;
  const rating = typeof raw === "number" || typeof raw === "string" ? Number(raw) : 0;
  return (attrs.moviehash_match ? 1000 : 0) + (attrs.trusted ? 100 : 0) +
    Math.min(50, Math.floor(downloads / 100)) + (rating >= 0 && rating <= 10 ? Math.trunc(rating) : 0) +
    (attrs.hearing_impaired === false ? 10 : 0);
}

function evidence(attrs, candidate, query, title, release) {
  const feature = attrs.feature_details ?? {};
  const label = attrs.release || candidate.file_name;
  const parsed = typeof label === "string" ? titleParams(label) : {};
  // A film title or series title match can come from catalog data or the release label.
  const titleMatch = !!title && [feature.parent_title, feature.title, feature.movie_name, parsed.query]
    .some(name => title === normalized(name));
  const actualSeason = integer(feature.season_number) ?? parsed.season_number;
  const actualEpisode = integer(feature.episode_number) || parsed.episode_number;
  const season = query.season_number;
  const episode = query.episode_number;
  const episodeMatch = episode !== undefined && actualSeason === season && actualEpisode === episode;
  const episodeMismatch = episode !== undefined &&
    ((actualSeason !== undefined && actualSeason !== season) ||
      (actualEpisode !== undefined && actualEpisode !== episode));
  const year = episode === undefined ? query.year : undefined;
  const actualYear = integer(feature.year) || parsed.year;
  const yearMatch = year !== undefined && actualYear === year;
  const yearMismatch = year !== undefined && actualYear !== undefined && actualYear !== year;
  const releaseMatch = !!release && [attrs.release, candidate.file_name]
    .some(name => typeof name === "string" && release === normalized(stem(name)));
  const hashMatch = !!attrs.moviehash_match;
  const reasons = [
    [hashMatch, "hash"], [episodeMatch, "episode"], [titleMatch, "title"],
    [yearMatch, "year"], [releaseMatch, "release"],
    [episodeMismatch, "different_episode"], [yearMismatch, "different_year"],
  ].filter(([flag]) => flag).map(([, reason]) => reason);
  const rank = 32 * hashMatch + 16 * !(episodeMismatch || yearMismatch) + 8 * episodeMatch +
    4 * titleMatch + 2 * yearMatch + Number(releaseMatch);
  return { rank, reasons };
}

export function rankedFiles(items, query, name) {
  const title = normalized(query.query);
  let release = normalized(stem(name));
  if (release === title || !title) release = "";
  const rows = [];
  for (const item of Array.isArray(items) ? items : []) {
    const attrs = item?.attributes;
    if (!Array.isArray(attrs?.files)) continue;
    const downloads = integer(attrs.download_count) || 0;
    const popularity = quality(attrs, downloads);
    for (const candidate of attrs.files) {
      const id = integer(candidate?.file_id);
      if (!id) continue;
      const { rank, reasons } = evidence(attrs, candidate, query, title, release);
      rows.push({
        id, name: candidate.file_name || attrs.release || "Subtitle " + id,
        language: attrs.language, downloads, uploader: attrs.uploader?.name,
        match: !!attrs.moviehash_match, trusted: !!attrs.trusted, hi: !!attrs.hearing_impaired,
        date: attrs.upload_date || "",
        matchScore: rank * 2048 + popularity, // One evidence tier outweighs quality.
        matchReasons: reasons,
      });
    }
  }
  const files = new Map();
  for (const row of rows.sort((a, b) => b.matchScore - a.matchScore)) {
    if (!files.has(row.id)) files.set(row.id, row);
  }
  return [...files.values()];
}
