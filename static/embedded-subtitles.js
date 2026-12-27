const formats = {
  ass: "ASS",
  ssa: "SSA",
  subrip: "SRT",
  webvtt: "WebVTT",
  mov_text: "MP4 timed text",
  text: "Text",
  hdmv_pgs_subtitle: "PGS image subtitles",
  dvd_subtitle: "VobSub image subtitles",
  dvb_subtitle: "DVB image subtitles",
  xsub: "XSUB image subtitles",
};
const languages = new Intl.DisplayNames(["en"], { type: "language" });

function trackLabel(track, position) {
  return [
    "Track " + position,
    track.language && track.language !== "und" ? languages.of(track.language) : "",
    track.title,
    track.default ? "Default" : "",
    track.forced ? "Forced" : "",
  ].filter(Boolean).join(" · ");
}

export function initEmbeddedSubtitles(post, useTrack) {
  const panel = document.getElementById("embeddedSubtitles");
  if (!panel) return () => {};
  const status = document.getElementById("embeddedStatus");
  const choose = document.getElementById("embeddedTrack");
  const controls = document.getElementById("embeddedControls");
  const load = document.getElementById("loadEmbedded");
  const paste = document.getElementById("embeddedPath");
  const firstOption = choose.options[0];
  let current, tracks, busy;

  function showStatus(message = "") {
    status.textContent = message;
    status.hidden = !message;
  }

  function updateButton() {
    load.disabled = busy || !choose.value;
  }

  paste.onclick = () => {
    const path = document.getElementById("path");
    path.focus();
    path.select();
  };

  panel.ontoggle = async () => {
    if (!panel.open || !current?.handle || tracks || busy) return;
    const movie = current;
    busy = true;
    showStatus("Checking for embedded subtitles…");
    try {
      const result = await post("embedded/tracks", { movie: movie.handle });
      if (current !== movie) return;
      tracks = result.tracks;
      if (!tracks.length) {
        showStatus("No embedded subtitle tracks found.");
        return;
      }
      tracks.forEach((track, index) => {
        const label = trackLabel(track, index + 1);
        const format = Object.hasOwn(formats, track.codec) ? formats[track.codec] : track.codec;
        const option = new Option(
          label + " · " + format + (track.supported ? "" : " (unsupported)"),
          String(track.index),
        );
        option.disabled = !track.supported;
        choose.add(option);
      });
      controls.hidden = false;
      showStatus(tracks.some((track) => track.supported)
        ? ""
        : "No supported text tracks. Use Load subtitle to open a subtitle file.");
    } catch (error) {
      if (current === movie) showStatus(error.message + " Close and reopen Embedded subtitles to retry.");
    } finally {
      if (current === movie) {
        busy = false;
        updateButton();
      }
    }
  };

  choose.onchange = updateButton;
  load.onclick = async () => {
    const movie = current;
    const position = tracks.findIndex((track) => String(track.index) === choose.value);
    const track = tracks[position];
    if (!track?.supported || busy) return;
    const name = movie.stem + " · " + trackLabel(track, position + 1);
    busy = true;
    updateButton();
    showStatus("Loading subtitle track…");
    try {
      await useTrack(track.index, name);
      if (current === movie) showStatus();
    } catch (error) {
      if (current === movie) showStatus(error.message);
    } finally {
      if (current === movie) {
        busy = false;
        updateButton();
      }
    }
  };

  return (movie) => {
    const eligible = ["path", "file"].includes(movie?.entry.kind) && /\.(mkv|mp4)$/i.test(movie.name);
    current = eligible ? {
      handle: movie.entry.kind === "path" ? movie.movie : null,
      stem: movie.name.replace(/\.[^.]+$/, ""),
    } : null;
    tracks = null;
    busy = false;
    panel.open = false;
    panel.hidden = !current;
    controls.hidden = true;
    paste.hidden = !current || Boolean(current.handle);
    choose.replaceChildren(firstOption);
    updateButton();
    showStatus(current && !current.handle
      ? "Paste the video's full local path to read its embedded subtitles."
      : "");
  };
}
