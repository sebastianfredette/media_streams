/**
 * Media Streams card for Home Assistant.
 * Served and registered automatically by the media_streams integration.
 */
const CARD_VERSION = "1.0.0";

const TYPE_ICONS = {
  movie: "mdi:movie-open-outline",
  episode: "mdi:television-classic",
  track: "mdi:music-note",
  live: "mdi:broadcast",
  video: "mdi:filmstrip",
  other: "mdi:play-circle-outline",
};
const SERVER_LABELS = { plex: "Plex", jellyfin: "Jellyfin" };
const METHOD_LABELS = { transcode: "Transcode", direct_stream: "Direct Stream", direct_play: "Direct Play" };

const fmtTime = (secs) => {
  if (secs == null || !isFinite(secs)) return "";
  secs = Math.max(0, Math.floor(secs));
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  const s = String(secs % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
};

const el = (tag, cls, parent) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (parent) parent.appendChild(node);
  return node;
};

const setText = (node, text) => {
  text = text ?? "";
  if (node.textContent !== text) node.textContent = text;
  node.hidden = text === "";
};

const STYLE = `
  :host { display: block; }
  [hidden] { display: none !important; }
  ha-card { overflow: hidden; }
  .header {
    display: flex; align-items: center; gap: 12px;
    padding: 14px 16px 10px;
  }
  .header .title {
    flex: 1; min-width: 0;
    font-size: var(--ha-card-header-font-size, 1.15rem); font-weight: 500;
    color: var(--ha-card-header-color, var(--primary-text-color));
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .summary { font-size: 0.85rem; color: var(--secondary-text-color); white-space: nowrap; }
  .summary b { color: var(--primary-text-color); font-weight: 600; }
  .header.no-title { padding-bottom: 4px; }
  .list { display: flex; flex-direction: column; padding: 0 8px 8px; }
  .empty {
    display: flex; align-items: center; gap: 10px;
    padding: 4px 16px 16px; color: var(--secondary-text-color); font-size: 0.9rem;
  }
  .empty ha-icon { --mdc-icon-size: 20px; opacity: 0.7; }
  .warning { padding: 4px 16px 16px; color: var(--warning-color, #ffa600); font-size: 0.9rem; }

  .row {
    display: grid; grid-template-columns: auto 1fr; gap: 12px;
    padding: 8px; border-radius: 12px; cursor: pointer;
    transition: background-color 120ms ease;
  }
  .row:hover { background: var(--secondary-background-color, rgba(127,127,127,0.08)); }
  .row:focus-visible { outline: 2px solid var(--primary-color); outline-offset: -2px; }
  .row.paused .art { filter: grayscale(0.6) brightness(0.85); }

  .art {
    position: relative; width: 52px; height: 78px; border-radius: 6px; overflow: hidden; align-self: center;
    background: var(--secondary-background-color, rgba(127,127,127,0.15));
    display: flex; align-items: center; justify-content: center; flex-shrink: 0;
    color: var(--secondary-text-color); transition: filter 200ms ease;
  }
  .row.square .art { height: 52px; }
  .art img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
  .art ha-icon { --mdc-icon-size: 24px; }
  .art .state-icon {
    position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
    background: rgba(0,0,0,0.35); color: #fff;
  }
  :host(.no-art) .art { display: none; }
  :host(.no-art) .row { grid-template-columns: 1fr; }

  .body { min-width: 0; display: flex; flex-direction: column; gap: 2px; justify-content: center; }
  .line1 { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
  .name {
    flex: 1; min-width: 0; font-weight: 500; color: var(--primary-text-color);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .sub, .who {
    font-size: 0.85rem; color: var(--secondary-text-color);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .who { display: flex; align-items: center; gap: 6px; }
  .who .user { color: var(--primary-text-color); font-weight: 500; }
  .who .dot { opacity: 0.5; }
  .who .rest { overflow: hidden; text-overflow: ellipsis; }

  .badges { display: flex; gap: 4px; flex-shrink: 0; }
  .badge {
    font-size: 0.7rem; font-weight: 600; line-height: 1; letter-spacing: 0.02em;
    padding: 3px 6px; border-radius: 6px; white-space: nowrap;
    color: var(--secondary-text-color);
    background: var(--secondary-background-color, rgba(127,127,127,0.15));
  }
  .badge.transcode {
    color: var(--warning-color, #ffa600);
    background: color-mix(in srgb, var(--warning-color, #ffa600) 16%, transparent);
  }
  .badge.server {
    color: var(--primary-color);
    background: color-mix(in srgb, var(--primary-color) 14%, transparent);
  }

  .progress { display: flex; align-items: center; gap: 8px; margin-top: 4px; }
  .bar {
    flex: 1; height: 4px; border-radius: 2px; overflow: hidden;
    background: var(--divider-color, rgba(127,127,127,0.25));
  }
  .fill {
    height: 100%; width: 0; border-radius: 2px; background: var(--primary-color);
    transition: width 1s linear;
  }
  .row.paused .fill { background: var(--disabled-text-color, var(--secondary-text-color)); }
  .row.transcoding .fill { background: var(--warning-color, #ffa600); }
  .time {
    font-size: 0.75rem; color: var(--secondary-text-color);
    font-variant-numeric: tabular-nums; white-space: nowrap;
  }
`;

class MediaStreamsCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._rows = new Map();
    this._states = [];
    this._sessions = [];
    this._timer = null;
  }

  static getConfigElement() {
    return document.createElement("media-streams-card-editor");
  }

  static getStubConfig() {
    return { title: "Now Playing" };
  }

  setConfig(config) {
    // Older versions used one key per server; fold them into `entities`.
    const legacy = [config.plex_entity, config.jellyfin_entity].filter(Boolean);
    const entities = config.entities ?? (legacy.length ? legacy : null);
    this._config = {
      title: "Now Playing",
      hide_when_empty: false,
      show_artwork: true,
      show_progress: true,
      ...config,
      entities: entities ? [].concat(entities).map((e) => (typeof e === "string" ? e : e.entity)) : null,
    };
    this._built = false;
    this._states = [];
    if (this._hass) this.hass = this._hass;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    const ids = this._entityIds(hass);
    const states = ids.map((id) => hass.states[id]);
    this._ids = ids;
    // `hass` is set on every state change in Home Assistant; skip the ones that aren't ours.
    if (this._built && states.length === this._states.length && states.every((s, i) => s === this._states[i])) {
      return;
    }
    this._states = states;
    this._render();
  }

  connectedCallback() {
    this._startTimer();
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    this._timer = null;
  }

  getCardSize() {
    return 1 + Math.ceil((this._sessions.length || 1) * 1.5);
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  _entityIds(hass) {
    if (this._config.entities) return this._config.entities;
    // No entities configured: use every Media Streams server sensor.
    return Object.keys(hass.states)
      .filter((id) => id.startsWith("sensor.") && Array.isArray(hass.states[id].attributes.sessions) && hass.states[id].attributes.server_type)
      .sort();
  }

  _build() {
    const root = this.shadowRoot;
    root.innerHTML = "";
    el("style", null, root).textContent = STYLE;
    const card = el("ha-card", null, root);
    this._header = el("div", "header", card);
    this._title = el("div", "title", this._header);
    this._summary = el("div", "summary", this._header);
    this._empty = el("div", "empty", card);
    const icon = el("ha-icon", null, this._empty);
    icon.icon = "mdi:television-off";
    el("span", null, this._empty).textContent = "Nothing playing";
    this._warning = el("div", "warning", card);
    this._list = el("div", "list", card);
    this._rows.clear();
    this.classList.toggle("no-art", !this._config.show_artwork);
    this._built = true;
  }

  _render() {
    if (!this._built) this._build();
    const config = this._config;

    const missing = [];
    const sessions = [];
    const serverTypes = new Set();
    for (const [i, stateObj] of this._states.entries()) {
      const entityId = this._ids[i];
      if (!stateObj) {
        missing.push(entityId);
        continue;
      }
      if (!Array.isArray(stateObj.attributes.sessions)) {
        if (stateObj.state !== "unavailable") missing.push(entityId);
        continue;
      }
      serverTypes.add(stateObj.attributes.server_type);
      for (const s of stateObj.attributes.sessions) {
        sessions.push({ ...s, _key: `${entityId}|${s.id}`, _entity: entityId, _server: stateObj.attributes.server_type });
      }
    }
    // Merge servers into one list ordered by start time, so nothing reshuffles.
    sessions.sort((a, b) => (a.started < b.started ? -1 : a.started > b.started ? 1 : a._key < b._key ? -1 : 1));
    this._sessions = sessions;
    const multiServer = serverTypes.size > 1;

    // Header
    const showTitle = !!config.title;
    setText(this._title, config.title || "");
    this._header.classList.toggle("no-title", !showTitle);
    const playing = sessions.filter((s) => s.state !== "paused").length;
    const paused = sessions.length - playing;
    const parts = [];
    if (playing) parts.push(`<b>${playing}</b> playing`);
    if (paused) parts.push(`<b>${paused}</b> paused`);
    this._summary.innerHTML = parts.join(" · ");
    this._header.hidden = !showTitle && !parts.length;

    setText(this._warning, missing.length ? `Not a Media Streams sensor or not found: ${missing.join(", ")}` : "");
    this._empty.hidden = sessions.length > 0;
    this.hidden = !!config.hide_when_empty && sessions.length === 0 && !missing.length;
    this.style.display = this.hidden ? "none" : "";

    // Rows: update in place, keyed by session, so artwork doesn't reload and nothing flickers.
    const keep = new Set(sessions.map((s) => s._key));
    for (const [key, row] of this._rows) {
      if (!keep.has(key)) {
        row.root.remove();
        this._rows.delete(key);
      }
    }
    sessions.forEach((s, index) => {
      let row = this._rows.get(s._key);
      if (!row) {
        row = this._createRow(s);
        this._rows.set(s._key, row);
      }
      this._updateRow(row, s, multiServer);
      if (this._list.children[index] !== row.root) {
        this._list.insertBefore(row.root, this._list.children[index] ?? null);
      }
    });

    this._tick();
  }

  _createRow(s) {
    const root = el("div", "row");
    root.tabIndex = 0;
    root.setAttribute("role", "button");
    const art = el("div", "art", root);
    const icon = el("ha-icon", null, art);
    const img = el("img", null, art);
    img.loading = "lazy";
    img.alt = "";
    img.addEventListener("error", () => (img.hidden = true));
    img.addEventListener("load", () => (img.hidden = false));
    const stateIcon = el("div", "state-icon", art);
    const stateHa = el("ha-icon", null, stateIcon);
    stateHa.icon = "mdi:pause";

    const body = el("div", "body", root);
    const line1 = el("div", "line1", body);
    const name = el("div", "name", line1);
    const badges = el("div", "badges", line1);
    const quality = el("span", "badge", badges);
    const method = el("span", "badge", badges);
    const server = el("span", "badge server", badges);
    const sub = el("div", "sub", body);
    const who = el("div", "who", body);
    const user = el("span", "user", who);
    const dot = el("span", "dot", who);
    dot.textContent = "·";
    const rest = el("span", "rest", who);
    const progress = el("div", "progress", body);
    const bar = el("div", "bar", progress);
    const fill = el("div", "fill", bar);
    const time = el("span", "time", progress);

    const row = { root, icon, img, stateIcon, name, quality, method, server, sub, user, dot, rest, progress, fill, time, session: s };
    const open = () => {
      const ev = new Event("hass-more-info", { bubbles: true, composed: true });
      ev.detail = { entityId: row.session._entity };
      this.dispatchEvent(ev);
    };
    root.addEventListener("click", open);
    root.addEventListener("keydown", (e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), open()));
    return row;
  }

  _updateRow(row, s, multiServer) {
    row.session = s;
    row.receivedAt = Date.now();
    row.root.classList.toggle("paused", s.state === "paused");
    row.root.classList.toggle("transcoding", s.method === "transcode");
    row.root.classList.toggle("square", s.media_type === "track");

    const icon = TYPE_ICONS[s.media_type] || TYPE_ICONS.other;
    if (row.icon.icon !== icon) row.icon.icon = icon;
    if (s.image && this._config.show_artwork) {
      if (row.img.getAttribute("src") !== s.image) {
        row.img.hidden = true;
        row.img.src = s.image;
      }
    } else {
      row.img.removeAttribute("src");
      row.img.hidden = true;
    }
    row.stateIcon.hidden = s.state !== "paused";

    setText(row.name, s.title);
    row.root.title = [s.title, s.subtitle].filter(Boolean).join(" — ");
    setText(row.sub, s.subtitle);
    setText(row.user, s.user);
    const device = [s.device, s.client && s.client !== s.device ? s.client : null].filter(Boolean).join(" · ");
    const extra = [device, s.state === "buffering" ? "Buffering…" : null, s.location === "wan" ? "Remote" : null]
      .filter(Boolean)
      .join(" · ");
    setText(row.rest, extra);
    row.dot.hidden = !extra;

    setText(row.quality, s.quality);
    setText(row.method, s.method === "transcode" ? "Transcode" : s.method === "direct_stream" ? "Direct" : "");
    row.method.className = `badge${s.method === "transcode" ? " transcode" : ""}`;
    row.method.title = METHOD_LABELS[s.method] || "";
    setText(row.server, multiServer ? SERVER_LABELS[s._server] || s._server : "");
    row.progress.hidden = !this._config.show_progress || !s.duration || s.media_type === "live";
  }

  /** Advance progress bars between polls so they move smoothly. */
  _tick() {
    const now = Date.now();
    for (const row of this._rows.values()) {
      const s = row.session;
      if (row.progress.hidden) continue;
      let pos = s.position ?? 0;
      if (s.state === "playing") {
        // Time since the server reported `position`. The part before the browser got
        // the update is clamped, so a skewed clock can't push the bar far off.
        const observed = s.position_at ? Date.parse(s.position_at) : row.receivedAt;
        const lag = Math.min(Math.max(row.receivedAt - observed, 0), 120000);
        pos += (now - row.receivedAt + lag) / 1000;
      }
      pos = Math.min(pos, s.duration);
      const pct = `${((pos / s.duration) * 100).toFixed(2)}%`;
      if (row.fill.style.width !== pct) row.fill.style.width = pct;
      setText(row.time, `${fmtTime(pos)} / ${fmtTime(s.duration)}`);
    }
  }

  _startTimer() {
    if (this._timer) return;
    this._timer = setInterval(() => {
      if (this._rows.size) this._tick();
    }, 1000);
  }
}

class MediaStreamsCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = { ...config };
    if (!this._config.entities) {
      const legacy = [config.plex_entity, config.jellyfin_entity].filter(Boolean);
      if (legacy.length) this._config.entities = legacy;
    }
    delete this._config.plex_entity;
    delete this._config.jellyfin_entity;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (this._form) this._form.hass = hass;
  }

  _render() {
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (s) =>
        ({
          title: "Title",
          entities: "Servers (leave empty to show all)",
          hide_when_empty: "Hide when nothing is playing",
          show_artwork: "Show artwork",
          show_progress: "Show progress",
        })[s.name] ?? s.name;
      this._form.schema = [
        { name: "title", selector: { text: {} } },
        { name: "entities", selector: { entity: { multiple: true, filter: { integration: "media_streams", domain: "sensor" } } } },
        {
          name: "",
          type: "grid",
          schema: [
            { name: "show_artwork", selector: { boolean: {} } },
            { name: "show_progress", selector: { boolean: {} } },
            { name: "hide_when_empty", selector: { boolean: {} } },
          ],
        },
      ];
      this._form.addEventListener("value-changed", (ev) => {
        const config = { ...ev.detail.value };
        if (!config.entities?.length) delete config.entities;
        this._config = config;
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
      });
      this.appendChild(this._form);
    }
    if (this._hass) this._form.hass = this._hass;
    this._form.data = { title: "Now Playing", show_artwork: true, show_progress: true, hide_when_empty: false, ...this._config };
  }
}

if (!customElements.get("media-streams-card")) {
  customElements.define("media-streams-card", MediaStreamsCard);
  customElements.define("media-streams-card-editor", MediaStreamsCardEditor);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "media-streams-card",
    name: "Media Streams",
    description: "What's playing on your Plex and Jellyfin servers.",
    preview: true,
    documentationURL: "https://github.com/sebastianfredette/media_streams",
  });
  console.info(`%c MEDIA-STREAMS-CARD %c ${CARD_VERSION} `, "color:#fff;background:#03a9f4;font-weight:600", "");
}
