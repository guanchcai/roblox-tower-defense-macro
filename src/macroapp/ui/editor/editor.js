// The editor page: opens a game's macro files as blocks and saves them back
// through the API in ui/editor_server.py. Saving also checks the file with
// the real compiler; if something's wrong, the block at fault gets a warning.
// The button, area and screen menus' "New..." and "Forget..." entries change
// the game's memory through the same API (game.actions below).
//
// The app page (ui/app/) shows it in a frame, as /editor/?game=G&macro=N, and
// uses openFromApp and unsavedMacro; it's told each macro opened here.
const {macroToState, stateToMacro, statementInput, valueToEntry, canComment} = MacroConvert;

const game = {buttons: [], readables: [], macros: [], screens: []};  // the dropdowns' choices (see blocks.js)
const workspace = Blockly.inject("blocks", {
  theme: defineMacroBlocks(Blockly, game),
  toolbox: TOOLBOX,
  renderer: "macro",
  media: "https://unpkg.com/blockly@12.5.1/media/",
  trashcan: true,
  zoom: {controls: true, wheel: true, startScale: 0.75},
});

const $ = id => document.getElementById(id);
let open = null;       // {game, name} of the macro being edited
let changed = false;   // edited since it was opened or saved
let warned = null;     // the block showing the last save's error

relabelOnMove(workspace);
// Blockly's own questions (naming a variable, ...) in the page too: see dialog.js
Blockly.dialog.setAlert((message, done) => dialog.alert(message).then(() => done && done()));
Blockly.dialog.setConfirm((message, done) => dialog.confirm(message).then(done));
Blockly.dialog.setPrompt((message, value, done) => dialog.prompt(message, value).then(done));
// "Add Comment" only on blocks whose comment is saved: not on "when macro
// plays" or a value typed into a slot
const commentItem = Blockly.ContextMenuRegistry.registry.getItem("blockComment");
const canAddComment = commentItem.preconditionFn;
commentItem.preconditionFn = scope => canComment(scope.block.type) ? canAddComment(scope) : "hidden";
workspace.addChangeListener(event => {
  if (!event.isUiEvent) changed = true;
});
window.addEventListener("beforeunload", event => {
  if (changed) event.preventDefault();
});

function show(text, isError = false) {
  $("status").textContent = text;
  $("status").className = isError ? "error" : "";
}

async function api(path, params, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  };
  const response = await fetch(`${path}?${new URLSearchParams(params)}`, options);
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer;
}

function fill(select, names, chosen) {
  select.replaceChildren(...names.map(name => new Option(name, name, false, name === chosen)));
}

// The macro menu, with the macros in folders grouped under the folder's name
function fillMacros(names, chosen) {
  const select = $("macro"), groups = new Map();
  select.replaceChildren();
  for (const name of [...names].sort((a, b) => a.includes("/") - b.includes("/") || a.localeCompare(b))) {
    const cut = name.lastIndexOf("/");
    let parent = select;
    if (cut >= 0) {
      const folder = name.slice(0, cut);
      if (!groups.has(folder)) groups.set(folder, select.appendChild(Object.assign(
        document.createElement("optgroup"), {label: folder})));
      parent = groups.get(folder);
    }
    parent.append(new Option(name.slice(cut + 1), name, false, name === chosen));
  }
}

async function okToLeave() {
  return !changed || await dialog.confirm("This macro has unsaved changes. Throw them away?", "Throw them away");
}

async function openGame(name, macro) {
  const info = await api("/api/game", {game: name});
  Object.assign(game, info, {macros: [...info.macros], screens: []});
  if (!info.macros.includes(macro)) macro = info.macros[0];
  fillMacros(info.macros, macro);
  if (info.macros.length) {
    await openMacro(name, macro);
  } else {
    workspace.clear();
    open = null;
    show(`${name} has no macros yet: make one with "New macro"`);
    showWindowSize().catch(() => {});
  }
}

async function openMacro(gameName, name) {
  const entries = await api("/api/macro", {game: gameName, name});
  game.folder = name.slice(0, name.lastIndexOf("/") + 1);  // "run" names are from here
  Blockly.Events.disable();  // loading isn't an edit
  try {
    workspace.clear();
    Blockly.serialization.workspaces.load(macroToState(entries, game), workspace);
  } finally {
    Blockly.Events.enable();
  }
  workspace.clearUndo();
  open = {game: gameName, name};
  showWindowSize().catch(() => {});  // the size it's made at
  changed = false;
  warned = null;
  await layOutEvents();
  show(`Opened ${name}`);
  if (window.parent !== window) window.parent.postMessage({type: "opened", game: gameName, name}, location.origin);
}

