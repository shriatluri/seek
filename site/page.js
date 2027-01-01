const root = document.documentElement, system = matchMedia("(prefers-color-scheme: dark)");
document.getElementById("theme").addEventListener("click", () => {
  const dark = root.dataset.theme ? root.dataset.theme === "dark" : system.matches;
  const next = dark ? "light" : "dark";
  root.dataset.theme = next;
  try { localStorage.setItem("seek-theme", next); } catch (err) { /* kept for this visit only */ }
});

const copy = document.getElementById("copy"), command = document.getElementById("command");
copy.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(command.textContent);
    copy.textContent = "Copied";
  } catch (err) {
    getSelection().selectAllChildren(command);
    copy.textContent = "Selected";
  }
  setTimeout(() => { copy.textContent = "Copy"; }, 1600);
});

/* The four steps play once, left to right. On a narrow screen each one plays when it is swiped into view. */
const flow = document.getElementById("flow"), steps = [...flow.children], STEP = 1500;
const still = matchMedia("(prefers-reduced-motion: reduce)"), narrow = matchMedia("(max-width: 860px)");
const said = flow.querySelector(".said");
const text = said.textContent;
said.replaceChildren(...text.split(" ").flatMap((word, n) => {
  const span = document.createElement("span");
  span.textContent = word;
  span.className = "in word";
  span.style.setProperty("--n", n);
  return [span, " "];
}));
for (const step of steps) step.querySelectorAll(".job, .who, .draft, .send").forEach((part, n) => { part.classList.add("in"); part.style.setProperty("--n", n); });

let timers = [], seen = null;
function play() {
  timers.forEach(clearTimeout);
  if (seen) seen.disconnect();
  flow.classList.remove("play");
  steps.forEach((step) => step.classList.remove("on"));
  if (still.matches) return;
  void flow.offsetWidth;      // so that the animations start over
  flow.classList.add("play");
  if (narrow.matches) {
    flow.scrollTo({ left: 0 });
    seen = new IntersectionObserver((found) => found.forEach((one) => { if (one.isIntersecting) one.target.classList.add("on"); }), { threshold: 0.7 });
    steps.forEach((step) => seen.observe(step));
  } else {
    timers = steps.map((step, n) => setTimeout(() => step.classList.add("on"), 300 + n * STEP));
  }
}
document.getElementById("again").addEventListener("click", play);
narrow.addEventListener("change", play);
still.addEventListener("change", play);
play();
