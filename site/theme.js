/* Runs before anything is drawn, so the page never flashes the other theme. */
try { const t = localStorage.getItem("seek-theme"); if (t === "light" || t === "dark") document.documentElement.dataset.theme = t; } catch (err) { /* follow the system */ }

document.addEventListener("click", (event) => {
  if (!event.target.closest("#theme")) return;
  const root = document.documentElement;
  const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
  try { localStorage.setItem("seek-theme", root.dataset.theme); } catch (err) { /* kept for this visit only */ }
});
