// The editor's blocks and toolbox. Shapes follow Scratch: statements stack,
// conditions are hexagons, text and numbers are round, positions are square.
// Each slot's "check" says which types fit in it, like reporter.py's MTypes:
// Text, Number, Position, Boolean. A variable fits anywhere.
//
// `game` holds the dropdowns' choices for the open game: buttons and
// readables as [screen, name] pairs, macro names, screens named by files
// but with nothing saved on them, and the open macro's folder ("summer/").
// The editor swaps its lists when another game is opened.
//
// Button, area and screen menus end with "New..." and "Forget..." entries,
// done by the page through game.actions (see editor.js).
//
// The "on screen" block groups what happens on one screen. It's drawn as a
// frame, closed on the right, so it can't be mistaken for a loop. Inside it,
// that screen's buttons show by name alone; others show as "name (screen)".
(function (exports) {
  const HEXAGON = 1, ROUND = 2, SQUARE = 3;  // Blockly's zelos output shapes
  // Scratch's colours: motion, sensing, control, operators, looks, variables
  const ACTION = "#4C97FF", WAIT = "#5CB1D6", CONTROL = "#FFAB19", CONDITION = "#59C059",
        VALUE = "#9966FF", VARIABLE = "#FF8C1A", EVENT = "#FFBF00", SCREEN = "#7A8691", RAW = "#888888";

  // The screen of the nearest "on screen" block around `block`, or null.
  // A block stacked after a screen block isn't in it: getSurroundParent skips those
  function screenAround(block) {
    for (let parent = block && block.getSurroundParent(); parent; parent = parent.getSurroundParent()) {
      if (parent.type === "m_screen") return parent.getFieldValue("SCREEN");
    }
    return null;
  }

  // Menu values that run an action instead of being chosen
  const NEW = "\u0000new", FORGET = "\u0000forget";
  const NOUNS = {button: "button", readable: "area", screen: "screen"};

  // Returns the theme to give Blockly.inject
  function defineMacroBlocks(Blockly, game) {
    // A dropdown whose "New..." and "Forget..." entries ask game.actions to
    // do them. An action answers the value to choose afterwards, or null
    class ActionDropdown extends Blockly.FieldDropdown {
      onItemSelected_(menu, item) {
        const value = item.getValue();
        if (value !== NEW && value !== FORGET) return super.onItemSelected_(menu, item);
        if (!game.actions) return;
        const action = value === NEW ? this.create() : game.actions.forget(this.kind, this.getValue());
        Promise.resolve(action).then(chosen => {
          if (!chosen) return;
          this.getOptions(false);  // Blockly checks a value against the menu it last made
          this.setValue(chosen);
        }, error => game.actions.report(error));
      }
      withActions(options, canForget) {
        const noun = NOUNS[this.kind];
        const actions = [[`New ${noun}...`, NEW]];
        if (canForget) actions.push([`Forget ${noun} "${this.getText_()}"...`, FORGET]);
        return [...options, ...actions];
      }
    }

    // A button or readable, "screen/name". Its menu and label depend on the
    // screen block it's in, so they're worked out each time
    class ScreenItemDropdown extends ActionDropdown {
      constructor(list, kind, options) {
        // Blockly asks for the menu during super(), as a method of the field
        super(function () { return this.choices(list(), kind); }, undefined, options);
        this.kind = kind;
      }
      static fromJson(options) {
        return new this(options.list, options.kind, options);
      }
      label(value) {
        const [screen, name] = value.split("/");
        return screen === screenAround(this.getSourceBlock()) ? name : `${name} (${screen})`;
      }
      choices(pairs, kind) {
        this.kind = kind;
        const here = screenAround(this.getSourceBlock());
        const sorted = [...pairs.filter(([s]) => s === here), ...pairs.filter(([s]) => s !== here)];
        const options = sorted.map(([screen, name]) => [this.label(`${screen}/${name}`), `${screen}/${name}`]);
        const value = this.getValue();
        return this.withActions(options.length ? options : [["(none saved)", "/"]],
                                value && value !== "/");
      }
      create() {
        return game.actions.newItem(this.kind, screenAround(this.getSourceBlock()));
      }
      getText_() {
        const value = this.getValue();
        return value && value !== "/" ? this.label(value) : super.getText_();
      }
    }

    // The screen of an "on screen" block
    class ScreenDropdown extends ActionDropdown {
      constructor(options) {
        super(function () { return this.choices(); }, undefined, options);
        this.kind = "screen";
      }
      static fromJson(options) {
        return new this(options);
      }
      choices() {
        this.kind = "screen";
        const names = [...new Set([...game.buttons, ...game.readables].map(([s]) => s)
                                  .concat(game.screens || []))];
        return this.withActions(names.length ? names.map(s => [s, s]) : [["(none saved)", ""]], false);
      }
      create() {
        return game.actions.newScreen();
      }
    }

    // A macro, named as "run" looks for it: from the open macro's folder if
    // it's in it. Any name is kept, even one that isn't in the menu, so
    // opening and saving a macro never changes which macro it runs
    class MacroDropdown extends Blockly.FieldDropdown {
      constructor(options) {
        super(function () { return this.choices(); }, undefined, options);
      }
      static fromJson(options) {
        return new this(options);
      }
      choices() {
        const folder = game.folder || "";
        const names = new Set(game.macros.map(m => m.startsWith(folder) ? m.slice(folder.length) : m));
        if (this.getValue()) names.add(this.getValue());
        return names.size ? [...names].map(m => [m, m]) : [["(none)", ""]];
      }
      doClassValidation_(value) {
        return typeof value === "string" ? value : null;
      }
      getText_() {
        return this.getValue() || super.getText_();
      }
    }

    Blockly.fieldRegistry.register("field_screen_item", ScreenItemDropdown);
    Blockly.fieldRegistry.register("field_macro", MacroDropdown);
    Blockly.fieldRegistry.register("field_screen", ScreenDropdown);
    defineFrameRenderer(Blockly);

    const button = {type: "field_screen_item", name: "BUTTON", kind: "button", list: () => game.buttons};
    const area = {type: "field_screen_item", name: "AREA", kind: "readable", list: () => game.readables};
    const screen = {type: "field_screen", name: "SCREEN"};
    const macro = {type: "field_macro", name: "MACRO"};
    const press = (down, up) => ({type: "field_dropdown", name: "PRESS", options: [[down, "down"], [up, "up"]]});
    const number = (name, value, extra) => ({type: "field_number", name, value, ...extra});
    const text = (name, value) => ({type: "field_input", name, text: value});
    const slot = (name, check) => ({type: "input_value", name, check});
    const stack = name => ({type: "input_statement", name});
    const statement = (type, colour, message0, args0, extra) => ({
      type, message0, args0, colour, previousStatement: null, nextStatement: null, ...extra,
    });
    const output = (type, colour, check, shape, message0, args0, extra) => ({
      type, message0, args0, colour, output: check, outputShape: shape, ...extra,
    });
    const condition = (type, message0, args0, extra) =>
      output(type, CONDITION, "Boolean", HEXAGON, message0, args0, extra);
    const ops = options => ({type: "field_dropdown", name: "OP", options: options.map(o => [o, o])});
    const TEXTISH = ["Text", "Number"];
    const variable = {type: "field_variable", name: "VAR", variable: "setting"};
    const SETTING_TIP = 'A variable whose value is picked in "Settings", without editing the macro. ' +
                        "A comment on this block shows there as help";

    Blockly.common.defineBlocksWithJsonArray([
      {type: "m_start", message0: "when macro plays", nextStatement: null, style: "start_blocks",
       tooltip: "The macro: everything stacked under this is saved"},
      {type: "m_event", message0: "when %1", args0: [slot("COND", "Boolean")], nextStatement: null,
       style: "start_blocks", inputsInline: true,
       tooltip: "Whenever this is true while the macro plays, the macro is interrupted to run what's under " +
                "this, then carries on. It runs again for as long as it's true"},

      statement("m_tap", ACTION, "tap key %1", [text("KEY", "e")]),
      statement("m_key", ACTION, "%1 key %2", [press("hold down", "let go of"), text("KEY", "w")]),
      statement("m_click", ACTION, "click at x %1 y %2", [number("X", 0), number("Y", 0)]),
      statement("m_click_at", ACTION, "click %1", [slot("AT", "Position")]),
      statement("m_mouse", ACTION, "%1 mouse at x %2 y %3",
                [press("press", "release"), number("X", 0), number("Y", 0)]),
      statement("m_click_text", ACTION, "click button %1", [button]),
      statement("m_type", ACTION, "type %1", [slot("TEXT", TEXTISH)]),

      statement("m_wait", WAIT, "wait %1 ms", [number("MS", 1000, {min: 0})]),
      statement("m_wait_until", WAIT, "wait until %1 for up to %2 ms",
                [slot("COND", "Boolean"), number("MS", 10000, {min: 0})], {inputsInline: true}),

      ...[["number", number("VALUE", 0)], ["text", text("VALUE", "")],
          ["bool", {type: "field_checkbox", name: "VALUE", checked: true}]].map(([kind, value]) =>
        statement(`m_setting_${kind}`, VARIABLE, "setting %1 starts as %2", [variable, value], {tooltip: SETTING_TIP})),
      statement("m_setting_position", VARIABLE, "setting %1 starts as x %2 y %3",
                [variable, number("X", 0), number("Y", 0)], {tooltip: SETTING_TIP}),

      statement("m_stop", CONTROL, "stop this macro", [], {nextStatement: undefined,  // nothing after it plays
                tooltip: "Ends this macro. If another macro ran it, that one carries on"}),
      statement("m_run", CONTROL, "run macro %1", [macro]),
      statement("m_log", CONTROL, "log %1", [slot("MESSAGE", ["Text", "Number", "Position"])],
                {tooltip: "Writes it in the log under Roblox, with the time and this macro's name"}),
      statement("m_use_events", EVENT, "use events from %1", [macro], {
        tooltip: 'Put it under "when macro plays": the "when" blocks of that macro happen in this one ' +
                 "too, as if they were written here. That macro should have nothing else"}),
      statement("m_if", CONTROL, "if %1 then", [slot("COND", "Boolean")],
                {message1: "%1", args1: [stack("THEN")]}),
      statement("m_if_else", CONTROL, "if %1 then", [slot("COND", "Boolean")],
                {message1: "%1", args1: [stack("THEN")], message2: "else", message3: "%1", args3: [stack("ELSE")]}),
      statement("m_repeat_until", CONTROL, "repeat until %1", [slot("COND", "Boolean")],
                {message1: "%1", args1: [stack("DO")]}),
      statement("m_forever", CONTROL, "forever", [], {message1: "%1", args1: [stack("DO")], nextStatement: undefined,
                tooltip: "Repeats what's inside until the macro stops, so nothing under it plays"}),
      statement("m_screen", SCREEN, "on screen %1", [screen],
                {message1: "%1", args1: [stack("DO")],
                 tooltip: "Buttons and readables in here are on this screen unless they say otherwise"}),
      statement("m_raw", RAW, "json %1", [text("JSON", "{}")],
                {tooltip: "A command the editor has no block for, kept as it is in the file"}),

      condition("m_always", "always", []),
      condition("m_text_visible", "text %1 on screen", [slot("TEXT", TEXTISH)], {
        inputsInline: true,
        tooltip: "Remembers where it found the text, so only the first time is slow"}),
      // no longer in the toolbox; kept for macros that have it
      condition("m_button_visible", "button %1 on screen", [button]),
      condition("m_number", "number in %1 %2 %3", [area, ops(["==", "!=", "<", "<=", ">", ">="]), number("VALUE", 0)]),
      condition("m_text", "text in %1 %2 %3", [area, ops(["contains", "equals"]), text("VALUE", "")]),
      condition("m_compare", "%1 %2 %3", [slot("A", TEXTISH), ops(["==", "!=", "<", "<=", ">", ">="]), slot("B", TEXTISH)],
                {inputsInline: true}),
      condition("m_and", "%1 and %2", [slot("A", "Boolean"), slot("B", "Boolean")], {inputsInline: true}),
      condition("m_or", "%1 or %2", [slot("A", "Boolean"), slot("B", "Boolean")], {inputsInline: true}),
      condition("m_not", "not %1", [slot("A", "Boolean")]),

      output("m_textval", VALUE, "Text", ROUND, "%1", [text("TEXT", "")]),
      output("m_numval", VALUE, "Number", ROUND, "%1", [number("NUM", 0)]),
      output("m_posval", VALUE, "Position", SQUARE, "x %1 y %2", [number("X", 0), number("Y", 0)]),
      output("m_read_text", VALUE, "Text", ROUND, "text in %1", [area]),
      output("m_read_number", VALUE, "Number", ROUND, "number in %1", [area]),
      output("m_position_of_button", VALUE, "Position", SQUARE, "position of button %1", [button]),
      output("m_position_of_text", VALUE, "Position", SQUARE, "position of text %1", [slot("TEXT", TEXTISH)],
             {tooltip: "Where this text shows anywhere in the game window, found by reading it"}),
      output("m_add", VALUE, "Number", ROUND, "%1 + %2",
             [slot("A", "Number"), slot("B", "Number")], {inputsInline: true}),
      output("m_add_position", VALUE, "Position", SQUARE, "%1 + %2",
             [slot("A", "Position"), slot("B", "Position")],
             {inputsInline: true, tooltip: 'Right-click and pick "Show on Roblox" to see where it clicks'}),
      output("m_raw_value", RAW, null, ROUND, "json %1", [text("JSON", "{}")],
             {tooltip: "A value the editor has no block for, kept as it is in the file"}),
    ]);

    return Blockly.Theme.defineTheme("macro", {
      base: Blockly.Themes.Classic,
      blockStyles: {
        start_blocks: {colourPrimary: EVENT, hat: "cap"},
        variable_blocks: {colourPrimary: VARIABLE},
      },
    });
  }

  // Blockly's Scratch-like renderer ("zelos") with two changes:
  //  - an empty slot is shaped by the type it takes (hexagon for a condition,
  //    square for a position, round for the rest), not by the block it's on
  //  - "on screen" blocks are a frame: the right side runs straight down past
  //    what's inside, and the inside is a lighter panel
  function defineFrameRenderer(Blockly) {
    const WALL = 14, MIN_INSIDE = 90, INSIDE_FILL = "#DCE1E6";
    const {lineOnAxis, moveTo} = Blockly.utils.svgPaths;
    const isFrame = block => block.type === "m_screen";

    class Constants extends Blockly.zelos.ConstantProvider {
      shapeFor(connection) {
        if (connection.type !== Blockly.ConnectionType.INPUT_VALUE) return super.shapeFor(connection);
        const check = connection.getCheck() || [];
        if (check.includes("Boolean")) return this.HEXAGONAL;
        if (check.length && check.every(type => type === "Position")) return this.SQUARED;
        return this.ROUNDED;
      }
    }

    class Info extends Blockly.zelos.RenderInfo {
      computeBounds_() {
        super.computeBounds_();
        if (!isFrame(this.block_)) return;
        const inside = Math.max(this.widthWithChildren, this.statementEdge + MIN_INSIDE);
        this.width = Math.max(this.width, inside + WALL);
        this.widthWithChildren = Math.max(this.widthWithChildren, this.width);
      }
    }

    class Drawer extends Blockly.zelos.Drawer {
      drawStatementInput_(row) {
        if (!isFrame(this.block_)) return super.drawStatementInput_(row);
        this.outlinePath_ += lineOnAxis("V", row.yPos + row.height);
        this.positionStatementInputConnection_(row);
      }
      drawRightSideRow_(row) {
        if (!isFrame(this.block_)) return super.drawRightSideRow_(row);
        if (row.height > 0) this.outlinePath_ += lineOnAxis("V", row.yPos + row.height);
      }
      // The inside: drawn the opposite way round to the outline, which makes
      // it a hole in the block's own shape. Its top has the notch the first
      // block inside fits under
      insidePath_() {
        let path = "";
        for (const row of this.info_.rows) {
          if (!row.hasStatement) continue;
          const input = row.getLastInput();
          const left = row.xPos + row.statementEdge, right = row.xPos + row.width - WALL;
          path += moveTo(right, row.yPos) +
            lineOnAxis("H", left + input.notchOffset + input.shape.width) + input.shape.pathRight +
            lineOnAxis("H", left) + lineOnAxis("V", row.yPos + row.height) + lineOnAxis("H", right) + "z";
        }
        return path;
      }
      drawOutline_() {
        super.drawOutline_();
        if (isFrame(this.block_)) this.outlinePath_ += this.insidePath_();
      }
      // The panel filling the hole, under the blocks inside
      draw() {
        super.draw();
        const pathObject = this.block_.pathObject;
        if (!isFrame(this.block_) || !pathObject || !pathObject.svgPath) return;
        let panel = pathObject.svgRoot.querySelector(":scope > path.screen-inside");
        if (!panel) {
          panel = Blockly.utils.dom.createSvgElement("path", {class: "screen-inside", fill: INSIDE_FILL});
          pathObject.svgPath.after(panel);
        }
        panel.setAttribute("d", this.insidePath_());
      }
    }

    class Renderer extends Blockly.zelos.Renderer {
      makeConstants_() { return new Constants(); }
      makeRenderInfo_(block) { return new Info(this, block); }
      makeDrawer_(block, info) { return new Drawer(block, info); }
    }
    Blockly.blockRendering.register("macro", Renderer);
  }

  // Redraws button and readable names when blocks move in or out of a
  // screen block, or a screen block's screen changes
  // Puts the event stacks, then the notes, in a column to the right of the
  // macro: files don't keep where blocks are
  async function layOutEvents(workspace) {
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

  function relabelOnMove(workspace) {
    workspace.addChangeListener(event => {
      const moved = event.type === Blockly.Events.BLOCK_MOVE;
      const screenChanged = event.type === Blockly.Events.BLOCK_CHANGE && event.name === "SCREEN";
      if (!moved && !screenChanged) return;
      for (const block of workspace.getAllBlocks(false)) {
        for (const input of block.inputList) {
          for (const field of input.fieldRow) {
            if (field.name === "BUTTON" || field.name === "AREA") field.forceRerender();
          }
        }
      }
    });
  }

  const block = (type, inputs) => ({kind: "block", type, ...(inputs && {inputs})});
  const shadow = (type, fields) => ({shadow: {type, ...(fields && {fields})}});
  const category = (name, colour, contents) => ({kind: "category", name, colour, contents});

  const SETTING_KINDS = {number: "number", text: "text", bool: "yes/no", position: "position"};

  const TOOLBOX = {
    kind: "categoryToolbox",
    contents: [
      category("Events", EVENT, [
        block("m_event"),
        block("m_use_events"),
      ]),
      category("Actions", ACTION, [
        block("m_click_text"),
        block("m_click_at", {AT: shadow("m_posval")}),
        block("m_click"),
        block("m_tap"),
        block("m_type", {TEXT: shadow("m_textval", {TEXT: "hello"})}),
        block("m_key"),
        block("m_mouse"),
      ]),
      category("Waits", WAIT, [
        block("m_wait"),
        block("m_wait_until"),
      ]),
      category("Screens", SCREEN, [
        block("m_screen"),
      ]),
      category("Control", CONTROL, [
        block("m_if"),
        block("m_if_else"),
        block("m_repeat_until"),
        block("m_forever"),
        block("m_run"),
        block("m_stop"),
        block("m_log", {MESSAGE: shadow("m_textval", {TEXT: "hello"})}),
      ]),
      category("Conditions", CONDITION, [
        block("m_text_visible", {TEXT: shadow("m_textval", {TEXT: "Victory"})}),
        block("m_number"),
        block("m_text"),
        block("m_compare", {B: shadow("m_numval")}),
        block("m_and"),
        block("m_or"),
        block("m_not"),
        block("m_always"),
      ]),
      category("Values", VALUE, [
        block("m_position_of_button"),
        block("m_position_of_text", {TEXT: shadow("m_textval", {TEXT: "Play"})}),
        block("m_add_position", {B: shadow("m_posval", {X: 0, Y: 0})}),
        block("m_add", {A: shadow("m_numval"), B: shadow("m_numval", {NUM: 1})}),
        block("m_posval"),
        block("m_read_text"),
        block("m_read_number"),
        block("m_textval"),
        block("m_numval"),
      ]),
      category("Settings", VARIABLE, Object.entries(SETTING_KINDS).map(([kind, name]) =>
        ({kind: "button", text: `New ${name} setting...`, callbackkey: `new_setting_${kind}`}))),
      {kind: "category", name: "Variables", colour: VARIABLE, custom: "VARIABLE"},
    ],
  };

  Object.assign(exports, {defineMacroBlocks, relabelOnMove, layOutEvents, TOOLBOX, SETTING_KINDS});
})(typeof module !== "undefined" ? module.exports : window);
