// The app page: Roblox on the left (the Roblox window itself, kept over #spot
// by ui/dock.py) with what macros log under it, and, by tab on the right, the game's macro files (with a
// preview of the chosen one, or its code if it's a Python macro), the settings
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
const isScript = name => name.endsWith(".py");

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

dialog.at($("panel"));  // pop-ups over the panel: Roblox covers the rest of the window

const element = (tag, properties = {}, ...children) => {
  const made = Object.assign(document.createElement(tag), properties);
  made.append(...children);
  return made;
};

// ------------------------------------------------ games, macros and tabs

async function openGame(name) {
  await saveScript();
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
  if (tab === "files") run(showPreview)();
  if (tab === "macroSettings") run(showSettings)(tab);
}

async function openTab(name) {
  tab = name;
  for (const button of document.querySelectorAll("#tabs button")) {
    button.classList.toggle("on", button.dataset.tab === name);
  }
  for (const part of $("tabBody").children) part.hidden = part.id !== name;
  if (name === "editor") await openEditor();
  else if (name === "files") await showPreview();
  else if (name.endsWith("Settings")) await showSettings(name);
}

// ------------------------------------------------ files

const parentOf = path => (path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "");
const inside = (folder, name) => (folder ? `${folder}/${name}` : name);

// The folder new things go in: the chosen one, or the chosen macro's ("" for the game's)
const here = () => (openFolder !== null ? openFolder : current ? parentOf(current) : "");

// Finder-style columns, from the game's folder down to here()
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
    dropInto(box, level);
    box.oncontextmenu = event => showMenu(event, [
      ["New folder", () => newFolder(level)], ["New macro", () => newMacro(level)], ["New Python macro", () => newScript(level)]]);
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
                         element("span", {textContent: `${icon(kind, path)} ${name}`}),
                         element("span", {className: "arrow", textContent: kind === "folder" ? "›" : ""}));
  const locked = path === PRIMITIVE_FOLDER;
  const change = [["Rename", () => nameInPlace(path, kind), locked], ["Delete", () => remove(kind, path), locked]];
  if (!locked) {
    button.draggable = true;
    button.ondragstart = event => {
      dragging = {kind, path};
      event.dataTransfer.setData("text/plain", path);
      event.dataTransfer.effectAllowed = "move";
    };
    button.ondragend = () => { dragging = null; };
  }
  if (kind === "folder") dropInto(button, path);
  if (kind === "folder") {
    button.onclick = () => select(null, path);
    button.oncontextmenu = event => showMenu(event, [["New folder in it", () => newFolder(path)],
      ["New macro in it", () => newMacro(path)], ["New Python macro in it", () => newScript(path)], ...change]);
  } else {
    button.onclick = () => select(path);
    button.ondblclick = run(() => edit(path));
    button.oncontextmenu = event => showMenu(event, [["Edit", () => edit(path)], ...change]);
  }
  return button;
}

const icon = (kind, path) => (kind === "folder" ? "📁" : isScript(path) ? "🐍" : "📄");

// A Python macro is edited in Files, the others in the editor
async function edit(path) {
  select(path);
  if (!isScript(path)) return openTab("editor");
  await openTab("files");
  code.focus();
}

// The first free base_n in `where`
function freeName(base, where, suffix = "") {
  const taken = new Set([...folders, ...macros]);
  let n = 1;
  while (taken.has(inside(where, `${base}_${n}${suffix}`))) n++;
  return inside(where, `${base}_${n}${suffix}`);
}

// Enter or clicking off renames, Esc doesn't. If `path` isn't shown, a pop-up asks.
// A Python macro's ".py" isn't selected, and is put back if it's taken off
function nameInPlace(path, kind) {
  const button = [...document.querySelectorAll("#columns .item")].find(item => item.title === path);
  const name = path.slice(path.lastIndexOf("/") + 1);
  if (!button) {
    return run(async () => renameTo(kind, path, await dialog.prompt(`New name for ${path}:`, name) || ""))();
  }
  button.closest(".column").classList.add("renaming");
  const box = element("input", {className: "naming", value: name, spellcheck: false});
  button.replaceWith(element("div", {className: `item ${kind} on`},
                             element("span", {textContent: icon(kind, path)}), box));
  box.focus();
  box.setSelectionRange(0, isScript(path) ? name.length - 3 : name.length);
  let done = false;
  const finish = run(async keep => {
    if (done) return;
    done = true;
    try {
      if (keep) await renameTo(kind, path, box.value);
    } finally {
      drawColumns();
    }
  });
  box.onkeydown = event => {
    if (event.key === "Enter") finish(true);
    else if (event.key === "Escape") finish(false);
  };
  box.onblur = () => finish(true);
}