// For the app: opens `name` (or the game's first macro), unless it's open already
window.openFromApp = run(async (gameName, name) => {
  if (open && open.game === gameName && (open.name === name || !name)) return;
  if (!await okToLeave()) return;
  if (![...$("game").options].some(option => option.value === gameName)) $("game").add(new Option(gameName, gameName));  // made in the app
  $("game").value = gameName;
  await openGame(gameName, name || undefined);
});

// For the app: the open macro's name if it has unsaved changes, else null
window.unsavedMacro = () => (open && changed ? open.name : null);

// Puts the event stacks, then the notes, in a column to the right of the
// macro: files don't keep where blocks are
async function layOutEvents() {
  await Blockly.renderManagement.finishQueuedRenders();  // sizes are known once drawn
  const blocks = workspace.getTopBlocks();
  const main = blocks.find(block => block.type === "m_start").getBoundingRectangle();
  const notes = workspace.getTopComments().sort((a, b) => a.getRelativeToSurfaceXY().y - b.getRelativeToSurfaceXY().y);
  let y = main.top;
  Blockly.Events.disable();  // not an edit
  try {
    for (const item of [...blocks.filter(b => b.type === "m_event"), ...notes]) {
      const box = item.getBoundingRectangle();
      item.moveBy(main.right + 60 - box.left, y - box.top);
      y += box.getHeight() + 40;
    }
  } finally {
    Blockly.Events.enable();
  }
}

async function save() {
  if (!open) return;
  const {entries, ids, loose} = stateToMacro(Blockly.serialization.workspaces.save(workspace));
  if (warned && !warned.disposed) warned.setWarningText(null);  // it may have been deleted since
  warned = null;
  show("Saving and checking...");
  const result = await api("/api/macro", open, entries);
  changed = false;
  const unattached = loose ? `\n${loose} stack(s) not under a "when" block weren't saved.` : "";
  if (result.error) {
    show(`Saved, but it won't play: ${result.error}${unattached}`, true);
    pointAt(result.error, ids);
  } else {
    show(`Saved ${open.name} (${result.commands} commands).${unattached}`);
  }
  showWindowSize().catch(() => {});
}

// Errors say where they are like "main, command 3.then[0]: ...": the
// first entry of the "then" of the fourth one, whose block is ids[3]. Puts a
// warning on that block.
function pointAt(error, ids) {
  const prefix = `${open.name}, command `;
  if (!error.startsWith(prefix)) return;
  const where = error.slice(prefix.length).split(/[\s:]/)[0];  // "3.then[0]"
  let block = workspace.getBlockById(ids[parseInt(where)]);
  for (const [, key, index] of where.matchAll(/\.(\w+)\[(\d+)\]/g)) {
    if (block && block.type === "m_event") {
      block = block.getNextBlock();
    } else {
      const input = block && statementInput(block.type, key);
      block = input && block.getInputTargetBlock(input);
    }
    for (let i = Number(index); block && i > 0; i--) block = block.getNextBlock();
  }
  if (!block) return;
  block.setWarningText(error);
  block.select();
  workspace.centerOnBlock(block.id);
  warned = block;
}

// ------------------------------------------------ buttons, areas and screens

const NOUN = {button: "button", readable: "area"};

