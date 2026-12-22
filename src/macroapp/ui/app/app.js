// The app page: Roblox on the left (the Roblox window itself, kept over #spot
// by ui/dock.py) and, by tab on the right, the game's macro files, the settings
// of the chosen macro, the settings of the primitive macros, and the block
// editor (ui/editor/, in a frame). It plays the chosen macro. Everything goes
// through the API in ui/editor_server.py.
const $ = id => document.getElementById(id);
const VIEW_EVERY = 1000, STATUS_EVERY = 500;  // ms between refreshes
const PRIMITIVE = "primitive/";

let game = null;      // the open game
let macros = [];      // its macros, as paths from its folder: "summer/main"
let folders = [];     // its folders, empty ones too: "summer", "summer/shared"
let current = null;   // the chosen macro
let openFolder = null;  // the chosen folder, when Files has a folder chosen rather than a macro
let tab = "files";
let picking = null;   // given [x, y] by the next click on the picture of Roblox
const PRIMITIVE_FOLDER = PRIMITIVE.slice(0, -1);  // can't be renamed or deleted

function show(text, isError = false) {
  $("status").textContent = text;
  $("status").className = isError ? "error" : "";
}

async function api(path, params = {}, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  };
  const response = await fetch(`${path}?${new URLSearchParams(params)}`, options);
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer;
}

function run(action) {
  return (...args) => action(...args).catch(error => show(error.message, true));
}

const element = (tag, properties = {}, ...children) => {
  const made = Object.assign(document.createElement(tag), properties);
  made.append(...children);
  return made;
};

// ------------------------------------------------ games, macros and tabs

async function openGame(name) {
  game = name;
  await reloadMacros();
}

async function reloadMacros() {
  setInfo(await api("/api/game", {game}));
}

// Takes the game's macros and folders from the server's answer, keeping what's chosen if it's still there
function setInfo(info) {
  ({macros, folders} = info);
  select(macros.includes(current) ? current : null, folders.includes(openFolder) ? openFolder : null);
}

function fillGames(games, chosen) {
  $("game").replaceChildren(...games.map(name => new Option(name, name, false, name === chosen)));
}

// Chooses a macro, or (with no macro) a folder
function select(macro, folder = null) {
  current = macro;
  openFolder = macro ? null : folder;
  $("current").textContent = macro || "No macro chosen";
  $("play").disabled = !macro;
  drawColumns();
  if (tab === "macroSettings") run(showSettings)(tab);
}

async function openTab(name) {
  tab = name;
  for (const button of document.querySelectorAll("#tabs button")) {
    button.classList.toggle("on", button.dataset.tab === name);
  }
  for (const part of $("tabBody").children) part.hidden = part.id !== name;
  if (name === "editor") await openEditor();
  else if (name.endsWith("Settings")) await showSettings(name);
}

// ------------------------------------------------ files

const parentOf = path => (path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "");
const inside = (folder, name) => (folder ? `${folder}/${name}` : name);

// The folder new things go in: the chosen one, or the chosen macro's ("" for the game's)
const here = () => (openFolder !== null ? openFolder : current ? parentOf(current) : "");

// Like a Mac's Finder in columns: the game's folder, then each folder down to
// the chosen one or the chosen macro's, each to the right of the one it's in
function drawColumns() {
  const open = here();
  const levels = ["", ...open.split("/").filter(Boolean).map((_, i, parts) => parts.slice(0, i + 1).join("/"))];
  const column = level => {
    const isIn = path => parentOf(path) === level;
    const items = [
      ...folders.filter(isIn).map(path =>
        item(path, "folder", path === openFolder ? "on" : levels.includes(path) ? "open" : "")),
      ...macros.filter(isIn).map(path => item(path, "macro", path === current ? "on" : "")),
    ];
    const box = element("div", {className: "column"},
                        ...(items.length ? items : [element("div", {className: "empty", textContent: "Empty"})]));
    box.onclick = event => { if (event.target === box) select(null, level || null); };  // a click off the items
    return box;
  };
  $("columns").replaceChildren(...levels.map(column));
  $("columns").scrollLeft = $("columns").scrollWidth;
  const locked = openFolder === PRIMITIVE_FOLDER;
  $("rename").disabled = $("delete").disabled = locked || (!current && openFolder === null);
  $("rename").title = $("delete").title = locked ? "The primitive folder stays: its macros' settings are the global ones" : "";
  $("edit").disabled = !current;
}

function item(path, kind, state) {
  const name = path.slice(path.lastIndexOf("/") + 1);
  const button = element("button", {className: `item ${kind} ${state}`, title: path},
                         element("span", {textContent: `${kind === "folder" ? "📁" : "📄"} ${name}`}),
                         element("span", {className: "arrow", textContent: kind === "folder" ? "›" : ""}));
  if (kind === "folder") {
    button.onclick = () => select(null, path);
  } else {
    button.onclick = () => select(path);
    button.ondblclick = run(async () => { select(path); await openTab("editor"); });
  }
  return button;
}

