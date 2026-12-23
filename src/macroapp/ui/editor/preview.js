// A macro's blocks, read-only: the app shows it in Files beside the chosen macro
const game = {buttons: [], readables: [], macros: [], screens: []};
const workspace = Blockly.inject("blocks", {
  theme: defineMacroBlocks(Blockly, game),
  renderer: "macro",
  media: "https://unpkg.com/blockly@12.5.1/media/",
  readOnly: true,
  move: {scrollbars: true, drag: true, wheel: true},
  zoom: {controls: true, startScale: 0.6, minScale: 0.3, maxScale: 1},
});
const note = document.getElementById("note");
let showing = 0;  // so a slow answer for an earlier macro isn't shown

async function get(path, params) {
  const response = await fetch(`${path}?${new URLSearchParams(params)}`);
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer;
}

window.showMacro = async (gameName, name) => {
  const turn = ++showing;
  try {
    const [info, entries] = await Promise.all([get("/api/game", {game: gameName}), get("/api/macro", {game: gameName, name})]);
    if (turn !== showing) return;
    Object.assign(game, info, {macros: info.macros.filter(m => !m.endsWith(".py")), screens: []});
    game.folder = name.slice(0, name.lastIndexOf("/") + 1);
    Blockly.svgResize(workspace);  // the frame may have been hidden
    workspace.clear();
    Blockly.serialization.workspaces.load(MacroConvert.macroToState(entries, game), workspace);
    await layOutEvents(workspace);
    workspace.zoomToFit();
    const start = workspace.getTopBlocks().find(block => block.type === "m_start");
    if (start) workspace.scrollBoundsIntoView(start.getBoundingRectangle());  // a big macro starts at its top
    note.textContent = "";
    note.className = "";
  } catch (error) {
    if (turn !== showing) return;
    workspace.clear();
    note.textContent = `Can't show ${name}: ${error.message}`;
    note.className = "error";
  }
};
