// day-offset-card: wraps a day-span card (apexcharts-card with span.start: day)
// and puts a native HA heading above it with the same "‹ 📅 ⊙ ›" icon badges
// as the DAP price heading, to look at previous days. The chosen day is
// per-browser (not a shared helper).
//
//   type: custom:day-offset-card
//   heading: Напруга: мережа та стабілізована
//   icon: mdi:sine-wave
//   badge_entity: sensor.x   # any existing entity; badges need one to render
//   history_days: 5          # recorder purge_keep_days; older days use statistics
//   max_days: 730
//   card: { type: custom:apexcharts-card, span: {start: day}, ... }
//
// For days older than history_days, every series without a data_generator gets
// `statistics: {type: mean, period: hour}` instead of group_by; series with a
// data_generator must handle old ranges themselves (they get `start`/`end`);
// group_by is dropped there too.
const WD = ["нд", "пн", "вт", "ср", "чт", "пт", "сб"];
const pad = (n) => String(n).padStart(2, "0");
const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());

// Opens HA's own calendar popover (the one the Energy period selector uses)
// over `anchor`; calls onPick(Date) with the tapped day. Relies on HA
// frontend internals (date-range-picker > calendar-range, _closePicker):
// re-check after HA updates if the calendar stops picking.
let openPicker = null;
async function openDayPicker(anchor, day, onPick) {
  if (openPicker) openPicker.remove();
  const root = anchor.getRootNode();
  const p = document.createElement("ha-date-range-picker");
  p.minimal = true;
  p.ranges = false;
  p.startDate = midnight(day);
  p.endDate = new Date(midnight(day).getTime() + 86399000);
  const r = anchor.getBoundingClientRect();
  p.style.cssText = `position:fixed;left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px;z-index:5`;
  (root instanceof ShadowRoot ? root : document.body).appendChild(p);
  openPicker = p;
  await p.updateComplete;
  const st = document.createElement("style");
  st.textContent = "#field { opacity: 0; width: 100%; height: 100%; }";
  p.shadowRoot.appendChild(st);
  // Open after the current click has finished, or its light-dismiss closes it.
  await new Promise((r) => setTimeout(r, 50));
  p.open();
  // It is a range calendar; one tap on a day is enough here, so take the
  // range start (a UTC-midnight Date) and close.
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 50));
    const drp = p.shadowRoot.querySelector("date-range-picker");
    const cal = drp && drp.shadowRoot && drp.shadowRoot.querySelector("calendar-range");
    if (!cal) continue;
    cal.addEventListener("rangestart", (ev) => {
      const d = ev.detail;
      onPick(new Date(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
      p._closePicker();
    });
    break;
  }
  // Remove once the popover has closed.
  const t = setInterval(() => {
    if (p._opened || p._pickerWrapperOpen) return;
    clearInterval(t);
    p.remove();
    if (openPicker === p) openPicker = null;
  }, 500);
}

// Any heading badge with tap_action {action: fire-dom-event, date_pick_entity: input_datetime.x}
// gets the same calendar; the chosen day (not later than today) goes to that helper.
if (!window.__dayPickerListener) {
  window.__dayPickerListener = true;
  window.addEventListener("ll-custom", (ev) => {
    const ent = ev.detail && ev.detail.date_pick_entity;
    if (!ent) return;
    const hass = document.querySelector("home-assistant").hass;
    const cur = hass.states[ent] && hass.states[ent].state;
    const day = cur && /^\d{4}-\d\d-\d\d/.test(cur) ? new Date(cur.slice(0, 10) + "T00:00") : new Date();
    openDayPicker(ev.composedPath()[0], day, (d) => {
      const today = midnight(new Date());
      hass.callService("input_datetime", "set_datetime", { entity_id: ent, date: iso(d > today ? today : d) });
    });
  });
}

class DayOffsetCard extends HTMLElement {
  setConfig(config) {
    if (!config.card) throw new Error("card is required");
    if (!config.badge_entity) throw new Error("badge_entity is required");
    this._config = config;
    this._days = 0;
    if (!this._root) this._build();
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (this._heading) this._heading.hass = hass;
    if (this._inner) this._inner.hass = hass;
  }

