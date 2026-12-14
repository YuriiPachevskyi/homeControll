// ac-temp-more-info: on the Home dashboard the AC rows are input_select rows
// (input_select.<room>_ac) whose "current→target °" text and status dot are
// card_mod ::before/::after pseudo-elements at the row end. Pseudo-elements
// cannot have their own handlers, so a click landing on the row element itself
// to the right of the dropdown opens more-info of the matching climate entity
// (climate.<room>_ac) straight on its History view (current + target temp graph).
const AC_RE = /^input_select\.(.+_ac)$/;

document.addEventListener(
  "click",
  (ev) => {
    const row = ev.composedPath()[0];
    if (!row || row.localName !== "hui-generic-entity-row") return;
    const entity = row.config && row.config.entity;
    const m = entity && entity.match(AC_RE);
    if (!m) return;
    const select = row.querySelector("ha-select");
    if (select && ev.clientX <= select.getBoundingClientRect().right) return;
    ev.stopPropagation();
    row.dispatchEvent(
      new CustomEvent("hass-more-info", {
        detail: { entityId: `climate.${m[1]}`, view: "history" },
        bubbles: true,
        composed: true,
      })
    );
  },
  true
);