const isIn = (path, of) => path !== null && (path === of || path.startsWith(`${of}/`));

const renamedIn = (path, from, to) => (isIn(path, from) ? to + path.slice(from.length) : path);

// Also moves, if `to` is in another folder. Asks first if other macros run it
async function rename(kind, from, to) {
  await saveScript();
  const users = await runBy(kind === "folder" ? `${from}/` : from);
  if (users && !await dialog.confirm(`Rename ${from} to ${to}?${users}`, "Rename")) return;
  const info = await api(kind === "folder" ? "/api/rename_folder" : "/api/rename", {game, name: from}, {to});
  current = renamedIn(current, from, to);
  openFolder = renamedIn(openFolder, from, to);
  if (script) script.name = renamedIn(script.name, from, to);
  setInfo(info);
  show(`Renamed it to ${to}`);
}

async function renameTo(kind, path, name) {
  name = name.trim();
  if (isScript(path) && name && !isScript(name)) name += ".py";
  if (!name || name === path.slice(path.lastIndexOf("/") + 1)) return;
  if (name.includes("/")) throw new Error(`A name can't have "/" in it: to move it, drag it to another folder`);
  await rename(kind, path, inside(parentOf(path), name));
}

async function newGame() {
  const name = (await dialog.prompt("Name of the new game:") || "").trim();
  if (!name) return;
  fillGames(await api("/api/new_game", {}, {name}), name);
  current = openFolder = null;
  await openGame(name);
  if (tab === "editor") await openEditor();
  show(`Made ${name}, with its "primitive" folder`);
}

// Not opened or chosen: a new folder's column would cover its name
async function newFolder(where = here()) {
  const path = freeName("folder", where);
  setInfo(await api("/api/new_folder", {game}, {name: path}));
  nameInPlace(path, "folder");
}

async function newMacro(where = here()) {
  const path = freeName("macro", where);
  await api("/api/macro", {game, name: path}, []);
  await reloadMacros();
  nameInPlace(path, "macro");
}

const SCRIPT_START = `from macroapp.script import click, press, wait, read_text, read_number, find_button, log


def main():
    log("started")
    wait(1000)
`;

async function newScript(where = here()) {
  const path = freeName("script", where, ".py");
  await api("/api/script", {game, name: path}, {text: SCRIPT_START});
  await reloadMacros();
  nameInPlace(path, "macro");
}

// "These macros run it: ..." or "". `name` "summer/" for the macros in a folder
async function runBy(name) {
  const users = await api("/api/users", {game, name});
  return users.length ? `\n\nThese run it or use its events, and would need changing: ${users.join(", ")}` : "";
}

// [kind, path] of the chosen macro, or else the open folder
function chosen() {
  const picked = current ? ["macro", current] : ["folder", openFolder];
  if (picked[1] === null) throw new Error("Choose a macro or folder first");
  return picked;
}

async function renameChosen() {
  const [kind, path] = chosen();
  nameInPlace(path, kind);
}

const deleteChosen = () => remove(...chosen());

// Asks first. If what's chosen was in it, its folder is opened instead
async function remove(kind, path) {
  const count = macros.filter(macro => macro.startsWith(`${path}/`)).length;
  const what = kind === "folder" ? `the folder ${path}${count ? ` and the ${count} macro(s) in it` : ""}` : path;
  if (!await dialog.confirm(`Delete ${what}? It goes to data/trash/${game}/, in case you want it back.` +
                            await runBy(kind === "folder" ? `${path}/` : path), "Delete")) return;
  if (script && isIn(script.name, path)) script = null;  // not saved again
  const info = await api(kind === "folder" ? "/api/delete_folder" : "/api/delete", {game, name: path}, {});
  if (isIn(current, path) || isIn(openFolder, path)) {
    current = null;
    openFolder = parentOf(path) || null;
  }
  setInfo(info);
  show(`Deleted ${path}`);
}

// ------------------------------------------------ dragging

let dragging = null;  // {kind, path} of the folder or macro being dragged

