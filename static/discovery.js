import { $ } from "./player.js";

const linkOrigin = "https://link.stremio.com";
const catalogOrigin = "https://v3-cinemeta.strem.io";
const types = ["movie", "series"];
const signedOut = $("stremioStatus").textContent.trim();
let signedIn = false;
let pending;

async function json(url, signal, options) {
  const response = await fetch(url, {
    ...options,
    credentials: "omit",
    signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
  });
  if (!response.ok) throw Error("Stremio request failed.");
  return response.json();
}

function reset(message = signedOut) {
  pending?.abort();
  pending = undefined;
  signedIn = false;
  $("stremioGate").hidden = false;
  $("stremioStatus").textContent = message;
  $("stremioConnect").hidden = false;
  $("stremioApprove").hidden = true;
  $("stremioApprove").removeAttribute("href");
  $("stremioCancel").hidden = true;
  $("stremioSignOut").hidden = true;
  $("stremioRetry").hidden = true;
  for (const type of types) {
    const shelf = $("stremio-" + type);
    shelf.hidden = true;
    shelf.querySelector(".movies-grid").replaceChildren();
  }
}

async function linkAccount() {
  const { signal } = (pending = new AbortController());
  const noRedirect = { redirect: "error", cache: "no-store" };
  $("stremioConnect").hidden = true;
  $("stremioCancel").hidden = false;
  $("stremioStatus").textContent = "Preparing Stremio sign-in…";
  try {
    const { result } = await json(linkOrigin + "/api/v2/create?type=Create", signal, noRedirect);
    const code = result?.code;
    if (typeof code !== "string" || !/^[a-z0-9]{4,32}$/i.test(code)) {
      throw Error("Stremio did not provide a sign-in link.");
    }
    if (signal.aborted) return;
    const approve = $("stremioApprove");
    approve.href = linkOrigin + "/" + code;
    approve.hidden = false;
    approve.focus();
    $("stremioStatus").textContent = "Approve this connection on Stremio. Keep this tab open.";

    // Stremio returns error 101 while a code has no approved session.
    const statusUrl = linkOrigin + "/api/v2/read?type=Read&code=" + code;
    const expires = Date.now() + 5 * 60 * 1000;
    while (Date.now() < expires) {
      await new Promise((resolve) => setTimeout(resolve, 3000));
      if (signal.aborted) return;
      const { result: session, error } = await json(statusUrl, signal, noRedirect);
      if (error?.code === 101) continue;
      if (typeof session?.authKey !== "string" || !session.authKey) {
        throw Error("Stremio did not provide a session.");
      }
      const { result: user } = await json("https://api.strem.io/api/getUser", signal, {
        ...noRedirect,
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type: "GetUser", authKey: session.authKey }),
      });
      if (signal.aborted) return;
      if (!user?._id || user._id === "000000000000000000000000" || user.anonymous) {
        reset("Stremio didn’t confirm your account. Sign in again.");
        return;
      }
      // Catalogs are public. Keep the sign-in state in this page and discard the account key.
      signedIn = true;
      approve.hidden = true;
      approve.removeAttribute("href");
      $("stremioCancel").hidden = true;
      $("stremioSignOut").hidden = false;
      loadCatalog();
      return;
    }
    reset("The Stremio sign-in link expired. Sign in again for a new link.");
  } catch {
    if (!signal.aborted) reset("Couldn’t complete Stremio sign-in. Try again.");
  }
}

async function popular(type, signal) {
  const { metas } = await json(catalogOrigin + "/catalog/" + type + "/top.json", signal);
  if (!Array.isArray(metas)) throw Error("Stremio did not return a catalog.");
  const titles = [];
  const seen = new Set();
  for (const meta of metas) {
    if (typeof meta?.id !== "string" || !/^tt\d{7,12}$/.test(meta.id) ||
        typeof meta.name !== "string" || !meta.name.trim() || seen.has(meta.id)) continue;
    seen.add(meta.id);
    titles.push(meta);
    if (titles.length === 4) break;
  }
  return titles;
}

function showTitles(type, titles) {
  const shelf = $("stremio-" + type);
  const cards = titles.map(({ id, name, releaseInfo }) => {
    const card = $("stremioTile").content.firstElementChild.cloneNode(true);
    card.querySelector("a").href = "https://web.stremio.com/#/detail/" + type + "/" + id;
    card.querySelector("h4").textContent = name.trim();
    card.querySelector("small").textContent = typeof releaseInfo === "string" ? releaseInfo : "";
    const poster = card.querySelector("img");
    poster.onerror = () => { poster.hidden = true; };
    poster.src = "https://images.metahub.space/poster/small/" + id + "/img";
    return card;
  });
  shelf.querySelector(".movies-grid").replaceChildren(...cards);
  shelf.hidden = !cards.length;
}

async function loadCatalog() {
  if (!signedIn) return;
  const { signal } = (pending = new AbortController());
  $("stremioRetry").hidden = true;
  $("stremioStatus").textContent = "Loading popular titles…";
  const results = await Promise.allSettled(types.map((type) => popular(type, signal)));
  if (signal.aborted) return;
  pending = undefined;
  results.forEach((result, index) => {
    if (result.status === "fulfilled") showTitles(types[index], result.value);
  });
  const failed = results.some((result) => result.status === "rejected");
  const hasTitles = types.some((type) => !$("stremio-" + type).hidden);
  $("stremioGate").hidden = !failed && hasTitles;
  if (failed) $("stremioStatus").textContent = "Couldn’t load the full Stremio catalog. Try again.";
  else if (!hasTitles) $("stremioStatus").textContent = "Stremio has no popular titles to show right now.";
  $("stremioRetry").hidden = !failed && hasTitles;
}

$("stremioConnect").onclick = linkAccount;
$("stremioRetry").onclick = loadCatalog;
for (const id of ["stremioCancel", "stremioSignOut"]) {
  $(id).onclick = () => {
    reset();
    $("stremioConnect").focus();
  };
}