game.actions = {
  // Asks for a new button or area and saves it; answers its "screen/name"
  async newItem(kind, screen) {
    screen = screen || await ask(`Which screen is the new ${NOUN[kind]} on? (e.g. lobby)`);
    if (!screen) return null;
    const name = await ask(`Name of the new ${NOUN[kind]} on ${screen} (e.g. ${kind === "button" ? "play" : "coins"}):`);
    if (!name) return null;
    if (kind === "button") {
      const text = await ask("The text on the button, as the game shows it:", name.replace(/_/g, " "));
      if (!text) return null;
      await api("/api/button", {game: open.game}, {screen, name, text});
    } else {
      await toMacroSize();  // areas are saved per window size: draw it at the macro's
      const box = await pickBox(name);
      if (!box) return null;
      await api("/api/readable", {game: open.game}, {screen, name, ...box});
    }
    const list = kind === "button" ? game.buttons : game.readables;
    if (!list.some(([s, n]) => s === screen && n === name)) list.push([screen, name]);
    show(`Saved the ${NOUN[kind]} ${name} on ${screen}`);
    return `${screen}/${name}`;
  },

  async forget(kind, value) {
    const [screen, name] = value.split("/");
    const field = kind === "button" ? "BUTTON" : "AREA";
    const uses = workspace.getAllBlocks(false).filter(block => block.getFieldValue(field) === value).length;
    const warning = uses > 1 ? `\n${uses} blocks use it: they'll stop working until you pick another.` : "";
    if (!await dialog.confirm(`Forget the ${NOUN[kind]} ${name} on ${screen}?${warning}`, "Forget")) return null;
    await api("/api/forget", {game: open.game}, {kind, screen, name});
    const list = kind === "button" ? game.buttons : game.readables;
    const at = list.findIndex(([s, n]) => s === screen && n === name);
    if (at >= 0) list.splice(at, 1);
    show(`Forgot the ${NOUN[kind]} ${name} on ${screen}`);
    return null;
  },

  // A screen only exists through its buttons and areas, so a new one is
  // just remembered here until something is saved on it
  async newScreen() {
    const name = await ask("Name of the new screen (e.g. game_end):");
    if (name && !game.screens.includes(name)) game.screens.push(name);
    return name;
  },

  report(error) {
    show(error.message, true);
  },
};

// dialog.prompt, trimmed; null if cancelled, empty, or with a "/" (it separates screen and name)
async function ask(question, answer = "") {
  const reply = (await dialog.prompt(question, answer) || "").trim();
  if (reply.includes("/")) {
    show('Names can\'t have a "/" in them', true);
    return null;
  }
  return reply || null;
}

// Shows a picture of Roblox and lets a box be dragged on it. Answers the box
// in the window's own pixels, with the window's size, or null if cancelled
function pickBox(name) {
  const image = $("pickImage"), box = $("box");
  let size = null, start = null, picked = null;

  async function takePicture() {
    const shot = await api("/api/capture", {});
    size = {width: shot.width, height: shot.height};
    image.src = `data:image/png;base64,${shot.image}`;
    box.hidden = true;
    picked = null;
    $("pickSave").disabled = true;
  }

  // From a mouse event to the picture's own pixels
  function pixel(event) {
    const rect = image.getBoundingClientRect();
    const scale = size.width / rect.width;
    return {x: Math.max(0, Math.min(size.width, (event.clientX - rect.left) * scale)),
            y: Math.max(0, Math.min(size.height, (event.clientY - rect.top) * scale))};
  }

  function drawBox(a, b) {
    const rect = image.getBoundingClientRect();
    const scale = rect.width / size.width;
    picked = {x: Math.round(Math.min(a.x, b.x)), y: Math.round(Math.min(a.y, b.y)),
              w: Math.round(Math.abs(a.x - b.x)), h: Math.round(Math.abs(a.y - b.y))};
    Object.assign(box.style, {left: `${picked.x * scale}px`, top: `${picked.y * scale}px`,
                              width: `${picked.w * scale}px`, height: `${picked.h * scale}px`});
    box.hidden = false;
    $("pickSave").disabled = picked.w < 3 || picked.h < 3;
  }

  return new Promise((resolve, reject) => {
    $("pickName").textContent = name;
    const finish = answer => {
      $("picker").hidden = true;
      image.onmousedown = image.onmousemove = window.onmouseup = null;
      $("pickAgain").onclick = $("pickCancel").onclick = $("pickSave").onclick = null;
      resolve(answer);
    };
    image.onmousedown = event => { start = pixel(event); drawBox(start, start); };
    image.onmousemove = event => { if (start) drawBox(start, pixel(event)); };
    window.onmouseup = () => { start = null; };
    $("pickAgain").onclick = () => takePicture().catch(error => show(error.message, true));
    $("pickCancel").onclick = () => finish(null);
    $("pickSave").onclick = () => finish({...picked, ...size});
    takePicture().then(() => { $("picker").hidden = false; }, reject);
  });
}

// ------------------------------------------------ window size and saved spots

const shown = size => size.replace("x", "×");