// Moves what's dropped on `target` into `folder`: not where it already is, nor into itself
function dropInto(target, folder) {
  const allowed = () => dragging && parentOf(dragging.path) !== folder && !isIn(folder, dragging.path);
  target.ondragover = event => {
    if (!allowed()) return;  // passes it on to the column around
    event.preventDefault();
    event.stopPropagation();
    target.classList.add("dropHere");
  };
  target.ondragleave = event => { if (!target.contains(event.relatedTarget)) target.classList.remove("dropHere"); };
  target.ondrop = run(async event => {
    event.preventDefault();
    event.stopPropagation();
    target.classList.remove("dropHere");
    if (!allowed()) return;
    const {kind, path} = dragging;
    dragging = null;
    await rename(kind, path, inside(folder, path.slice(path.lastIndexOf("/") + 1)));
  });
}

// ------------------------------------------------ preview

let previewing = 0;  // so only the last chosen macro is shown
let previewLoaded = null;

async function showPreview() {
  const turn = ++previewing;
  const kind = !current ? null : isScript(current) ? "code" : "blocksPreview";
  for (const part of $("preview").children) part.hidden = part.id !== (kind || "nothing");
  if (kind === "code") await openScript(turn);
  else if (kind) {
    const frame = $("blocksPreview");
    if (!previewLoaded) {
      previewLoaded = new Promise(done => frame.addEventListener("load", done, {once: true}));
      frame.src = "/editor/preview.html";
    }
    await previewLoaded;
    if (turn === previewing) await frame.contentWindow.showMacro(game, current);
  }
}

// ------------------------------------------------ Python macros

const API_NAMES = [
  ["wait(ms)", "time paused doesn't count"], ["move(x, y)", "the mouse, in Roblox's pixels"],
  ["click(x, y, hold=)", "in Roblox's pixels"], ["press(key, hold=)", '"e", "space", "f2"...'],
  ["type_text(text, hold=, gap=)", "capitals with shift"], ["read_text(screen, area)", 'a reading area: "" if empty'],
  ["read_number(screen, area)", "or None"], ["find_text(text)", "(x, y) anywhere, or None"],
  ["find_button(screen, button)", "(x, y), or None"], ["window_size()", "(width, height), or None"],
  ["log(*values)", "to the log under Roblox, as print() does"],
];
let code = null;     // the Ace editor
let script = null;   // {game, name} of the Python macro it shows
let unsaved = false, saveTimer = null;
const SAVE_AFTER = 800;  // ms without typing

function makeCodeEditor() {
  if (!window.ace) throw new Error("The code editor couldn't load: is the internet on?");
  code = ace.edit("code", {
    mode: "ace/mode/python", fontSize: 14, tabSize: 4, useSoftTabs: true, showPrintMargin: false,
    enableBasicAutocompletion: true, enableLiveAutocompletion: true,
  });
  ace.require("ace/ext/language_tools").addCompleter({
    getCompletions: (editor, session, at, prefix, answer) => answer(null, API_NAMES.map(([caption, meta]) => ({
      caption, value: caption.slice(0, caption.indexOf("(")), meta, score: 1000}))),
  });
  code.commands.addCommand({name: "save", bindKey: {win: "Ctrl-S", mac: "Command-S"}, exec: run(saveScript)});
  code.on("change", () => {
    unsaved = true;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(run(saveScript), SAVE_AFTER);
  });
}

async function openScript(turn) {
  if (!code) makeCodeEditor();
  code.resize();  // it may have been hidden
  if (script && script.game === game && script.name === current) return;
  await saveScript();
  const {text} = await api("/api/script", {game, name: current});
  if (turn !== previewing) return;
  script = {game, name: current};
  code.setSession(ace.createEditSession(text, "ace/mode/python"));  // its own undo
  code.session.setOptions({tabSize: 4, useSoftTabs: true});
  unsaved = false;
}

async function saveScript() {
  clearTimeout(saveTimer);
  if (!script || !unsaved) return;
  unsaved = false;
  const {error} = await api("/api/script", script, {text: code.getValue()});
  code.session.setAnnotations(error ? [{row: error.line - 1, column: 0, text: error.message, type: "error"}] : []);
  if (error) show(`Saved, but it won't run: line ${error.line}: ${error.message}`, true);
  else show(`Saved ${script.name}`);
}

// ------------------------------------------------ right-click menu