// The name typed for something new in folder `where`, or null if cancelled
function askName(what, where) {
  const name = (prompt(`Name of the new ${what}${where ? ` in ${where}` : ""}:`) || "").trim().replace(/^\/+|\/+$/g, "");
  return name ? inside(where, name) : null;
}

async function newGame() {
  const name = (prompt("Name of the new game:") || "").trim();
  if (!name) return;
  fillGames(await api("/api/new_game", {}, {name}), name);
  current = openFolder = null;
  await openGame(name);
  if (tab === "editor") await openEditor();
  show(`Made ${name}, with its "primitive" folder`);
}

async function newFolder() {
  const path = askName("folder", here());
  if (!path) return;
  setInfo(await api("/api/new_folder", {game}, {name: path}));
  select(null, path);
}

async function newMacro() {
  const path = askName("macro", here());
  if (!path) return;
  if (macros.includes(path)) throw new Error(`There's already a macro called ${path}`);
  await api("/api/macro", {game, name: path}, []);
  await reloadMacros();
  select(path);
  await openTab("editor");
}

// "These macros run it: ..." or "". `name` "summer/" for the macros in a folder
async function runBy(name) {
  const users = await api("/api/users", {game, name});
  return users.length ? `\n\nThese run it or use its events, and would need changing: ${users.join(", ")}` : "";
}

async function renameChosen() {
  const [kind, name] = current ? ["macro", current] : ["folder", openFolder];
  if (name === null) throw new Error("Choose a macro or folder first");
  const to = (prompt(`New name for the ${kind} ${name} (change the folders in it to move it):`, name) || "")
    .trim().replace(/^\/+|\/+$/g, "");
  if (!to || to === name) return;
  const users = await runBy(kind === "folder" ? `${name}/` : name);
  if (users && !confirm(`Rename ${name} to ${to}?${users}`)) return;
  const info = await api(kind === "folder" ? "/api/rename_folder" : "/api/rename", {game, name}, {to});
  if (kind === "folder") openFolder = to; else current = to;
  setInfo(info);
  show(`Renamed it to ${to}`);
}

async function deleteChosen() {
  const [kind, name] = current ? ["macro", current] : ["folder", openFolder];
  if (name === null) throw new Error("Choose a macro or folder first");
  const count = macros.filter(macro => macro.startsWith(`${name}/`)).length;
  const what = kind === "folder" ? `the folder ${name}${count ? ` and the ${count} macro(s) in it` : ""}` : name;
  if (!confirm(`Delete ${what}? It goes to data/trash/${game}/, in case you want it back.` +
               await runBy(kind === "folder" ? `${name}/` : name))) return;
  const info = await api(kind === "folder" ? "/api/delete_folder" : "/api/delete", {game, name}, {});
  current = null;
  openFolder = parentOf(name) || null;
  setInfo(info);
  show(`Deleted ${name}`);
}

// ------------------------------------------------ settings