// The window size the open macro's positions are of (see compiler.made_at),
// or null if it's made at any size
async function macroSize() {
  return open ? (await api("/api/size", open)).size : null;
}

// Shows Roblox's size, and offers to resize it if it isn't the macro's
async function showWindowSize() {
  if (!$("game").value) return;
  const [win, wanted] = await Promise.all([api("/api/window", {}), macroSize()]);
  const label = $("window"), button = $("resize");
  label.className = "";
  button.hidden = true;
  if (!win.width) return (label.textContent = "Roblox isn't open");
  const size = `${win.width}x${win.height}`;
  label.textContent = `Roblox is ${shown(size)}`;
  if (wanted && wanted !== size) {
    label.textContent += `, but the macro is made at ${shown(wanted)}`;
    label.className = "warning";
    button.textContent = `Make Roblox ${shown(wanted)}`;
    button.hidden = false;
  }
}

// Resizes Roblox to the macro's size if it isn't already. Throws if Roblox
// won't go to that size
async function toMacroSize() {
  const [win, wanted] = await Promise.all([api("/api/window", {}), macroSize()]);
  if (!wanted || !win.width || wanted === `${win.width}x${win.height}`) return;
  show(`Resizing Roblox to ${shown(wanted)}...`);
  const [width, height] = wanted.split("x").map(Number);
  const now = await api("/api/resize", {}, {width, height});
  await showWindowSize();
  if (now.width !== width || now.height !== height) {
    throw new Error(`Roblox wouldn't go to ${shown(wanted)} (it's ${now.width}×${now.height}). ` +
                    "If it's full screen, press F11 in Roblox to leave full screen, then try again.");
  }
  show(`Roblox is now ${shown(wanted)}`);
}

// Shows where the game's buttons were last found and where its areas are
// read, drawn on a picture of Roblox when it's the size they were saved at
async function showSpots() {
  const gameName = $("game").value;
  const saved = await api("/api/spots", {game: gameName});
  let picture = null;  // {image, width, height}, if Roblox could be seen
  const takePicture = async () => {
    picture = await api("/api/capture", {}).catch(() => null);
  };
  await takePicture();

  const now = picture && `${picture.width}x${picture.height}`;
  const sizes = [...new Set([...Object.keys(saved.positions), ...Object.keys(saved.readables)])];
  if (now && !sizes.includes(now)) sizes.unshift(now);
  if (!sizes.length) return show("Nothing is saved for this game yet: no spots to show");
  $("viewSize").replaceChildren(...sizes.map(size =>
    new Option(size === now ? `${shown(size)} (Roblox now)` : shown(size), size, false, size === (now || sizes[0]))));
  const screens = new Set();
  for (const kind of ["positions", "readables"]) {
    Object.values(saved[kind]).forEach(perScreen => Object.keys(perScreen).forEach(s => screens.add(s)));
  }
  $("viewScreen").replaceChildren(new Option("all", ""), ...[...screens].sort().map(s => new Option(s, s)));

  function draw() {
    const size = $("viewSize").value, only = $("viewScreen").value;
    const [width, height] = size.split("x").map(Number);
    const scale = Math.min(innerWidth * 0.9 / width, innerHeight * 0.72 / height, 1);
    const stage = $("stage");
    Object.assign(stage.style, {width: `${width * scale}px`, height: `${height * scale}px`});
    stage.replaceChildren();

    let note = "";
    if (picture && size === `${picture.width}x${picture.height}`) {
      stage.append(Object.assign(new Image(), {src: `data:image/png;base64,${picture.image}`}));
    } else {
      note = picture ? `Roblox is ${shown(`${picture.width}x${picture.height}`)} now, so there's no picture ` +
                       `at this size: the spots are drawn on grey.`
                     : "Couldn't see Roblox: the spots are drawn on grey.";
    }
    let count = 0;
    for (const [kind, cls] of [["positions", "button"], ["readables", "readable"]]) {
      for (const [screen, names] of Object.entries(saved[kind][size] || {})) {
        if (only && screen !== only) continue;
        for (const [name, box] of Object.entries(names)) {
          const spot = document.createElement("div");
          spot.className = `spot ${cls}${box.y * scale < 18 ? " low" : ""}`;
          Object.assign(spot.style, {left: `${box.x * scale}px`, top: `${box.y * scale}px`,
                                     width: `${box.w * scale}px`, height: `${box.h * scale}px`});
          const label = document.createElement("span");
          label.textContent = only ? name : `${name} (${screen})`;
          spot.append(label);
          spot.title = `${cls === "button" ? "button" : "area"} ${name} on ${screen}: ` +
                       `x ${box.x}, y ${box.y}, ${box.w}×${box.h}`;
          stage.append(spot);
          count++;
        }
      }
    }
    if (!count) note = `${note} Nothing is saved at this size${only ? ` on ${only}` : ""}.`.trim();
    $("viewNote").textContent = note;
  }

  $("viewSize").onchange = $("viewScreen").onchange = draw;
  $("viewPicture").onclick = run(async () => { await takePicture(); draw(); });
  $("viewClose").onclick = () => { $("viewer").hidden = true; };
  draw();
  $("viewer").hidden = false;
}