// `entries`: [label, action, disabled]
function showMenu(event, entries) {
  event.preventDefault();
  event.stopPropagation();  // a menu for an item, not also for the column it's in
  closeMenu();
  const menu = element("div", {id: "menu"}, ...entries.map(([label, action, disabled]) => {
    const entry = element("button", {textContent: label, disabled: Boolean(disabled)});
    entry.onclick = () => { closeMenu(); run(async () => action())(); };
    return entry;
  }));
  document.body.append(menu);
  const box = menu.getBoundingClientRect();
  menu.style.left = `${Math.min(event.clientX, innerWidth - box.width - 4)}px`;
  menu.style.top = `${Math.min(event.clientY, innerHeight - box.height - 4)}px`;
}

const closeMenu = () => { if ($("menu")) $("menu").remove(); };
document.addEventListener("pointerdown", event => { if (!event.target.closest("#menu")) closeMenu(); });
document.addEventListener("keydown", event => { if (event.key === "Escape") closeMenu(); });
window.addEventListener("blur", closeMenu);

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
  const frame = $("editor"), macro = current && !isScript(current) ? current : null;
  if (!frame.src) {
    frame.src = `/editor/?${new URLSearchParams(macro ? {game, macro} : {game})}`;
  } else if (frame.contentWindow.openFromApp) {
    await frame.contentWindow.openFromApp(game, macro);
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
  await saveScript();
  if (editorHasChanges() &&
      !await dialog.confirm(`${current} has unsaved changes in the editor. Play the saved version?`, "Play")) return;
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
    await showLog();
  } catch {
    $("playState").textContent = "The app isn't running";
  }
  setTimeout(statusLoop, STATUS_EVERY);
}

// ------------------------------------------------ log

let logAfter = 0;    // id of the last line shown
let logFollows = true;  // new lines scroll into view, unless it's scrolled up to read
let logScrolledTo = null;  // where logToEnd put it
const LOG_KEEP = 500;

async function showLog() {
  const lines = await api("/api/log", {after: logAfter});
  if (!lines.length) return;
  logAfter = lines.at(-1).id;
  const box = $("log");
  box.append(...lines.map(line => element("div", {},
    element("span", {className: "time", textContent: line.time}), " ",
    element("span", {className: "file", textContent: line.file}), " ", line.message)));
  while (box.childElementCount > LOG_KEEP) box.firstElementChild.remove();
  if (logFollows) logToEnd();
}

function logToEnd() {
  $("log").scrollTop = $("log").scrollHeight;
  logScrolledTo = $("log").scrollTop;
}

// Its scroll event comes a frame late, when the box may have changed size: not the user scrolling up
$("log").addEventListener("scroll", () => {
  const box = $("log");
  if (box.scrollTop !== logScrolledTo) logFollows = box.scrollTop + box.clientHeight >= box.scrollHeight - 4;
});
new ResizeObserver(() => { if (logFollows) logToEnd(); }).observe($("log"));

// ------------------------------------------------ Roblox, in the app

let macroSize = null;   // [width, height] the chosen macro is made at, or null for any size
let robloxSize = null;  // [width, height] Roblox is now, or null if it can't be seen
let wrongSize = false;  // Roblox wasn't the macros' size last time either

const VIEW_MOST = 0.6;  // of the app's width Roblox may take
const PANEL_MIN = 420;  // page pixels the panel always keeps

// `size` shrunk to fit, keeping its shape
function fitted(size) {
  const ratio = devicePixelRatio, main = document.querySelector("main");
  const most = [Math.min(main.clientWidth * VIEW_MOST, main.clientWidth - PANEL_MIN) * ratio,
                (main.clientHeight - $("viewBar").offsetHeight) * ratio];
  const scale = Math.min(1, most[0] / size[0], most[1] / size[1]);
  return size.map(n => Math.floor(n * scale));
}

// A macro's own size isn't shrunk: it only plays at that size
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
$("newFolder").addEventListener("click", run(() => newFolder()));  // not newFolder(event)
$("newMacro").addEventListener("click", run(() => newMacro()));
$("newScript").addEventListener("click", run(() => newScript()));
$("edit").addEventListener("click", run(() => edit(current)));
$("rename").addEventListener("click", run(renameChosen));
$("delete").addEventListener("click", run(deleteChosen));
$("play").addEventListener("click", run(play));
$("logClear").addEventListener("click", () => $("log").replaceChildren());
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
