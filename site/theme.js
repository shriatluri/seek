/* Runs before anything is drawn, so the page never flashes the other theme. */
try { const t = localStorage.getItem("seek-theme"); if (t === "light" || t === "dark") document.documentElement.dataset.theme = t; } catch (err) { /* follow the system */ }
