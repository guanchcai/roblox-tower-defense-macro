// In-page alert/confirm/prompt: the browser's show mid-window, under Roblox.
// They show in dialog.at(element), or the whole page.
//
//   await dialog.alert("Done")
//   await dialog.confirm("Delete it?", "Delete")   true or false
//   await dialog.prompt("Name:", "start")          what's typed, or null
"use strict";

const dialog = (() => {
  let place = null;
  const STYLE = `
    .dialogShade { position: fixed; inset: 0; z-index: 1000; display: grid; place-items: center;
                   background: rgba(0, 0, 0, 0.3); }
    .dialogShade.inside { position: absolute; }
    .dialogBox { background: white; color: black; padding: 14px; border-radius: 8px; min-width: 260px;
                 max-width: min(440px, 90%); box-shadow: 0 6px 24px rgba(0, 0, 0, 0.3);
                 font: 14px system-ui, sans-serif; }
    .dialogBox p { margin: 0 0 12px; white-space: pre-wrap; }
    .dialogBox input { width: 100%; box-sizing: border-box; margin-bottom: 12px; font: inherit; padding: 4px 6px; }
    .dialogBox .dialogButtons { display: flex; justify-content: flex-end; gap: 8px; }`;

  const make = (tag, properties = {}, ...children) => {
    const made = Object.assign(document.createElement(tag), properties);
    made.append(...children);
    return made;
  };

  // Enter is OK, Esc is Cancel (null)
  function open(message, {value = null, ok = "OK", cancel = "Cancel"} = {}) {
    if (!document.getElementById("dialogStyle")) {
      document.head.append(make("style", {id: "dialogStyle", textContent: STYLE}));
    }
    const box = value === null ? null : make("input", {value, spellcheck: false});
    const okButton = make("button", {textContent: ok});
    const cancelButton = cancel && make("button", {textContent: cancel});
    const shade = make("div", {className: place ? "dialogShade inside" : "dialogShade"},
                       make("div", {className: "dialogBox"}, make("p", {textContent: message}),
                            ...(box ? [box] : []),
                            make("div", {className: "dialogButtons"}, ...(cancel ? [cancelButton] : []), okButton)));
    const before = document.activeElement;
    (place || document.body).append(shade);
    return new Promise(resolve => {
      const close = answer => {
        shade.remove();
        document.removeEventListener("keydown", keys, true);
        if (before && before.focus) before.focus();
        resolve(answer);
      };
      const keys = event => {
        if (event.key === "Enter") close(box ? box.value : true);
        else if (event.key === "Escape") close(null);
        else return;
        event.preventDefault();
        event.stopPropagation();  // or Esc would also act in the page
      };
      document.addEventListener("keydown", keys, true);
      okButton.onclick = () => close(box ? box.value : true);
      if (cancel) cancelButton.onclick = () => close(null);
      if (box) box.select(); else okButton.focus();
    });
  }

  return {
    at(element) {
      place = element;
      if (getComputedStyle(element).position === "static") element.style.position = "relative";
    },
    alert: message => open(message, {cancel: null}).then(() => undefined),
    confirm: (message, ok = "OK") => open(message, {ok}).then(answer => answer === true),
    prompt: (message, value = "") => open(message, {value}),
  };
})();
