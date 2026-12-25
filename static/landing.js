import { $, hosted } from "./player.js";

const menu = $("menu");
export function toggleMenu(open) {
  menu.setAttribute("aria-expanded", open);
  document.querySelector("nav").classList.toggle("expanded", open);
}

menu.onclick = () => toggleMenu(menu.getAttribute("aria-expanded") !== "true");

function segment(group, select) {
  const buttons = document.querySelectorAll(
    '[data-choice="' + group + '"] button',
  );
  buttons.forEach((button, index) => {
    button.onclick = () => {
      buttons.forEach((item) =>
        item.setAttribute("aria-pressed", item === button),
      );
      select(index);
    };
  });
}

segment("features", (index) => {
  document.querySelectorAll('[data-panel="features"]').forEach((panel, i) => {
    panel.hidden = i !== index;
  });
});

document.querySelectorAll(".quote").forEach((card) => {
  const [english, vietnamese] = card.querySelectorAll("p");
  card.querySelector("button").onclick = () => {
    english.hidden = !english.hidden;
    vietnamese.hidden = !english.hidden;
    card.querySelector("span").textContent = english.hidden
      ? "English"
      : "Tiếng Việt";
  };
});

$("moreQuotes").onclick = () => {
  const button = $("moreQuotes");
  const open = button.getAttribute("aria-expanded") === "true";
  button.setAttribute("aria-expanded", !open);
  button.textContent = open ? "View 4 more quotes" : "Show fewer quotes";
  document.querySelectorAll(".quote").forEach((card, index) => {
    if (index >= 3) card.hidden = open;
  });
};

function chat(open) {
  $("assistant").hidden = !open;
  $("chat").setAttribute("aria-expanded", open);
  if (open) $("question").focus();
  else $("chat").focus();
}

$("chat").onclick = () => chat($("assistant").hidden);
$("dismissChat").onclick = () => chat(false);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !document.querySelector("dialog[open]")) {
    toggleMenu(false);
    if (!$("assistant").hidden) chat(false);
  }
});

const tips = [
  [
    /offline|save|history|previous|resume/i,
    hosted ? "Reopen a saved movie from Home in this browser. Keep site data to retain your videos and position." : "Open a movie from Home to resume. Keep pasted files at their original location. For streams, choose Save offline in Player and wait for confirmation before closing Stremio.",
  ],
  [
    /stream|stremio|link/i,
    hosted ? "The web player opens video files from your device. Stremio links require the desktop version." : "Start playback in Stremio, copy the local stream link and choose Stremio link on Home. Keep Stremio running during playback.",
  ],
  [
    /key|login|account|search/i,
    "Choose API key in the top bar and enter an OpenSubtitles consumer key. Your credentials last only until you refresh or close this tab.",
  ],
  [
    /delay|sync|timing|early|late/i,
    "After loading a subtitle, use + to show captions later or − to show them earlier. Each click changes timing by 0.1 seconds.",
  ],
  [
    /sub|captions|language|srt|cc\b/i,
    "In Player, load a local subtitle file or select a language and search with an OpenSubtitles key. Select a result to preview it. CC toggles captions.",
  ],
  [
    /codec|audio|sound|compatib|ffmpeg/i,
    hosted ? "Playback uses your browser’s codecs. Try an MP4 with H.264 video and AAC audio." : "Paste a file path or load a stream, then open the menu above the video and select compatibility mode.",
  ],
  [
    /play|file|movie|video|open/i,
    hosted ? "Choose Open movie on Home or drag a video file into the page." : "Choose Open movie on Home or drop your file anywhere. Use the arrow beside Open movie to paste a full path.",
  ],
];

$("ask").onsubmit = (event) => {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question) return;
  const answer =
    tips.find(([pattern]) => pattern.test(question))?.[1] ||
    (hosted ? "Ask about movies, captions, timing, API keys or offline viewing." :
    "I can help with movies, captions, timing, API keys, Stremio, or offline viewing. Choose How it works for the full guide.");
  for (const text of [question, answer]) {
    const line = document.createElement("p");
    line.textContent = text;
    $("messages").append(line);
  }
  $("question").value = "";
  $("messages").scrollTop = $("messages").scrollHeight;
};