// ------------------------------------------------ where a position is

const hasXY = block => Boolean(block.getField("X") && block.getField("Y"));

// The position block a right-click on `block` is about: the block itself, or
// what a "click" block clicks. Blocks with an x and a y of their own count
function positionBlock(block) {
  if (block.type === "m_click_at") return block.getInputTargetBlock("AT");
  if (hasXY(block)) return block;
  const check = block.outputConnection && block.outputConnection.getCheck();
  return check && check.includes("Position") ? block : null;
}

Blockly.ContextMenuRegistry.registry.register({
  id: "show_position",
  scopeType: Blockly.ContextMenuRegistry.ScopeType.BLOCK,
  displayText: "Show on Roblox",
  weight: -1,  // first
  preconditionFn: scope => (open && positionBlock(scope.block) ? "enabled" : "hidden"),
  callback: scope => run(showPosition)(positionBlock(scope.block)),
});

// Shows where a position block clicks. For "a + b", clicking the picture
// changes b; for a block with an x and a y, it changes those
async function showPosition(block) {
  const variables = workspace.getVariableMap().getAllVariables().map(v => ({id: v.getId(), name: v.getName()}));
  const entryOf = b => hasXY(b) ? [b.getFieldValue("X"), b.getFieldValue("Y")]
    : valueToEntry(Blockly.serialization.blocks.save(b, {addNextBlocks: false}), variables);
  const isAdd = block.type === "m_add_position";
  const start = isAdd && block.getInputTargetBlock("A");
  if (isAdd && !start) throw new Error('Put a position in the first slot of the "+" first');
  const fixed = isAdd ? block.getInputTargetBlock("B") : block;
  const move = fixed && hasXY(fixed) ? (x, y) => {
    fixed.setFieldValue(x, "X");
    fixed.setFieldValue(y, "Y");
  } : null;
  await showPoint(() => isAdd ? [entryOf(start), entryOf(block)] : [entryOf(block)], move);
}

