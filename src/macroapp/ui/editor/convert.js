// Turns a macro file (a list of entries, see macro/compiler.py) into Blockly's
// saved-workspace JSON and back, so the editor can open and save macro files.
//
// Each block is described once in a spec, and both directions read it:
//   block   the Blockly block type
//   fixed   the keys every entry for it has, e.g. {type: "tap"}
//   when    (optional) tells apart blocks with the same fixed keys
//   fields  block field -> entry key. ["screen", "button"] is one dropdown
//           whose value is "screen/button". "default.0" is the first item of
//           entry.default
//   values  block input -> [entry key, the shadow block left in the slot when
//           it's empty]. "of.0" is the first item of entry.of
//   conds   block input -> entry key holding a condition
//   stmts   block input -> entry key holding a list of entries
//   flat    the input whose condition's keys sit in the entry itself (wait_until)
//   under   entry key holding the list of entries stacked under the block (event)
//
// Events are stacks of their own, next to the "when macro plays" one, and are
// saved after its entries. Then come notes: comments on the workspace, saved
// as {"type": "note", "text": ...} entries. A block's own comment is its
// entry's "comment" (canComment says which blocks can keep one). A "made_at"
// entry isn't shown: the server keeps it when saving (see save_macro).
//
// Inside an "on screen" block (a {"type": "screen"} entry), a button or
// readable on that screen leaves out its "screen", as the compiler fills it in.
// Keys a block doesn't show (hold, gap, wait_duration...) are kept in the
// block's `data` and put back on save, so nothing is lost by opening a file.
(function (exports) {
  const STATEMENTS = [
    {block: "m_tap", fixed: {type: "tap"}, fields: {KEY: "key"}},
    {block: "m_key", fixed: {type: "key"}, fields: {PRESS: "press", KEY: "key"}},
    {block: "m_click", fixed: {type: "click"}, when: e => !("at" in e), fields: {X: "x", Y: "y"}},
    {block: "m_click_at", fixed: {type: "click"}, when: e => "at" in e, values: {AT: ["at", "m_posval"]}},
    {block: "m_mouse", fixed: {type: "mouse"}, fields: {PRESS: "press", X: "x", Y: "y"}},
    {block: "m_click_text", fixed: {type: "click_text"}, fields: {BUTTON: ["screen", "button"]}},
    {block: "m_type", fixed: {type: "type"}, values: {TEXT: ["text", "m_textval"]}},
    {block: "m_wait", fixed: {type: "wait"}, fields: {MS: "duration"}},
    {block: "m_wait_until", fixed: {type: "wait_until"}, fields: {MS: "max_duration"}, flat: "COND"},
    {block: "variables_set", fixed: {type: "set"}, fields: {VAR: "name"}, values: {VALUE: ["value", "m_textval"]}},
    {block: "m_setting_number", fixed: {type: "setting", kind: "number"}, fields: {VAR: "name", VALUE: "default"}},
    {block: "m_setting_text", fixed: {type: "setting", kind: "text"}, fields: {VAR: "name", VALUE: "default"}},
    {block: "m_setting_bool", fixed: {type: "setting", kind: "bool"}, fields: {VAR: "name", VALUE: "default"}},
    {block: "m_setting_position", fixed: {type: "setting", kind: "position"},
     fields: {VAR: "name", X: "default.0", Y: "default.1"}},
    {block: "m_stop", fixed: {type: "stop"}},
    {block: "m_run", fixed: {type: "run"}, fields: {MACRO: "macro"}},
    {block: "m_log", fixed: {type: "log"}, values: {MESSAGE: ["message", "m_textval"]}},
    {block: "m_use_events", fixed: {type: "use_events"}, fields: {MACRO: "macro"}},
    {block: "m_if", fixed: {type: "if"}, when: e => !e.else || !e.else.length,
     conds: {COND: "condition"}, stmts: {THEN: "then"}},
    {block: "m_if_else", fixed: {type: "if"}, when: e => e.else && e.else.length,
     conds: {COND: "condition"}, stmts: {THEN: "then", ELSE: "else"}},
    {block: "m_repeat_until", fixed: {type: "repeat_until"}, conds: {COND: "condition"}, stmts: {DO: "do"}},
    {block: "m_forever", fixed: {type: "forever"}, stmts: {DO: "do"}},
    {block: "m_screen", fixed: {type: "screen"}, fields: {SCREEN: "screen"}, stmts: {DO: "do"}},
  ];

  const ENDS = new Set(["m_stop", "m_forever"]);  // blocks nothing can go under
  const EVENT = {block: "m_event", fixed: {type: "event"}, conds: {COND: "condition"}, under: "do"};

  const CONDITIONS = [
    {block: "m_always", fixed: {condition: "always"}},
    {block: "m_text_visible", fixed: {condition: "text_visible"}, values: {TEXT: ["text", "m_textval"]}},
    {block: "m_button_visible", fixed: {condition: "button_visible"}, fields: {BUTTON: ["screen", "button"]}},
    {block: "m_number", fixed: {condition: "number"}, fields: {AREA: ["screen", "area"], OP: "op", VALUE: "value"}},
    {block: "m_text", fixed: {condition: "text"}, fields: {AREA: ["screen", "area"], OP: "op", VALUE: "value"}},
    {block: "m_compare", fixed: {condition: "compare"}, fields: {OP: "op"}, values: {A: ["of.0"], B: ["of.1", "m_numval"]}},
    {block: "variables_get", fixed: {reporter: "var"}, fields: {VAR: "name"}},
    {block: "m_and", fixed: {condition: "and"}, conds: {A: "of.0", B: "of.1"}},
    {block: "m_or", fixed: {condition: "or"}, conds: {A: "of.0", B: "of.1"}},
    {block: "m_not", fixed: {condition: "not"}, conds: {A: "of"}},
  ];

  const REPORTERS = [
    {block: "m_read_text", fixed: {reporter: "read_text"}, fields: {AREA: ["screen", "area"]}},
    {block: "m_read_number", fixed: {reporter: "read_number"}, fields: {AREA: ["screen", "area"]}},
    {block: "m_position_of_button", fixed: {reporter: "position_of"}, when: e => "button" in e,
     fields: {BUTTON: ["screen", "button"]}},
    {block: "m_position_of_text", fixed: {reporter: "position_of"}, when: e => !("button" in e),
     values: {TEXT: ["text", "m_textval"]}},
    {block: "m_add_position", fixed: {reporter: "add"}, when: isPositionAdd, values: {A: ["of.0"], B: ["of.1"]}},
    {block: "m_add", fixed: {reporter: "add"}, values: {A: ["of.0"], B: ["of.1"]}},
    {block: "variables_get", fixed: {reporter: "var"}, fields: {VAR: "name"}},
  ];

  // Whether a value is a position, as far as can be told without playing it
  function isPosition(value) {
    if (Array.isArray(value)) return value.length === 2 && value.every(isNumber);
    return isObject(value) && (value.reporter === "position_of" || isPositionAdd(value));
  }

  // Positions are added with the square "+" block, numbers with the round one
  function isPositionAdd(entry) {
    return entry.reporter === "add" && Array.isArray(entry.of) && entry.of.some(isPosition);
  }

  const BY_BLOCK = {};
  for (const spec of [EVENT, ...STATEMENTS, ...CONDITIONS, ...REPORTERS]) BY_BLOCK[spec.block] = spec;

  const isObject = v => v !== null && typeof v === "object" && !Array.isArray(v);
  const isNumber = v => typeof v === "number";
  const topKey = path => path.split(".")[0];

  function get(entry, path) {
    return path.split(".").reduce((v, key) => (v == null ? undefined : v[key]), entry);
  }

  function set(entry, path, value) {
    const keys = path.split(".");
    let at = entry;
    keys.slice(0, -1).forEach((key, i) => {
      if (at[key] == null) at[key] = /^\d+$/.test(keys[i + 1]) ? [] : {};
      at = at[key];
    });
    at[keys[keys.length - 1]] = value;
  }

  function find(specs, entry) {
    return isObject(entry) && specs.find(spec =>
      Object.entries(spec.fixed).every(([key, value]) => entry[key] === value) &&
      (!spec.when || spec.when(entry)));
  }

  // ------------------------------------------------------------ file -> blocks

  function macroToState(entries, game) {
    if (!Array.isArray(entries)) throw new Error("a macro file should be a list of commands");
    if (game) collect(entries, game, null);
    const ctx = {ids: new Map(), screen: null};
    const start = {type: "m_start", x: 40, y: 40, deletable: false};
    const isEvent = entry => Boolean(find([EVENT], entry));
    const isNote = entry => isObject(entry) && entry.type === "note" && typeof entry.text === "string";
    const isSize = entry => isObject(entry) && entry.type === "made_at";
    const chain = chainOf(entries.filter(entry => !isEvent(entry) && !isNote(entry) && !isSize(entry)), ctx);
    if (chain) start.next = chain;
    const events = entries.filter(isEvent).map(entry => toBlock(EVENT, entry, ctx));
    const variables = [...ctx.ids].map(([name, id]) => ({name, id}));
    // the editor moves them next to the blocks once they're drawn
    const notes = entries.filter(isNote).map((note, i) => ({text: note.text, x: 0, y: i, width: 240, height: 100}));
    return {blocks: {languageVersion: 0, blocks: [start, ...events]}, variables, workspaceComments: notes};
  }

  // Whether a block's comment is saved: blocks that are an entry of their own
  function canComment(blockType) {
    return Boolean(BY_BLOCK[blockType]) || blockType === "math_change";
  }

  // Adds the screens, buttons, readables and macros a file names to `game`'s
  // lists, so the dropdowns can show them even if they aren't in memory yet.
  // `screen` is the screen block's around it, if any
  function collect(value, game, screen) {
    if (Array.isArray(value)) return value.forEach(v => collect(v, game, screen));
    if (!isObject(value)) return;
    const add = (list, item) => {
      if (!list.some(old => JSON.stringify(old) === JSON.stringify(item))) list.push(item);
    };
    if (value.type === "screen" && typeof value.screen === "string") {
      add(game.screens, value.screen);
      screen = value.screen;
    }
    const on = typeof value.screen === "string" ? value.screen : screen;
    if (typeof on === "string" && typeof value.button === "string") add(game.buttons, [on, value.button]);
    if (typeof on === "string" && typeof value.area === "string") add(game.readables, [on, value.area]);
    if (value.type === "run" && typeof value.macro === "string") add(game.macros, value.macro);
    Object.values(value).forEach(v => collect(v, game, screen));
  }

  // The context for what's inside `block`: a screen block sets the screen
  function inside(spec, values, ctx) {
    return spec.block === "m_screen" ? {...ctx, screen: values.SCREEN} : ctx;
  }

  function chainOf(entries, ctx) {
    let next;
    for (const entry of [...entries].reverse()) {
      let block = statementBlock(entry, ctx);
      // forever and stop take nothing under them: one that has something (a file
      // written by hand) is kept as JSON, and saving says what's wrong
      if (next && ENDS.has(block.type)) block = raw("m_raw", entry);
      if (next) block.next = next;
      next = {block};
    }
    return next;
  }

  function statementBlock(entry, ctx) {
    const spec = find(STATEMENTS, entry);
    return spec ? toBlock(spec, entry, ctx) : raw("m_raw", entry);
  }

  function conditionBlock(entry, ctx) {
    const spec = find(CONDITIONS, entry);
    return spec ? toBlock(spec, entry, ctx) : raw("m_raw_value", entry);
  }

  function reporterBlock(value, ctx) {
    const spec = find(REPORTERS, value);
    return spec ? toBlock(spec, value, ctx) : raw("m_raw_value", value);
  }

  // A block that shows an entry it doesn't know as JSON, to keep it as it is
  function raw(type, entry) {
    return {type, fields: {JSON: JSON.stringify(entry)}};
  }

  function constantBlock(value) {
    if (typeof value === "string") return {type: "m_textval", fields: {TEXT: value}};
    if (isNumber(value)) return {type: "m_numval", fields: {NUM: value}};
    if (Array.isArray(value) && value.length === 2 && value.every(isNumber)) {
      return {type: "m_posval", fields: {X: value[0], Y: value[1]}};
    }
    return null;
  }

  function valueInput(value, shadow, ctx) {
    const constant = constantBlock(value);
    if (constant) return {shadow: constant};  // typed straight into the slot
    const input = {};
    if (shadow) input.shadow = {type: shadow};
    if (value !== undefined) input.block = reporterBlock(value, ctx);
    return Object.keys(input).length ? input : undefined;
  }

  function variableId(name, ctx) {
    name = String(name ?? "");
    if (!ctx.ids.has(name)) ctx.ids.set(name, `var:${name}`);
    return ctx.ids.get(name);
  }

  function toBlock(spec, entry, ctx) {
    const block = {type: spec.block};
    const fields = {}, inputs = {};
    const used = new Set(["comment", ...Object.keys(spec.fixed)]);

    for (const [name, key] of Object.entries(spec.fields || {})) {
      if (name === "VAR") {
        fields.VAR = {id: variableId(entry[key], ctx)};
        used.add(key);
      } else if (Array.isArray(key)) {
        fields[name] = key.map(k => entry[k] ?? (k === "screen" ? ctx.screen : null) ?? "").join("/");
        key.forEach(k => used.add(k));
      } else if (get(entry, key) !== undefined) {
        fields[name] = get(entry, key);
        used.add(topKey(key));
      }
    }
    for (const [name, [path, shadow]] of Object.entries(spec.values || {})) {
      used.add(topKey(path));
      const input = valueInput(get(entry, path), shadow, ctx);
      if (input) inputs[name] = input;
    }
    for (const [name, path] of Object.entries(spec.conds || {})) {
      used.add(topKey(path));
      const condition = get(entry, path);
      if (condition !== undefined) inputs[name] = {block: conditionBlock(condition, ctx)};
    }
    const inner = inside(spec, {SCREEN: entry.screen}, ctx);
    for (const [name, key] of Object.entries(spec.stmts || {})) {
      used.add(key);
      const chain = chainOf(Array.isArray(entry[key]) ? entry[key] : [], inner);
      if (chain) inputs[name] = chain;
    }

    if (spec.under) {
      used.add(spec.under);
      const chain = chainOf(Array.isArray(entry[spec.under]) ? entry[spec.under] : [], ctx);
      if (chain) block.next = chain;
    }

    const rest = Object.fromEntries(Object.entries(entry).filter(([key]) => !used.has(key)));
    if (spec.flat) {
      inputs[spec.flat] = {block: conditionBlock(rest, ctx)};
    } else if (Object.keys(rest).length) {
      block.data = JSON.stringify(rest);
    }
    if (typeof entry.comment === "string") block.icons = {comment: {text: entry.comment}};
    if (Object.keys(fields).length) block.fields = fields;
    if (Object.keys(inputs).length) block.inputs = inputs;
    return block;
  }

  // ------------------------------------------------------------ blocks -> file

  // The macro's entries, the id of the block each one is, and how many stacks
  // of blocks are lying around under no "when" (those aren't saved)
  function stateToMacro(state) {
    const top = (state.blocks && state.blocks.blocks) || [];
    const start = top.find(block => block.type === "m_start");
    const ctx = {names: new Map((state.variables || []).map(v => [v.id, v.name])), screen: null};
    const events = top.filter(block => block.type === "m_event");
    const blocks = [...stack(start && start.next), ...events];
    const notes = [...(state.workspaceComments || [])].filter(note => note.text)
      .sort((a, b) => a.y - b.y || a.x - b.x).map(note => ({type: "note", text: note.text}));
    return {entries: [...blocks.map(block => toEntry(block, ctx)), ...notes], ids: blocks.map(block => block.id),
            loose: top.length - events.length - (start ? 1 : 0)};
  }

  function stack(link) {
    const blocks = [];
    for (let block = link && link.block; block; block = block.next && block.next.block) blocks.push(block);
    return blocks;
  }

  function unchain(link, ctx) {
    return stack(link).map(block => toEntry(block, ctx));
  }

  function inputValue(input, ctx) {
    const block = input && (input.block || input.shadow);
    return block ? toEntry(block, ctx) : undefined;
  }

  function toEntry(block, ctx) {
    const f = block.fields || {};
    switch (block.type) {
      case "m_raw":
      case "m_raw_value":
        try { return JSON.parse(f.JSON); } catch { return f.JSON; }
      case "m_textval": return f.TEXT;
      case "m_numval":
      case "math_number": return f.NUM;
      case "m_posval": return [f.X, f.Y];
      case "math_change": {  // Blockly's own "change x by n": saved as set x to x + n
        const name = ctx.names.get(f.VAR && f.VAR.id) ?? "";
        const comment = block.icons && block.icons.comment && block.icons.comment.text;
        return {...(comment ? {comment} : {}), type: "set", name, value: {reporter: "add", of: [
          {reporter: "var", name}, inputValue((block.inputs || {}).DELTA, ctx) ?? 0]}};
      }
    }
    const spec = BY_BLOCK[block.type];
    const inputs = block.inputs || {};
    const entry = {};
    const comment = block.icons && block.icons.comment && block.icons.comment.text;
    if (comment) entry.comment = comment;
    Object.assign(entry, spec.fixed);

    for (const [name, key] of Object.entries(spec.fields || {})) {
      if (name === "VAR") {
        entry[key] = ctx.names.get(f.VAR && f.VAR.id) ?? "";
      } else if (Array.isArray(key)) {
        const parts = String(f[name] ?? "").split("/");
        key.forEach((k, i) => {
          if (k !== "screen" || parts[i] !== ctx.screen) entry[k] = parts[i] ?? "";
        });
      } else if (f[name] !== undefined) {
        set(entry, key, f[name]);
      }
    }
    for (const [name, [path]] of Object.entries(spec.values || {})) {
      const value = inputValue(inputs[name], ctx);
      if (value !== undefined) set(entry, path, value);
    }
    for (const [name, path] of Object.entries(spec.conds || {})) {
      const condition = inputValue(inputs[name], ctx);
      if (condition !== undefined) set(entry, path, condition);
    }
    const inner = inside(spec, f, ctx);
    for (const [name, key] of Object.entries(spec.stmts || {})) {
      entry[key] = unchain(inputs[name], inner);
    }
    if (spec.under) entry[spec.under] = unchain(block.next, ctx);
    if (spec.flat) Object.assign(entry, inputValue(inputs[spec.flat], ctx));
    if (block.data) Object.assign(entry, JSON.parse(block.data));
    return entry;
  }

  // The input holding an entry's list `key` ("then", "do"...), for finding
  // the block an error message points at
  function statementInput(blockType, key) {
    const stmts = (BY_BLOCK[blockType] || {}).stmts || {};
    return Object.keys(stmts).find(name => stmts[name] === key);
  }

  // One value block's entry, with every "screen" written out. `block` is
  // Blockly's saved JSON for it, `variables` the workspace's [{id, name}]
  function valueToEntry(block, variables) {
    return toEntry(block, {names: new Map(variables.map(v => [v.id, v.name])), screen: null});
  }

  Object.assign(exports, {macroToState, stateToMacro, statementInput, valueToEntry, canComment});
})(typeof module !== "undefined" ? module.exports : (window.MacroConvert = {}));
