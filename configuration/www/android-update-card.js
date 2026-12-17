// custom:android-update-card — the family Android apps (sensor.android_update_<app>, pushed by the Mac's
// android-youtube/ha-update.sh) as a table, styled like custom:youtube-sideload-card: the app icon on the left
// is the rebuild button (input_button.android_update_<app>, packages/android_update.yaml; asks first) and shows
// the status (green up to date, yellow a new release, blue building, red failed, grey no data; the status text
// is its tooltip). Under the table: a failed build's message in red, then the progress/result notes
// (notifications youtube_android_<app> in sensor.youtube_resign_progress; ✅ hidden after 2 min, others after a day).
// Source: ~/work/youtube-family/android-youtube/ha/android-update-card.js on the Mac; HA /config/www/.
//
//   type: custom:android-update-card
(() => {
  const APPS = [
    { slug: "rvx", name: "YouTube + YT Music", icon: "mdi:youtube" },
    { slug: "lampa", name: "Lampa", icon: "mdi:movie-open-play" },
  ];
  const LABELS = {
    ok: "✅ Актуально",
    update: "🆕 Є нова версія",
    building: "⏳ Збирається",
    error: "❌ Помилка збірки",
  };
  const COLORS = {
    ok: "var(--success-color)",
    update: "var(--warning-color)",
    building: "var(--info-color, var(--primary-color))",
    error: "var(--error-color)",
  };

  const esc = (s) =>
    String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  const ago = (ts) => {
    const d = new Date(ts);
    if (!ts || isNaN(d)) return "—";
    const m = Math.floor((Date.now() - d) / 60000);
    if (m < 2) return "щойно";
    if (m < 60) return `${m} хв тому`;
    if (m < 1440) return `${Math.floor(m / 60)} год тому`;
    return `${Math.floor(m / 1440)} дн тому`;
  };

  const dur = (sec) => {
    sec = Math.max(0, Math.round(sec));
    return sec < 60 ? `${sec} с` : `${Math.floor(sec / 60)} хв ${String(sec % 60).padStart(2, "0")} с`;
  };
  const STEP_ICONS = { pending: "⚪", running: "🔄", ok: "✅", error: "❌", skip: "⏭️" };

  // Steps of the running / last build: one line each, with how long it took (or runs so far)
  const stepsHtml = (steps) =>
    (steps || [])
      .map((st) => {
        const now = Date.now() / 1000;
        const time = st.state === "running" ? dur(now - st.start) : st.start && st.end && st.state !== "skip" ? dur(st.end - st.start) : "";
        const text = st.state === "pending" ? "очікує" : st.state === "skip" ? "пропущено" : "";
        return `<div class="step ${st.state}">${STEP_ICONS[st.state] || "•"} ${esc(st.title)}${time ? ` · ${time}` : ""}${
          st.info ? ` · ${esc(st.info)}` : text ? ` · ${text}` : ""}</div>`;
      })
      .join("");

  class AndroidUpdateCard extends HTMLElement {
    connectedCallback() {
      // tick the running step's clock while something builds
      this._timer = setInterval(() => {
        if (this._hass && APPS.some((a) => this._hass.states[`sensor.android_update_${a.slug}`]?.state === "building")) this._render();
      }, 5000);
    }

    disconnectedCallback() {
      clearInterval(this._timer);
    }

    setConfig(config) {
      this._config = config;
      this._key = undefined;
    }

    set hass(hass) {
      this._hass = hass;
      const ids = [...APPS.map((a) => `sensor.android_update_${a.slug}`), "sensor.youtube_resign_progress"];
      const key = JSON.stringify(ids.map((id) => hass.states[id])) + Math.floor(Date.now() / 60000);
      if (key === this._key) return;
      this._key = key;
      this._render();
    }

    getCardSize() {
      return APPS.length + 2;
    }

    _render() {
      if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      const states = this._hass.states;
      const rows = APPS.map((app) => {
        const s = states[`sensor.android_update_${app.slug}`];
        const a = s?.attributes || {};
        const label = LABELS[s?.state] || "❔ Немає даних (MacBook не на зв'язку)";
        // short columns: versions only; for RVX the app versions go to a line under the row
        const upText = a.upstream_version ? `${a.upstream_version}${a.upstream.match(/\((\d{4})-(\d\d)-(\d\d)\)/) ? ` (${RegExp.$3}.${RegExp.$2})` : ""}` : a.upstream;
        const upstream = a.url ? `<a href="${esc(a.url)}" target="_blank" rel="noreferrer">${esc(upText)}</a>` : esc(upText || "—");
        // steps: while building, after a failure, or for a day after the last run
        const recent = a.last_run && Date.now() - new Date(a.last_run) < 86400000;
        const steps = s?.state === "building" || s?.state === "error" || recent ? stepsHtml(a.steps) : "";
        const detail = [String(a.ours || "").includes(": ") ? `патчі RVX · ${a.ours.split(": ")[1]}` : "", a.note ? `⚠️ ${a.note}` : ""]
          .filter(Boolean).join("<br>");
        return `
          <tr>
            <td class="name">
              <ha-icon-button data-slug="${app.slug}" data-name="${esc(app.name)}" style="color: ${COLORS[s?.state] || "var(--disabled-text-color)"}"
                label="${esc(label)} · натисни, щоб перезібрати">
                <ha-icon icon="${app.icon}"></ha-icon>
              </ha-icon-button>
              ${esc(app.name)}
            </td>
            <td>${esc(a.ours_version || a.ours || "—")}</td>
            <td>${upstream}</td>
            <td>${esc(label)}</td>
          </tr>
          ${detail ? `<tr class="sub"><td class="pad" colspan="4">${esc(detail).replace(/&lt;br&gt;/g, "<br>")}</td></tr>` : ""}
          ${steps ? `<tr class="sub"><td class="pad steps" colspan="4">${steps}</td></tr>` : ""}`;
      }).join("");
      const errors = APPS.map((app) => states[`sensor.android_update_${app.slug}`])
        .filter((s) => s?.state === "error" && s.attributes.last_result)
        .map((s) => `<div><b>${esc(s.attributes.friendly_name)}</b> (${ago(s.attributes.last_run)}): ${esc(s.attributes.last_result)}</div>`)
        .join("");
      const notes = Object.entries(states["sensor.youtube_resign_progress"]?.attributes.notes || {})
        .filter(([id, n]) => {
          const age = Date.now() - new Date(n.at);
          return id.startsWith("youtube_android_") && age < 86400000 && !(String(n.message).startsWith("✅") && age > 120000);
        })
        .map(([, n]) => `<div><b>${esc(String(n.title || "").replace("📦", "").trim())}</b>: ${esc(n.message)} <small>(${ago(n.at)})</small></div>`)
        .join("");
      const runs = APPS.map((app) => {
        const a = states[`sensor.android_update_${app.slug}`]?.attributes || {};
        return a.last_run ? `${esc(app.name)}: ${ago(a.last_run)}` : "";
      }).filter(Boolean).join(" · ");
      this.shadowRoot.innerHTML = `
        <style>
          .wrap { overflow-x: auto; padding: 8px 8px 0 8px; }
          table { border-collapse: collapse; width: 100%; }
          th, td { text-align: left; padding: 6px 12px 6px 0; white-space: nowrap; }
          th { font-weight: 500; color: var(--secondary-text-color); font-size: 13px;
               border-bottom: 1px solid var(--divider-color); }
          tr:not(.sub) + tr:not(.sub) td { border-top: 1px solid var(--divider-color); }
          tr.sub td.pad { padding-left: 56px; }
          td.steps { padding-bottom: 8px; line-height: 20px; }
          .step.running { color: var(--primary-text-color); font-weight: 500; }
          .step.error { color: var(--error-color); }
          .step.pending, .step.skip { opacity: 0.6; }
          tr.sub td { padding-top: 0; font-size: 12px; color: var(--secondary-text-color); white-space: normal; }
          td.name { font-weight: 500; padding-top: 0; padding-bottom: 0; }
          th:first-child { padding-left: 8px; }
          td.name ha-icon-button { vertical-align: middle; margin-right: 2px; }
          a { color: var(--primary-color); text-decoration: none; }
          .notes { padding: 8px 16px 0; line-height: 20px; white-space: pre-line; }
          .errors { padding: 8px 16px 0; line-height: 20px; color: var(--error-color); white-space: pre-line; }
          .note { padding: 8px 16px 12px; font-size: 12px; color: var(--secondary-text-color); line-height: 18px; }
        </style>
        <ha-card>
          <div class="wrap">
            <table>
              <thead><tr><th>Апка</th><th>У нас</th><th>GitHub</th><th>Статус</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
          ${errors ? `<div class="errors">${errors}</div>` : ""}
          ${notes ? `<div class="notes">${notes}</div>` : ""}
          <div class="note">
            ${runs ? `Остання збірка: ${runs}<br>` : ""}
            Щоб перезібрати й розкласти по фідах і шарах: натисни іконку апки (збирає MacBook; якщо нового нічого, нічого не робить)
          </div>
        </ha-card>`;
      this.shadowRoot.querySelectorAll("ha-icon-button").forEach((btn) => {
        btn.addEventListener("click", () => {
          if (!confirm(`Перезібрати ${btn.dataset.name} і розкласти по фідах і шарах?`)) return;
          this._hass.callService("input_button", "press", { entity_id: `input_button.android_update_${btn.dataset.slug}` });
        });
      });
    }
  }

  customElements.define("android-update-card", AndroidUpdateCard);

  // custom:android-devices-card: which family device runs which version (sensor.android_devices, pushed within a
  // minute by rpi5 ~/.local/bin/android-devices.py, source android-devices.py next to this file). Green = the newest
  // published build, yellow = older; "≈" = judged by the last download, the app itself has not reported yet.
  class AndroidDevicesCard extends HTMLElement {
    setConfig(config) {
      this._config = config;
      this._key = undefined;
    }

    set hass(hass) {
      this._hass = hass;
      const key = JSON.stringify(hass.states["sensor.android_devices"]) + Math.floor(Date.now() / 60000);
      if (key === this._key) return;
      this._key = key;
      this._render();
    }

    getCardSize() {
      return (this._hass?.states["sensor.android_devices"]?.attributes.devices || []).length + 2;
    }

    _cell(a) {
      if (!a) return `<td class="none">—</td>`;
      const opened = `востаннє відкрито ${ago(a.seen)}`;
      if (!a.version) return `<td class="none" title="${esc(opened)}">невідомо</td>`;
      const tip = [a.ok ? "Найновіша збірка" : "Є новіша збірка", a.approx ? "за останнім скачуванням або датою встановлення" : "версію повідомила апка", opened].join(" · ");
      return `<td class="${a.ok ? "ok" : "old"}" title="${esc(tip)}">${a.approx ? "≈ " : ""}${esc(a.version)}${
        a.patches ? `<div class="small">патчі ${esc(a.patches)}</div>` : ""}</td>`;
    }

    _render() {
      if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      const at = this._hass.states["sensor.android_devices"]?.attributes || {};
      const rows = (at.devices || []).map((d) => `
          <tr>
            <td class="name"><div class="dev"><ha-icon icon="${esc(d.icon)}"></ha-icon><div>${esc(d.who || "Невідомо чий")}<div class="small">${esc(d.device)}</div></div></div></td>
            ${["youtube", "music", "lampa"].map((k) => this._cell(d.apps[k])).join("")}
            <td>${ago(d.seen)}</td>
          </tr>`).join("");
      this.shadowRoot.innerHTML = `
        <style>
          .wrap { overflow-x: auto; padding: 8px 8px 0 8px; }
          table { border-collapse: collapse; width: 100%; }
          th, td { text-align: left; padding: 6px 12px 6px 0; white-space: nowrap; }
          th { font-weight: 500; color: var(--secondary-text-color); font-size: 13px;
               border-bottom: 1px solid var(--divider-color); }
          tr + tr td { border-top: 1px solid var(--divider-color); }
          th:first-child, td.name { padding-left: 8px; }
          .dev { font-weight: 500; display: flex; align-items: center; gap: 12px; }
          td.name ha-icon { color: var(--secondary-text-color); }
          .small { font-size: 12px; font-weight: 400; color: var(--secondary-text-color); }
          td.ok { color: var(--success-color); }
          td.old { color: var(--warning-color); }
          td.none { color: var(--disabled-text-color); }
          .note { padding: 8px 16px 12px; font-size: 12px; color: var(--secondary-text-color); line-height: 18px; }
        </style>
        <ha-card>
          <div class="wrap">
            <table>
              <thead><tr><th>Пристрій</th><th>YouTube</th><th>YT Music</th><th>Lampa</th><th>Востаннє</th></tr></thead>
              <tbody>${rows || `<tr><td colspan="5" class="none">Немає даних (rpi5 ще не надіслав)</td></tr>`}</tbody>
            </table>
          </div>
          <div class="note">
            Зелене: найновіша збірка, жовте: є новіша (апка запропонує її, коли її відкриють)<br>
            ≈ версія за останнім скачуванням, а не зі слів самої апки
          </div>
        </ha-card>`;
    }
  }

  customElements.define("android-devices-card", AndroidDevicesCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "android-update-card", name: "Android update card" });
  window.customCards.push({ type: "android-devices-card", name: "Android devices card" });
})();