// Shows a position on a picture of Roblox, worked out as the macro would now.
// `entries` gives [position], or [a, a + b] to also show where a is and the
// offset b from it. If there's a `move`, clicking the picture calls it with
// the new x and y of the position, or of the offset
async function showPoint(entries, move) {
  const NS = "http://www.w3.org/2000/svg";
  const image = $("whereImage"), marks = $("whereMarks");
  let shot, base, target;  // base: where a is, for "a + b"

  async function look() {
    show("Looking for it on Roblox...");
    let found;
    [shot, found] = await Promise.all([api("/api/capture", {}),
                                       api("/api/where", {game: open.game}, entries())]);
    [target, base] = [...found].reverse();
    $("where").hidden = false;
    await new Promise((resolve, reject) => {  // drawn once it's shown, to know its size
      image.onload = resolve;
      image.onerror = () => reject(new Error("couldn't show the picture of Roblox"));
      image.src = `data:image/png;base64,${shot.image}`;
    });
    show("");
    draw();
  }

  function add(parent, name, attributes, text) {
    const element = document.createElementNS(NS, name);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    if (text) element.textContent = text;
    return parent.appendChild(element);
  }

  const has = point => point && !point.error;
  const round = n => Math.round(n);

  function draw() {
    const scale = image.clientWidth / shot.width;
    const [x, y] = [p => p.x * scale, p => p.y * scale];
    marks.replaceChildren();
    if (has(base) && has(target)) {
      add(marks, "line", {x1: x(base), y1: y(base), x2: x(target), y2: y(target),
                          stroke: "#ff3b30", "stroke-width": 2, "stroke-dasharray": "6 4"});
      add(marks, "text", {x: (x(base) + x(target)) / 2 + 8, y: (y(base) + y(target)) / 2, fill: "#ff3b30"},
          `+ ${round(target.x - base.x)}, ${round(target.y - base.y)}`);
    }
    if (has(base)) {
      add(marks, "circle", {cx: x(base), cy: y(base), r: 6, fill: "#4C97FF", stroke: "white", "stroke-width": 2});
      add(marks, "text", {x: x(base) + 10, y: y(base) - 8, fill: "#4C97FF"}, "from here");
    }
    if (has(target)) {
      add(marks, "circle", {cx: x(target), cy: y(target), r: 9, fill: "none", stroke: "#ff3b30", "stroke-width": 3});
      add(marks, "circle", {cx: x(target), cy: y(target), r: 2, fill: "#ff3b30"});
      add(marks, "text", {x: x(target) + 12, y: y(target) + 18, fill: "#ff3b30"},
          `clicks here (${round(target.x)}, ${round(target.y)} from the top left)`);
    }
    const notes = [];
    if (base && base.error) notes.push(`Couldn't work out where it starts: ${base.error}.`);
    else if (target.error) notes.push(`Couldn't work out where it clicks: ${target.error}.`);
    if (move && !(base && base.error)) notes.push("Click the picture to move the click there.");
    $("whereNote").textContent = notes.join(" ");
    $("whereStage").className = move ? "movable" : "";
  }

  image.onclick = event => {
    if (!move || (base && base.error)) return;
    const rect = image.getBoundingClientRect();
    const scale = shot.width / rect.width;
    target = {x: round((event.clientX - rect.left) * scale), y: round((event.clientY - rect.top) * scale)};
    move(target.x - (base ? round(base.x) : 0), target.y - (base ? round(base.y) : 0));  // an offset is from a
    draw();
  };
  $("whereAgain").onclick = run(look);
  $("whereClose").onclick = () => { $("where").hidden = true; };
  await look();
}

// ------------------------------------------------ settings

