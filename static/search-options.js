import { $ } from "./player.js";

const storageKey = "subframe.subtitlePreferences";
const options = $("searchOptions");
const language = $("language");
const hearingImpaired = $("hearingImpaired");
const addLanguage = $("addLanguage");
const languageNames = new Map([...language.options].map(option => [option.value, option.text]));
const extraLimit = 4;
let extra = [];

export function languageLabel(code) {
  return languageNames.get(code) || (typeof code === "string" ? code : "");
}

for (const [code, name] of languageNames) addLanguage.add(new Option(name, code));

function loadPreferences() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey));
    if (languageNames.has(saved?.language)) language.value = saved.language;
    if (["include", "only", "exclude"].includes(saved?.hearingImpaired)) hearingImpaired.value = saved.hearingImpaired;
    if (Array.isArray(saved?.extra)) {
      extra = [...new Set(saved.extra)].filter(code => languageNames.has(code) && code !== language.value).slice(0, extraLimit);
    }
  } catch {}
  drawLanguages();
}

export function subtitlePreferences() {
  return { language: language.value, hearingImpaired: hearingImpaired.value, extra };
}

function changed(kind) {
  options.dispatchEvent(new CustomEvent("settingschange", { detail: kind }));
}

function drawLanguages() {
  addLanguage.value = "";
  addLanguage.disabled = extra.length >= extraLimit;
  for (const option of addLanguage.options)
    option.disabled = option.value === language.value || extra.includes(option.value);
  $("extraLanguages").replaceChildren(...extra.map(code => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = languageNames.get(code) + " ×";
    button.setAttribute("aria-label", "Remove " + languageNames.get(code) + " from additional languages");
    button.onclick = () => {
      extra = extra.filter(value => value !== code);
      savePreferences();
      addLanguage.focus();
    };
    return button;
  }));
}

function savePreferences() {
  try {
    localStorage.setItem(storageKey, JSON.stringify(subtitlePreferences()));
  } catch {}
  drawLanguages();
  changed("preferences");
}

language.onchange = () => {
  extra = extra.filter(code => code !== language.value);
  savePreferences();
};
hearingImpaired.onchange = savePreferences;
addLanguage.onchange = () => {
  if (!addLanguage.value || extra.length >= extraLimit) return;
  extra.push(addLanguage.value);
  savePreferences();
};
loadPreferences();
window.addEventListener("subframe-profile-restored", () => {
  loadPreferences();
  changed("preferences");
});

const fields = [$("matchTitle"), $("matchSeason"), $("matchEpisode")];
const [titleInput, seasonInput, episodeInput] = fields;

function showReset() {
  $("resetMatch").hidden = fields.every(input => !input.value);
}

export function putMatch(entry) {
  const match = entry?.subtitleMatch;
  $("matchFields").disabled = !entry;
  titleInput.value = match?.title ?? "";
  seasonInput.value = match?.season ?? "";
  episodeInput.value = match?.episode ?? "";
  showReset();
}

export function readMatch() {
  const match = {};
  const title = $("matchTitleField").hidden ? "" : titleInput.value.trim();
  if (title) {
    if (title.includes("://") || /[\x00-\x1f\x7f]/.test(title)) throw Error("Enter a valid title for subtitle search.");
    match.title = title;
  }
  const season = seasonInput.value.trim();
  const episode = episodeInput.value.trim();
  if (season || episode) {
    if (!/^\d{1,2}$/.test(season) || !/^\d{1,3}$/.test(episode) || Number(episode) < 1)
      throw Error("Enter a season from 0 to 99 and an episode from 1 to 999.");
    Object.assign(match, { season: Number(season), episode: Number(episode) });
  }
  return match;
}

export function searchOptions() {
  const match = readMatch();
  const params = { language: language.value };
  if (extra.length) params.languages = [language.value, ...extra];
  if (hearingImpaired.value !== "include") params.hearingImpaired = hearingImpaired.value;
  if (Object.keys(match).length) params.match = match;
  return params;
}

for (const input of fields) input.oninput = () => {
  showReset();
  changed("match");
};
$("resetMatch").onclick = () => {
  for (const input of fields) input.value = "";
  ($("matchTitleField").hidden ? seasonInput : titleInput).focus();
  showReset();
  changed("match");
};
