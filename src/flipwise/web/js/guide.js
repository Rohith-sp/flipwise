// Guide: a spotlight walk over the live page. Each step opens a page, rings one area and shows a
// short caption. Next/Back/Close buttons; Esc closes, left/right arrows move. Display only.
const STEPS = [
  ["overview", "#sites", "Sites", "Each card is one datacentre on its own Indian grid, with the carbon it sits on right now (gCO2 per kWh) and how busy it is."],
  ["scheduler", "#ch-carbon", "Carbon forecast", "Solid lines are what the grid emitted. Dashed lines are the forecast the scheduler sees. Jobs move to where and when the forecast is cleaner."],
  ["datacentres", "#ch-rq", "Job queue", "Running and queued jobs at one site over time. Use the tabs to look at another site."],
  ["scheduler", "#why", "A move, and why", "Click a row in the Decision feed. This card shows from where to where, the saving, the bar it had to clear, the interval width and whether the cheap screen passed."],
  ["overview", "#kpis", "Totals vs baseline", "Carbon, work and moves for decision_flip against the policy picked in the sidebar. Lower carbon at similar work is the point."],
];
let i = 0, box = null, ring = null, lit = null, timer = null;

function clear() { if (lit) lit.classList.remove("guide-lit"); lit = null; clearTimeout(timer); }

function draw() {
  const [route, sel, name, text] = STEPS[i];
  if (location.hash !== "#/" + route) location.hash = "#/" + route;
  box.innerHTML = `<div class="tour-h"><b>Guide ${i + 1} of ${STEPS.length}: ${name}</b><button type="button" class="tour-x" aria-label="Close guide">&times;</button></div>
    <p>${text}</p><div class="tour-b"><button type="button" class="btn btn-sm" data-g="back" ${i === 0 ? "disabled" : ""}>Back</button>
    <button type="button" class="btn btn-primary btn-sm" data-g="next">${i === STEPS.length - 1 ? "Finish" : "Next"}</button></div>`;
  clear();
  // The page renders after the hash change, so look for the area for up to ~2 s.
  let tries = 0;
  const find = () => {
    const el = document.querySelector(sel);
    if (el) { lit = el; el.classList.add("guide-lit"); el.scrollIntoView({ block: "center", behavior: "smooth" }); }
    else if (box && tries++ < 20) timer = setTimeout(find, 100);
  };
  find();
}

export function close() { clear(); if (box) { box.remove(); box = null; } document.removeEventListener("keydown", onKey); }
function step(d) { if (d > 0 && i === STEPS.length - 1) return close(); i = Math.max(0, i + d); draw(); }
function onKey(e) {
  if (!box) return;
  if (e.key === "Escape") close();
  else if (e.key === "ArrowRight") step(1);
  else if (e.key === "ArrowLeft") step(-1);
}
export function open() {
  close(); i = 0;
  box = document.createElement("aside");
  box.className = "tour guide"; box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Guide");
  box.addEventListener("click", (e) => {
    if (e.target.closest(".tour-x")) return close();
    const b = e.target.closest("[data-g]"); if (b) step(b.dataset.g === "next" ? 1 : -1);
  });
  document.body.appendChild(box);
  document.addEventListener("keydown", onKey);
  draw();
}