  getCardSize() {
    return 9;
  }

  _build() {
    this._root = this.attachShadow({ mode: "open" });
    this._root.innerHTML = `
      <style>
        :host { display: block; }
        [hidden] { display: none !important; }
        .head { position: relative; margin-bottom: 8px; }
        .note { text-align: center; font-size: 12px; padding-top: 4px;
                color: var(--secondary-text-color); }
      </style>
      <div class="head"><div id="heading"></div></div>
      <div id="card"></div>
      <div class="note" id="note" hidden>Погодинні середні (детальна історія зберігається 5 днів)</div>`;
    // Badges use tap_action fire-dom-event, which bubbles up as ll-custom.
    this._root.getElementById("heading").addEventListener("ll-custom", (ev) => {
      ev.stopPropagation();
      const nav = ev.detail && ev.detail.day_nav;
      if (nav === "pick") {
        openDayPicker(ev.composedPath()[0], this._day(), (d) =>
          this._setDays(Math.round((midnight(new Date()) - d) / 86400000)));
      } else if (nav === "today") this._setDays(0);
      else if (typeof nav === "number") this._setDays(this._days - nav);
    });
  }

  _midnight(d) {
    return new Date(d.getFullYear(), d.getMonth(), d.getDate());
  }

  _day() {
    const d = this._midnight(new Date());
    d.setDate(d.getDate() - this._days);
    return d;
  }

  _setDays(n) {
    n = Math.max(0, Math.min(this._config.max_days ?? 730, n));
    if (n === this._days) return;
    this._days = n;
    this._render();
  }

  _useStats() {
    return this._days >= (this._config.history_days ?? 5);
  }

  _headingConfig() {
    const d = this._day();
    const badge = (icon, nav) => ({
      type: "entity", entity: this._config.badge_entity, icon,
      show_state: false, show_icon: true,
      tap_action: { action: "fire-dom-event", day_nav: nav },
    });
    const when = this._days === 0 ? "" : ` · ${WD[d.getDay()]}, ${pad(d.getDate())}.${pad(d.getMonth() + 1)}`;
    return {
      type: "heading", heading_style: "title",
      heading: (this._config.heading || "") + when,
      icon: this._config.icon,
      badges: [
        badge("mdi:chevron-left", -1),
        badge("mdi:calendar", "pick"),
        badge("mdi:calendar-today", "today"),
        badge("mdi:chevron-right", 1),
      ],
    };
  }

  _innerConfig() {
    const c = JSON.parse(JSON.stringify(this._config.card));
    if (c.header) delete c.header.title; // title lives in the heading
    if (this._days === 0) return c;
    c.span = { ...(c.span || {}), offset: `-${this._days}d` };
    if (c.now) c.now = { ...c.now, show: false };
    // Header shows current values, meaningless for a past day.
    if (c.header) c.header = { ...c.header, show: false };
    if (this._useStats()) {
      c.series = (c.series || []).map((s) => {
        const { group_by, ...rest } = s;
        if (s.data_generator) return rest;
        return { ...rest, statistics: { type: "mean", period: "hour", align: "start" } };
      });
    }
    return c;
  }

  async _render() {
    this._root.getElementById("note").hidden = !this._useStats();
    const token = (this._token = (this._token || 0) + 1);
    const helpers = await window.loadCardHelpers();
    if (token !== this._token) return;
    const heading = helpers.createCardElement(this._headingConfig());
    const inner = helpers.createCardElement(this._innerConfig());
    if (this._hass) { heading.hass = this._hass; inner.hass = this._hass; }
    this._root.getElementById("heading").replaceChildren(heading);
    this._root.getElementById("card").replaceChildren(inner);
    this._heading = heading;
    this._inner = inner;
  }
}

customElements.define("day-offset-card", DayOffsetCard);
window.customCards = window.customCards || [];
window.customCards.push({ type: "day-offset-card", name: "Day offset card",
  description: "Adds previous-day navigation to a day-span chart" });