// The inputs for a setting's value: {elements, get, set}. get() throws if
// what's typed isn't a value. A position can be picked on a picture of Roblox
function settingInput({name, kind}) {
  const input = type => element("input", {type, step: "any"});
  const numberIn = field => {
    if (Number.isNaN(field.valueAsNumber)) throw new Error(`${name} needs a number`);
    return field.valueAsNumber;
  };
  if (kind === "position") {
    const [x, y] = [input("number"), input("number")];
    const set = value => { [x.value, y.value] = value; };
    const pick = element("button", {textContent: "Pick on Roblox"});
    pick.onclick = run(async () => {
      if (!robloxSize) throw new Error("Open Roblox to pick a position on it");
      $("still").src = `data:image/png;base64,${(await api("/api/capture")).image}`;
      $("still").hidden = false;
      picking = set;
      await placeRoblox();  // behind the app, so the picture shows
      show(`Click where ${name} is, on the picture of Roblox (Esc to stop)`);
    });
    return {elements: ["x ", x, " y ", y, " ", pick], get: () => [numberIn(x), numberIn(y)], set};
  }
  const field = input({number: "number", text: "text", bool: "checkbox"}[kind]);
  if (kind === "bool") return {elements: [field], get: () => field.checked, set: value => { field.checked = value; }};
  return {elements: [field], get: () => kind === "number" ? numberIn(field) : field.value,
          set: value => { field.value = value; }};
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const shownDefault = (kind, value) => ({bool: v => (v ? "yes" : "no"), position: v => v.join(", ")}[kind] || String)(value);

// Fills the "macroSettings" or "globalSettings" tab
async function showSettings(which) {
  const part = $(which), [title, note, rows, saveButton] =
    [".title", ".note", ".settings", ".save"].map(selector => part.querySelector(selector));
  const isGlobal = which === "globalSettings";
  rows.replaceChildren();
  saveButton.hidden = true;
  if (!game || (!isGlobal && !current)) {
    title.textContent = "";
    note.textContent = "Choose a macro in Files first.";
    return;
  }
  title.textContent = isGlobal ? `Settings of the primitive macros of ${game}` : `Settings of ${current}`;
  let found = isGlobal ? await api("/api/global_settings", {game}) : await api("/api/settings", {game, name: current});
  const primitive = found.some(setting => setting.macro.startsWith(PRIMITIVE));
  if (!isGlobal) found = found.filter(setting => !setting.macro.startsWith(PRIMITIVE));
  note.textContent = isGlobal
    ? 'The settings of the macros in the "primitive" folder: picked once here, for every macro that runs them.'
    : (primitive ? "The primitive macros it runs have their settings in Global settings.\n" : "") +
      (found.length ? "" : 'It has no settings: add them in the editor, from "Settings" in the toolbox.');
  if (!found.length) return;

  const inputs = found.map(setting => {
    const input = settingInput(setting);
    input.set(setting.value);
    const label = element("div", {textContent: setting.macro === current ? setting.name : `${setting.name} (${setting.macro})`});
    if (setting.comment) label.append(element("small", {textContent: setting.comment}));
    const reset = element("button", {textContent: `Default: ${shownDefault(setting.kind, setting.default)}`});
    reset.onclick = () => input.set(setting.default);
    rows.append(label, element("div", {}, ...input.elements), reset);
    return {setting, input};
  });
  saveButton.hidden = false;
  saveButton.onclick = run(async () => {
    const picked = inputs.map(({setting: {macro, name, kind, default: start}, input}) => {
      const value = input.get();
      return {macro, name, kind, value: same(value, start) ? null : value};  // null: follow the default
    });
    await api("/api/settings", {game}, picked);
    show("Saved the settings");
  });
}

// ------------------------------------------------ editor

async function openEditor() {
  const frame = $("editor");
  if (!frame.src) {
    frame.src = `/editor/?${new URLSearchParams(current ? {game, macro: current} : {game})}`;
  } else if (frame.contentWindow.openFromApp) {
    await frame.contentWindow.openFromApp(game, current);
  }
}

// The editor says which macro it opened, so choosing one there chooses it here
window.addEventListener("message", run(async event => {
  if (event.origin !== location.origin || event.data.type !== "opened" || event.data.game !== game) return;
  if (!macros.includes(event.data.name)) await reloadMacros();  // made in the editor
  if (event.data.name !== current) select(event.data.name);
}));

const editorHasChanges = () => {
  const page = $("editor").contentWindow;
  return Boolean(page && page.unsavedMacro && page.unsavedMacro() === current);
};

// ------------------------------------------------ playing

async function play() {
  if (editorHasChanges() && !confirm(`${current} has unsaved changes in the editor. Play the saved version?`)) return;
  show(`Starting ${current}...`);
  await api("/api/play", {game, name: current}, {});
  show("Playing: F4 pauses, F2 stops");
  await showStatus();
}

async function showStatus() {
  const status = await api("/api/status");
  const playing = status.state === "playing" || status.state === "paused";
  $("pause").disabled = $("stop").disabled = !playing;
  $("pause").textContent = status.state === "paused" ? "▶ Resume" : "❚❚ Pause";
  const text = {
    idle: "",
    playing: `▶ Playing ${status.name}, ${status.seconds} s`,
    paused: `❚❚ Paused ${status.name}, ${status.seconds} s`,
    finished: `${status.name} finished in ${status.seconds} s`,
    stopped: `${status.name} stopped after ${status.seconds} s${status.error ? `: ${status.error}` : ""}`,
  }[status.state];
  $("playState").textContent = text;
  $("playState").className = status.state;
}

async function statusLoop() {
  try {
    await showStatus();
  } catch {
    $("playState").textContent = "The app isn't running";
  }
  setTimeout(statusLoop, STATUS_EVERY);
}

// ------------------------------------------------ Roblox, in the app

let macroSize = null;   // [width, height] the chosen macro is made at, or null for any size
let robloxSize = null;  // [width, height] Roblox is now, or null if it can't be seen
let wrongSize = false;  // Roblox wasn't the macros' size last time either

const VIEW_MOST = 0.6;  // of the app's width Roblox may take...
const PANEL_MIN = 420;  // ...and page pixels the panel on the right keeps, however big Roblox is

// `size` ([width, height]), made smaller to fit in the app if it doesn't,
// keeping its shape
function fitted(size) {
  const ratio = devicePixelRatio, main = document.querySelector("main");
  const most = [Math.min(main.clientWidth * VIEW_MOST, main.clientWidth - PANEL_MIN) * ratio,
                (main.clientHeight - $("viewBar").offsetHeight) * ratio];
  const scale = Math.min(1, most[0] / size[0], most[1] / size[1]);
  return size.map(n => Math.floor(n * scale));
}

// Makes #spot the size Roblox should be, and asks for Roblox to be put on it:
// the macro's size, or for a flexible macro Roblox's own, made smaller if it
// doesn't fit (a macro's size is kept even then: it plays only at that size)
async function placeRoblox() {
  const size = macroSize || (robloxSize && fitted(robloxSize)), ratio = devicePixelRatio;  // screen pixels a page pixel
  const spot = $("spot");
  if (size) [spot.style.width, spot.style.height] = size.map(n => `${n / ratio}px`);
  const box = spot.getBoundingClientRect();
  const {docked, full_screen} = await api("/api/dock", {}, size && robloxSize ? {
    x: Math.round(box.left * ratio), y: Math.round(box.top * ratio),
    width: size[0], height: size[1], behind: Boolean(picking),
  } : null);
  $("viewNote").hidden = Boolean(robloxSize && docked && !full_screen);
  $("viewNote").textContent = !robloxSize ? "Roblox isn't open (or it's minimised)"
    : full_screen ? "Roblox is in full screen: press F11 in Roblox to bring it in here"
    : "Roblox shows here in the app's own window (python -m macroapp)";
}

function showSize() {
  const shown = size => size.join("×");
  const wrong = Boolean(macroSize && robloxSize && shown(macroSize) !== shown(robloxSize));
  const stuck = wrong && wrongSize;  // it takes a moment to change
  wrongSize = wrong;
  $("size").textContent = !robloxSize ? "" : stuck
    ? `Roblox is ${shown(robloxSize)} and won't go to ${shown(macroSize)}, the size ${current} is made at. If it's full screen, press F11 in Roblox.`
    : `Roblox, ${shown(robloxSize)}` + (!current ? "" : macroSize ? `: the size ${current} is made at` : `: ${current} is flexible, it plays at any size`);
  const tooBig = !stuck && macroSize && fitted(macroSize)[0] < macroSize[0];
  if (tooBig) $("size").textContent += ", too big to fit in the app: make the app bigger, or Roblox covers part of it";
  $("size").className = stuck || tooBig ? "warning" : "";
}

async function viewLoop() {
  try {
    // a macro made at two sizes can't play: Play says why
    const size = current && (await api("/api/size", {game, name: current}).catch(() => ({size: null}))).size;
    macroSize = size ? size.split("x").map(Number) : null;
    const win = await api("/api/window");
    robloxSize = win.width ? [win.width, win.height] : null;
    await placeRoblox();
    showSize();
  } catch {
    // the app was closed: try again next time
  }
  setTimeout(viewLoop, VIEW_EVERY);
}

async function stopPicking() {
  picking = null;
  $("still").hidden = true;
  await placeRoblox();
}

$("still").addEventListener("click", run(async event => {
  const still = event.target, box = still.getBoundingClientRect();
  const at = [Math.round((event.clientX - box.left) / box.width * still.naturalWidth),
              Math.round((event.clientY - box.top) / box.height * still.naturalHeight)];
  picking(at);
  await stopPicking();
  show(`Picked (${at.join(", ")}): save the settings to keep it`);
}));
document.addEventListener("keydown", run(async event => {
  if (event.key === "Escape" && picking) {
    await stopPicking();
    show("");
  }
}));
window.addEventListener("resize", run(placeRoblox));

// ------------------------------------------------ start

for (const button of document.querySelectorAll("#tabs button")) {
  button.addEventListener("click", run(() => openTab(button.dataset.tab)));
}
$("game").addEventListener("change", run(async () => {
  current = openFolder = null;
  await openGame($("game").value);
  if (tab === "editor") await openEditor();
  else if (tab.endsWith("Settings")) await showSettings(tab);
}));
$("newGame").addEventListener("click", run(newGame));
$("newFolder").addEventListener("click", run(newFolder));
$("newMacro").addEventListener("click", run(newMacro));
$("edit").addEventListener("click", run(() => openTab("editor")));
$("rename").addEventListener("click", run(renameChosen));
$("delete").addEventListener("click", run(deleteChosen));
$("play").addEventListener("click", run(play));
$("pause").addEventListener("click", run(async () => { await api("/api/pause", {}, {}); await showStatus(); }));
$("stop").addEventListener("click", run(async () => { await api("/api/stop", {}, {}); await showStatus(); }));

run(async () => {
  const games = await api("/api/games");
  if (!games.length) return show('No games yet: make one with "New game" in Files', true);
  fillGames(games, games[0]);
  await openGame(games[0]);
})();
statusLoop();
viewLoop();
