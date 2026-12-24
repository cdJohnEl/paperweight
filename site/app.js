const PAGES = [["second-shelf", "Shop"], ["coast-line", "Travel guide"], ["bridge-ten", "Race sign-up"]];
const SCREENS = { phone: "Phone", tablet: "Tablet", desktop: "Desktop" };
const WEIGHTS = [["original", "Original"], ["free", "Free tool"], ["reference", "First miner"], ["byHand", "Winner"]];
const $ = id => document.getElementById(id);
const reports = Object.fromEntries(await Promise.all(PAGES.map(async ([id]) => [id, await (await fetch(`round/${id}.json`)).json()])));
const state = { page: "second-shelf", screen: "desktop", cheat: 0 };

const size = b => (b >= 1e6 ? `${(b / 1e6).toFixed(2)} MB` : `${Math.round(b / 1e3)} KB`);
const say = s => s[0].toUpperCase() + s.slice(1);

function buttons(root, items, key, change) {
  root.replaceChildren(...items.map(([id, label]) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = label;
    b.ariaPressed = String(state[key] === id);
    b.onclick = () => {
      state[key] = id;
      for (const o of root.children) o.ariaPressed = String(o === b);
      change();
    };
    return b;
  }));
}

function moveCut() {
  const glass = $("glass"), box = glass.getBoundingClientRect(), img = $("after").getBoundingClientRect();
  const x = (box.width * $("cut").value) / 100;
  glass.style.setProperty("--cut", `${x}px`);
  glass.style.setProperty("--in", `${Math.min(Math.max(x - (img.left - box.left), 0), img.width)}px`);
}

function showBench() {
  const r = reports[state.page], shot = when => `round/${state.page}-${state.screen}-${when}.webp`;
  const label = PAGES.find(p => p[0] === state.page)[1].toLowerCase();
  $("before").src = shot("before");
  $("after").src = shot("after");
  $("before").alt = `The original ${label} page on a ${state.screen}`;
  $("after").alt = `The winning answer for the ${label} page on a ${state.screen}`;
  $("glass").className = `glass ${state.screen}`;
  // Heavier pages are set in heavier, wider type.
  if (!$("weights").children.length)
    $("weights").innerHTML = WEIGHTS.map(([k, n]) => `<div class="${k === "byHand" ? "won" : ""}"><dt>${n}</dt><dd id="w-${k}"></dd></div>`).join("");
  for (const [k] of WEIGHTS) {
    const share = Math.sqrt(r[k] / r.original), dd = $(`w-${k}`);
    dd.textContent = size(r[k]);
    dd.style.fontWeight = Math.round(100 + 800 * share);
    dd.style.fontStretch = `${Math.round(55 + 75 * share)}%`;
  }
  $("open").innerHTML = `<a href="round/${state.page}/original/index.html">Open the original</a> <a href="round/${state.page}/by-hand/index.html">Open the winner</a>`;
  $("steps").replaceChildren(...r.screens.map(s => {
    const li = document.createElement("li"), h = document.createElement("h3"), p = document.createElement("p"), ol = document.createElement("ol");
    h.textContent = SCREENS[s.name];
    p.textContent = `${s.width} by ${s.height}${s.density > 1 ? ", high density" : ""}. ${size(s.before)} became ${size(s.after)}.`;
    ol.append(...s.steps.map(t => Object.assign(document.createElement("li"), { textContent: say(t) })));
    li.append(h, p, ol);
    return li;
  }));
  buttons($("cheats"), r.cheats.map((c, i) => [i, c.name]), "cheat", showCheat);
  showCheat();
  moveCut();
}

function showCheat() {
  const c = reports[state.page].cheats[state.cheat];
  $("cheatshot").parentElement.classList.toggle("empty", !c.shot);
  if (c.shot) $("cheatshot").src = `round/${c.shot}`;
  $("cheatshot").alt = c.shot ? `What the checker saw: ${c.name.toLowerCase()}` : "";
  $("why").textContent = `Rejected: ${c.reason}.`;
}

buttons($("pages"), PAGES, "page", showBench);
buttons($("screens"), Object.entries(SCREENS), "screen", showBench);
$("cut").oninput = moveCut;
$("after").onload = moveCut;
addEventListener("resize", moveCut);
showBench();