// The toolbox's "New ... setting" buttons: add a setting block at the top of
// the macro, under the other settings
async function newSetting(kind) {
  if (!open) throw new Error("Open a macro first");
  const name = await ask(`Name of the new ${SETTING_KINDS[kind]} setting (e.g. money to place):`);
  if (!name) return;
  const isSetting = block => Boolean(block) && block.type.startsWith("m_setting_");
  const variables = workspace.getVariableMap();
  const variable = variables.getVariable(name) || variables.createVariable(name);
  if (workspace.getAllBlocks(false).some(b => isSetting(b) && b.getFieldValue("VAR") === variable.getId())) {
    throw new Error(`There's already a setting called ${name}`);
  }
  let above = workspace.getTopBlocks().find(block => block.type === "m_start");
  while (isSetting(above.getNextBlock())) above = above.getNextBlock();
  Blockly.Events.setGroup(true);  // one undo
  try {
    const block = Blockly.serialization.blocks.append(
      {type: `m_setting_${kind}`, fields: {VAR: {id: variable.getId()}}}, workspace, {recordUndo: true});
    above.nextConnection.connect(block.previousConnection);  // what was there goes under it
  } finally {
    Blockly.Events.setGroup(false);
  }
  show(`Added the setting ${name}. Use it from "Variables"; pick its value in "Settings" once the macro is saved`);
}
for (const kind of Object.keys(SETTING_KINDS)) {
  workspace.registerButtonCallback(`new_setting_${kind}`, run(() => newSetting(kind)));
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// Like run, for buttons in the settings window: the status line is behind it
function settingsRun(action) {
  return async () => {
    $("settingsNote").textContent = "";
    try {
      await action();
    } catch (error) {
      $("settingsNote").textContent = error.message;
    }
  };
}

// The inputs for a setting's value: {elements, get, set}. get() throws if
// what's typed isn't a value
function settingInput({name, kind}) {
  const input = type => Object.assign(document.createElement("input"), {type, step: "any"});
  const numberIn = field => {
    if (Number.isNaN(field.valueAsNumber)) throw new Error(`${name} needs a number`);
    return field.valueAsNumber;
  };
  if (kind === "position") {
    const [x, y] = [input("number"), input("number")];
    const set = value => { [x.value, y.value] = value; };
    const get = () => [numberIn(x), numberIn(y)];
    const pick = Object.assign(document.createElement("button"), {textContent: "Pick on Roblox"});
    pick.onclick = settingsRun(() => showPoint(() => [get()], (...to) => set(to)));
    return {elements: ["x ", x, " y ", y, " ", pick], get, set};
  }
  const field = input({number: "number", text: "text", bool: "checkbox"}[kind]);
  if (kind === "bool") return {elements: [field], get: () => field.checked, set: value => { field.checked = value; }};
  return {elements: [field], get: () => kind === "number" ? numberIn(field) : field.value,
          set: value => { field.value = value; }};
}

// Picks values for the settings of the open macro and of those it runs. They're
// saved apart from the macro, which keeps its defaults
async function showSettings() {
  if (!open) return;
  const {game: gameName, name: opened} = open;
  const found = await api("/api/settings", {game: gameName, name: opened});
  const unsaved = changed ? "The macro has unsaved changes: new settings show here once it's saved." : "";
  if (!found.length) {
    return show(unsaved || 'This macro has no settings yet: add one from "Settings" in the toolbox');
  }
  const rows = found.map(setting => {
    const input = settingInput(setting);
    input.set(setting.value);
    const label = document.createElement("div"), value = document.createElement("div");
    label.textContent = setting.macro === opened ? setting.name : `${setting.name} (${setting.macro})`;
    if (setting.comment) label.append(Object.assign(document.createElement("small"), {textContent: setting.comment}));
    value.append(...input.elements);
    const shownDefault = {bool: v => (v ? "yes" : "no"), position: v => v.join(", ")}[setting.kind] || String;
    const reset = Object.assign(document.createElement("button"),
                                {textContent: `Default: ${shownDefault(setting.default)}`});
    reset.onclick = () => input.set(setting.default);
    return {setting, input, cells: [label, value, reset]};
  });
  $("settingsName").textContent = `Settings of ${opened}`;
  $("settingsNote").textContent = unsaved;
  $("settingsRows").replaceChildren(...rows.flatMap(row => row.cells));
  const close = () => { $("settingsBox").hidden = true; };
  $("settingsCancel").onclick = close;
  $("settingsSave").onclick = settingsRun(async () => {
    const picked = rows.map(({setting: {macro, name, kind, default: start}, input}) => {
      const value = input.get();
      return {macro, name, kind, value: same(value, start) ? null : value};  // null: follow the default
    });
    await api("/api/settings", {game: gameName}, picked);
    close();
    show(`Saved the settings of ${opened}`);
  });
  $("settingsBox").hidden = false;
}

// ------------------------------------------------ macros

async function newMacro() {
  if (!await okToLeave()) return;
  const name = await dialog.prompt('Name of the new macro (a folder too, like "dungeon1/place_towers"):');
  if (!name) return;
  if (game.macros.includes(name)) return show(`There's already a macro called ${name}`, true);
  await api("/api/macro", {game: $("game").value, name}, []);
  changed = false;
  await openGame($("game").value, name);
}

function run(action) {
  return (...args) => action(...args).catch(error => show(error.message, true));
}

$("game").addEventListener("change", run(async () => {
  if (!await okToLeave()) return ($("game").value = open.game);
  await openGame($("game").value);
}));
$("macro").addEventListener("change", run(async () => {
  if (!await okToLeave()) return ($("macro").value = open.name);
  await openMacro($("game").value, $("macro").value);
}));
$("new").addEventListener("click", run(newMacro));
$("settings").addEventListener("click", run(showSettings));
$("spots").addEventListener("click", run(showSpots));
$("resize").addEventListener("click", run(toMacroSize));
window.addEventListener("focus", run(showWindowSize));  // back from resizing Roblox
$("save").addEventListener("click", run(save));
document.addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && event.key === "s") {
    event.preventDefault();
    run(save)();
  }
});

run(async () => {
  const games = await api("/api/games", {});
  if (!games.length) return show("No games yet: make a folder in data/macros", true);
  const asked = new URLSearchParams(location.search);  // from the app
  const first = games.includes(asked.get("game")) ? asked.get("game") : games[0];
  fill($("game"), games, first);
  if (window.parent !== window) $("gameLabel").hidden = true;  // the app chooses the game
  await openGame(first, asked.get("macro") || undefined);
})();
