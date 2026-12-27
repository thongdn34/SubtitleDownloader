function applyTheme(mode) {
  const light =
    mode === "light" ||
    (mode === "system" && matchMedia("(prefers-color-scheme: light)").matches);
  document.documentElement.dataset.theme = light ? "light" : "dark";
}

let themeMode = "dark";
try {
  themeMode = localStorage.getItem("subframe.theme") || "dark";
} catch {
  // Storage can be disabled in private windows.
}

applyTheme(themeMode);
matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
  if (themeMode === "system") applyTheme(themeMode);
});

document.addEventListener("DOMContentLoaded", () => {
  const button = document.querySelector("#theme");
  const list = document.querySelector("#themeOptions");

  function update() {
    for (const item of list.children) {
      const active = item.dataset.mode === themeMode;
      item.setAttribute("aria-pressed", active);
      if (active) {
        button.firstElementChild.replaceWith(
          item.firstElementChild.cloneNode(true),
        );
        button.title = "Theme · " + item.textContent.trim();
      }
    }
  }

  function toggle(open) {
    list.hidden = !open;
    button.setAttribute("aria-expanded", open);
  }

  button.onclick = () => toggle(list.hidden);
  for (const item of list.children) {
    item.onclick = () => {
      themeMode = item.dataset.mode;
      applyTheme(themeMode);
      update();
      toggle(false);
      button.focus();
      try {
        localStorage.setItem("subframe.theme", themeMode);
      } catch {
        // Still support theme changes for this session.
      }
    };
  }
  document.addEventListener("click", (event) => {
    if (!event.target.closest(".appearance")) toggle(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") toggle(false);
  });
  window.addEventListener("subframe-profile-restored", () => {
    try {
      themeMode = localStorage.getItem("subframe.theme") || themeMode;
    } catch {}
    applyTheme(themeMode);
    update();
  });
  update();
});
