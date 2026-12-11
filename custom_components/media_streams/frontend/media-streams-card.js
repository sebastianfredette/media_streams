/**
 * Media Streams card for Home Assistant.
 * Served and registered automatically by the media_streams integration.
 */
const CARD_VERSION = "1.3.0";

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

const HISTORY_REFRESH_MS = 5 * 60 * 1000;
const SVG_NS = "http://www.w3.org/2000/svg";
const CHART_W = 300;
const CHART_H = 64;

const fmtTime = (secs) => {
  if (secs == null || !isFinite(secs)) return "";
  secs = Math.max(0, Math.floor(secs));
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  const s = String(secs % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
};

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const fmtRate = (value) => {
  const kbps = Number(value) || 0;
  return kbps >= 1000 ? `${(kbps / 1000).toFixed(1)} Mbps` : `${Math.round(kbps)} kbps`;
};

const DECISION_LABELS = { direct: "Direct", copy: "Copy", transcode: "Transcode", burn: "Burned in" };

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
  /* ha-icon is inline and its SVG is vertical-align: middle, so on a text line it
     sits below centre. As a flex box it has no line box and centres cleanly. */
  ha-icon { display: inline-flex; align-items: center; justify-content: center; line-height: 0; }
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

  .item { border-radius: 12px; transition: background-color 150ms ease; }
  .item.open { background: var(--secondary-background-color, rgba(127,127,127,0.08)); }
  .row {
    display: grid; grid-template-columns: auto 1fr; gap: 12px;
    padding: 8px; border-radius: 12px; cursor: pointer;
    transition: background-color 120ms ease;
  }
  .item:not(.open) .row:hover { background: var(--secondary-background-color, rgba(127,127,127,0.08)); }

  /* Playback details, expanded in place under a stream. */
  .details { display: grid; grid-template-rows: 0fr; transition: grid-template-rows 220ms ease; }
  .item.open .details { grid-template-rows: 1fr; }
  .details-inner { overflow: hidden; min-height: 0; }
  .dl {
    display: grid; grid-template-columns: max-content 1fr; gap: 7px 14px; margin: 0;
    padding: 2px 12px 12px 72px; font-size: 0.82rem; line-height: 1.35;
  }
  :host(.no-art) .dl { padding-left: 12px; }
  .dl dt { color: var(--secondary-text-color); }
  .dl dd { margin: 0; min-width: 0; color: var(--primary-text-color); overflow-wrap: anywhere; }
  .dl .muted { color: var(--secondary-text-color); }
  .dl .arrow { color: var(--secondary-text-color); margin: 0 5px; }
  .dl .out { font-weight: 600; }
  .tag {
    display: inline-block; font-size: 0.68rem; font-weight: 600; line-height: 1;
    padding: 3px 6px; border-radius: 5px; margin-left: 6px; vertical-align: 1px;
    color: var(--secondary-text-color);
    background: color-mix(in srgb, var(--secondary-text-color) 14%, transparent);
  }
  .tag.transcode, .tag.burn {
    color: var(--warning-color, #ffa600);
    background: color-mix(in srgb, var(--warning-color, #ffa600) 16%, transparent);
  }
  .tag.direct_play, .tag.direct {
    color: var(--success-color, #43a047);
    background: color-mix(in srgb, var(--success-color, #43a047) 14%, transparent);
  }
  .tag:first-child { margin-left: 0; }
  .reasons { display: flex; flex-wrap: wrap; gap: 4px; }
  .reason {
    font-size: 0.76rem; padding: 3px 9px; border-radius: 8px;
    color: var(--warning-color, #ffa600);
    background: color-mix(in srgb, var(--warning-color, #ffa600) 13%, transparent);
  }
  .more {
    grid-column: 1 / -1; justify-self: start; margin-top: 2px; padding: 0;
    background: none; border: 0; cursor: pointer; font: inherit; font-size: 0.78rem;
    color: var(--primary-color);
  }
  .more:hover { text-decoration: underline; }
  .row:focus-visible { outline: 2px solid var(--primary-color); outline-offset: -2px; }
  .row.paused .art { filter: grayscale(0.6) brightness(0.85); }

  .art {
    position: relative; width: 52px; height: 78px; border-radius: 6px; overflow: hidden; align-self: center;
    background: var(--secondary-background-color, rgba(127,127,127,0.15));
    display: flex; align-items: center; justify-content: center; flex-shrink: 0;
    color: var(--secondary-text-color); transition: filter 200ms ease;
  }
  .row.square .art { height: 52px; }
  .art img {
    position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover;
    opacity: 0; transition: opacity 250ms ease;
  }
  .art img.loaded { opacity: 1; }
  .art ha-icon { --mdc-icon-size: 24px; }
  .art .state-icon {
    position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
    background: rgba(0,0,0,0.35); color: #fff;
  }
  :host(.no-art) .art { display: none; }
  :host(.no-art) .row { grid-template-columns: 1fr; }

  .body { min-width: 0; display: flex; flex-direction: column; gap: 2px; justify-content: center; }
  .line1 { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; min-width: 0; }
  .name {
    flex: 1 1 8em; min-width: 0; font-weight: 500; color: var(--primary-text-color);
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
  .who .loc { display: inline-flex; align-items: center; gap: 3px; flex-shrink: 0; }
  .who .loc ha-icon { --mdc-icon-size: 14px; width: 14px; height: 14px; }
  .who .loc.wan { color: var(--primary-color); }

  .badges { display: flex; gap: 4px; flex-shrink: 0; align-self: center; }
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

  /* History: a soft gradient layer behind the bottom of the card. */
  ha-card { position: relative; isolation: isolate; }
  .header, .empty, .warning, .list, .chart-labels { position: relative; z-index: 1; }
  .chart {
    position: absolute; left: 0; right: 0; bottom: 0; height: 64px;
    z-index: 0; pointer-events: none;
  }
  .chart svg { position: absolute; inset: 0; width: 100%; height: 100%; }
  .chart .stop-top { stop-color: var(--ms-accent); stop-opacity: 0.34; }
  .chart .stop-mid { stop-color: var(--ms-accent); stop-opacity: 0.12; }
  .chart .stop-bottom { stop-color: var(--ms-accent); stop-opacity: 0; }
  .chart .area { fill: url(#ms-fill); }
  .chart .line {
    fill: none; stroke: var(--ms-accent); stroke-width: 2; stroke-opacity: 0.85;
    stroke-linejoin: round; stroke-linecap: round; vector-effect: non-scaling-stroke;
  }
  .chart.idle .area, .chart.idle .now { display: none; }
  .chart.idle .line { stroke: var(--secondary-text-color); stroke-opacity: 0.25; stroke-width: 1; }
  .chart .now {
    position: absolute; right: 16px; width: 8px; height: 8px; margin: -4px -4px 0 0;
    border-radius: 50%; background: var(--ms-accent);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--ms-accent) 25%, transparent);
  }
  .chart .now.live { animation: ms-pulse 2.4s ease-out infinite; }
  @keyframes ms-pulse {
    0% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--ms-accent) 55%, transparent); }
    70%, 100% { box-shadow: 0 0 0 10px color-mix(in srgb, var(--ms-accent) 0%, transparent); }
  }
  @media (prefers-reduced-motion: reduce) { .chart .now.live { animation: none; } }
  :host { --ms-accent: var(--primary-color); }
  .chart-labels {
    display: flex; justify-content: space-between; align-items: baseline;
    padding: 2px 16px 10px; margin-top: 28px;
    font-size: 0.72rem; letter-spacing: 0.02em; color: var(--secondary-text-color);
    font-variant-numeric: tabular-nums;
  }
  .chart-labels b { color: var(--primary-text-color); font-weight: 600; }
`;

class MediaStreamsCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._rows = new Map();
    this._open = new Set();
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
      history_hours: 6,
      ...config,
      entities: entities ? [].concat(entities).map((e) => (typeof e === "string" ? e : e.entity)) : null,
    };
    this._built = false;
    this._states = [];
    this._history = null;
    this._discovered = null;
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
    // No entities configured: use every Media Streams server sensor. `hass` is set on
    // every state change in Home Assistant, so don't scan all entities each time:
    // reuse the list, and look again at most every 30 s or when one disappears.
    const now = Date.now();
    const cached = this._discovered;
    if (cached && now - cached.at < 30000 && cached.ids.every((id) => hass.states[id])) {
      return cached.ids;
    }
    const ids = Object.keys(hass.states)
      .filter((id) => id.startsWith("sensor.") && Array.isArray(hass.states[id].attributes.sessions) && hass.states[id].attributes.server_type)
      .sort();
    this._discovered = { ids, at: now };
    return ids;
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
    this._chart = el("div", "chart", card);
    this._chart.innerHTML = `
      <svg viewBox="0 0 ${CHART_W} ${CHART_H}" preserveAspectRatio="none" role="img">
        <defs>
          <linearGradient id="ms-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" class="stop-top"></stop>
            <stop offset="0.55" class="stop-mid"></stop>
            <stop offset="1" class="stop-bottom"></stop>
          </linearGradient>
          <linearGradient id="ms-fade" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0" stop-color="#fff" stop-opacity="0"></stop>
            <stop offset="0.3" stop-color="#fff" stop-opacity="0.35"></stop>
            <stop offset="0.7" stop-color="#fff" stop-opacity="0.85"></stop>
            <stop offset="1" stop-color="#fff" stop-opacity="1"></stop>
          </linearGradient>
          <mask id="ms-mask" maskUnits="userSpaceOnUse" x="0" y="0" width="${CHART_W}" height="${CHART_H}">
            <rect width="${CHART_W}" height="${CHART_H}" fill="url(#ms-fade)"></rect>
          </mask>
        </defs>
        <g mask="url(#ms-mask)"><path class="area"></path><path class="line"></path></g>
      </svg>
      <div class="now"></div>`;
    this._chartLabels = el("div", "chart-labels", card);
    this._chartFrom = el("span", null, this._chartLabels);
    this._chartPeak = el("span", null, this._chartLabels);
    this._chartLabels.hidden = true;
    this._chart.hidden = true;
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
        row.item.remove();
        this._rows.delete(key);
        this._open.delete(key);
      }
    }
    sessions.forEach((s, index) => {
      let row = this._rows.get(s._key);
      if (!row) {
        row = this._createRow(s);
        this._rows.set(s._key, row);
      }
      this._updateRow(row, s, multiServer);
      if (this._list.children[index] !== row.item) {
        this._list.insertBefore(row.item, this._list.children[index] ?? null);
      }
    });

    this._tick();
    this._updateHistory();
  }

  /** Total of the server sensors right now. */
  _currentTotal() {
    const values = this._states.map((st) => Number(st?.state)).filter(Number.isFinite);
    return values.length ? values.reduce((a, b) => a + b, 0) : null;
  }

  _updateHistory() {
    const hours = Number(this._config.history_hours) || 0;
    if (hours <= 0 || !this._hass?.callWS || !this._ids?.length) {
      this._chart.hidden = this._chartLabels.hidden = true;
      return;
    }
    const key = `${this._ids.join(",")}|${hours}`;
    const h = this._history;
    if (!this._fetching && (!h || h.key !== key || Date.now() - h.fetchedAt > HISTORY_REFRESH_MS)) {
      this._fetchHistory(key, hours);
    }
    this._drawChart();
  }

  async _fetchHistory(key, hours) {
    this._fetching = true;
    const end = Date.now();
    const start = end - hours * 3600 * 1000;
    try {
      const result = await this._hass.callWS({
        type: "history/history_during_period",
        start_time: new Date(start).toISOString(),
        end_time: new Date(end).toISOString(),
        entity_ids: this._ids,
        minimal_response: true,
        no_attributes: true,
        // Only rows where the count changed; attribute-only updates aren't needed.
        significant_changes_only: true,
      });
      // Merge the servers into one step series of the total. Non-numeric states
      // (unavailable during a restart) carry the last value forward instead of
      // dropping the line to zero.
      const events = [];
      for (const [entityId, rows] of Object.entries(result || {})) {
        for (const row of rows) {
          const v = Number(row.s);
          if (Number.isFinite(v)) events.push([Math.max((row.lu ?? row.lc) * 1000, start), entityId, v]);
        }
      }
      events.sort((a, b) => a[0] - b[0]);
      const current = {};
      const points = [];
      for (const [t, entityId, v] of events) {
        current[entityId] = v;
        const total = Object.values(current).reduce((a, b) => a + b, 0);
        if (points.length && points[points.length - 1][0] === t) points[points.length - 1][1] = total;
        else if (!points.length || points[points.length - 1][1] !== total) points.push([t, total]);
      }
      this._history = { key, hours, points, fetchedAt: Date.now() };
    } catch (err) {
      // Recorder disabled or excluded: just don't show the chart.
      this._history = { key, hours, points: null, fetchedAt: Date.now() };
    } finally {
      this._fetching = false;
    }
    if (this._built) this._drawChart();
  }

  _drawChart() {
    const h = this._history;
    if (!h || !h.points) {
      this._chart.hidden = this._chartLabels.hidden = true;
      return;
    }
    this._chart.hidden = this._chartLabels.hidden = false; // before measuring width
    const end = Date.now();
    const start = end - h.hours * 3600 * 1000;
    const pts = h.points.filter(([t]) => t >= start);
    const last = h.points.length ? h.points[h.points.length - 1][1] : 0;
    const now = this._currentTotal() ?? last;
    // Value at the left edge: the last point before the window, else the first known value.
    const before = h.points.filter(([t]) => t < start).pop();
    const startValue = before ? before[1] : pts.length ? pts[0][1] : now;
    const series = [[start, startValue], ...pts, [end, now]];
    const peak = Math.max(...series.map(([, v]) => v));
    const max = Math.max(peak, 1);
    // The series ends at the "now" dot, 16px from the right edge, then runs flat to the edge.
    const width = this._chart.clientWidth || 400;
    const endX = CHART_W * (1 - 16 / width);
    const x = (t) => ((t - start) / (end - start)) * endX;
    const y = (v) => CHART_H - 2 - (v / max) * (CHART_H - 16);
    const xy = series.map(([t, v]) => [x(t), y(v)]);

    // Steps with eased corners: honest about whole numbers, but soft to look at.
    const R = 5;
    const f = (n) => n.toFixed(2);
    let d = `M0 ${f(xy[0][1])}`;
    for (let i = 1; i < xy.length; i++) {
      const [xi, yi] = xy[i];
      const yPrev = xy[i - 1][1];
      if (yi === yPrev) continue;
      const room = Math.min(xi - xy[i - 1][0], (xy[i + 1]?.[0] ?? endX) - xi);
      const r = Math.max(0.5, Math.min(R, room / 2));
      d += ` L${f(xi - r)} ${f(yPrev)} C${f(xi)} ${f(yPrev)} ${f(xi)} ${f(yi)} ${f(xi + r)} ${f(yi)}`;
    }
    const yNow = xy[xy.length - 1][1];
    d += ` L${CHART_W} ${f(yNow)}`;

    this._chart.querySelector(".line").setAttribute("d", d);
    this._chart.querySelector(".area").setAttribute("d", `${d} L${CHART_W} ${CHART_H} L0 ${CHART_H} Z`);
    this._chart.querySelector("svg").setAttribute("aria-label", `Streams over the last ${h.hours} hours, peak ${peak}`);
    const dot = this._chart.querySelector(".now");
    dot.style.top = `${(yNow / CHART_H) * 100}%`;
    dot.classList.toggle("live", now > 0);
    this._chart.classList.toggle("idle", peak === 0);
    this._chartFrom.textContent = `Last ${h.hours} h`;
    this._chartPeak.innerHTML = peak === 0 ? "No streams" : `Peak <b>${peak}</b>${now !== peak ? ` · now <b>${now}</b>` : ""}`;
  }

  _createRow(s) {
    const item = el("div", "item");
    const root = el("div", "row", item);
    root.tabIndex = 0;
    root.setAttribute("role", "button");
    root.setAttribute("aria-expanded", "false");
    const art = el("div", "art", root);
    const icon = el("ha-icon", null, art);
    const img = el("img", null, art);
    img.alt = "";
    img.decoding = "async";
    // Fade in on load. The image is never display:none, because Firefox-based
    // browsers don't load hidden images (so artwork never appeared there).
    img.addEventListener("error", () => img.classList.remove("loaded"));
    img.addEventListener("load", () => img.classList.add("loaded"));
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
    const locDot = el("span", "dot", who);
    locDot.textContent = "·";
    const loc = el("span", "loc", who);
    const locIcon = el("ha-icon", null, loc);
    const locText = el("span", null, loc);
    const dot = el("span", "dot", who);
    dot.textContent = "·";
    const rest = el("span", "rest", who);
    const progress = el("div", "progress", body);
    const bar = el("div", "bar", progress);
    const fill = el("div", "fill", bar);
    const time = el("span", "time", progress);

    const details = el("div", "details", item);
    const inner = el("div", "details-inner", details);

    const row = { item, root, icon, img, stateIcon, name, quality, method, server, sub, user, locDot, loc, locIcon, locText, dot, rest, progress, fill, time, inner, session: s };
    const toggle = () => {
      const open = !this._open.has(row.session._key);
      if (open) this._open.add(row.session._key);
      else this._open.delete(row.session._key);
      this._applyOpen(row);
    };
    root.addEventListener("click", toggle);
    root.addEventListener("keydown", (e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), toggle()));
    inner.addEventListener("click", (e) => {
      if (!e.target.closest(".more")) return;
      const ev = new Event("hass-more-info", { bubbles: true, composed: true });
      ev.detail = { entityId: row.session._entity };
      this.dispatchEvent(ev);
    });
    return row;
  }

  _applyOpen(row) {
    const open = this._open.has(row.session._key);
    row.item.classList.toggle("open", open);
    row.root.setAttribute("aria-expanded", String(open));
    if (open) this._renderDetails(row);
  }

  /** The expanded panel: what's being sent, and why it's transcoded. */
  _renderDetails(row) {
    const s = row.session;
    const d = s.details || {};
    const items = [];
    const add = (label, html) => html && items.push(`<dt>${esc(label)}</dt><dd>${html}</dd>`);

    const meta = [];
    if (d.hardware) meta.push(esc(d.hardware));
    if (d.speed != null) meta.push(`${esc(d.speed)}×`);
    if (d.throttled) meta.push("throttled");
    add(
      "Playback",
      `<span class="tag ${esc(s.method)}">${esc(METHOD_LABELS[s.method] || s.method)}</span>` +
        (meta.length ? ` <span class="muted">${meta.join(" · ")}</span>` : "")
    );
    if (d.reasons?.length) {
      add("Why", `<div class="reasons">${d.reasons.map((r) => `<span class="reason">${esc(r)}</span>`).join("")}</div>`);
    }
    const track = (t) => {
      if (!t) return "";
      const tag = `<span class="tag ${esc(t.decision)}">${esc(DECISION_LABELS[t.decision] || t.decision)}</span>`;
      if (t.decision === "transcode" && t.output) {
        // The arrow and bold output already say "transcoded"; no tag needed.
        return `${esc(t.source || "?")}<span class="arrow">→</span><span class="out">${esc(t.output)}</span>`;
      }
      return `${esc(t.source)}${tag}`;
    };
    add("Video", track(d.video));
    add("Audio", track(d.audio));
    add("Subtitles", track(d.subtitle));
    if (d.container) {
      const c = d.container;
      add(
        "Container",
        c.output && c.output !== c.source
          ? `${esc(c.source || "?")}<span class="arrow">→</span><span class="out">${esc(c.output)}</span>`
          : esc(c.source || c.output)
      );
    }
    if (s.bitrate) {
      const src = d.source_bitrate && d.source_bitrate !== s.bitrate ? ` <span class="muted">of ${fmtRate(d.source_bitrate)} source</span>` : "";
      add("Bitrate", `${fmtRate(s.bitrate)}${src}`);
    }
    add("Player", esc([s.device, s.client, d.client_version ? `v${d.client_version}` : null].filter(Boolean).join(" · ")));
    const where = s.location === "wan" ? "Remote" : s.location === "lan" ? "Local network" : null;
    add("Network", esc([where, d.address].filter(Boolean).join(" · ")));
    if (s.started) {
      const started = new Date(s.started);
      if (!isNaN(started)) add("Started", esc(started.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })));
    }
    const html = `<dl class="dl">${items.join("")}<button class="more" type="button">Server sensor details</button></dl>`;
    if (row.detailsHtml !== html) {
      row.inner.innerHTML = html;
      row.detailsHtml = html;
    }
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
        row.img.classList.remove("loaded");
        row.img.src = s.image;
      }
    } else {
      row.img.removeAttribute("src");
      row.img.classList.remove("loaded");
    }
    row.stateIcon.hidden = s.state !== "paused";

    setText(row.name, s.title);
    row.root.title = [s.title, s.subtitle].filter(Boolean).join(" — ");
    setText(row.sub, s.subtitle);
    setText(row.user, s.user);
    const device = [s.device, s.client && s.client !== s.device ? s.client : null].filter(Boolean).join(" · ");
    const extra = [device, s.state === "buffering" ? "Buffering…" : null].filter(Boolean).join(" · ");
    // Local or remote, right after the user so it never gets cut off.
    const remote = s.location === "wan";
    row.loc.hidden = row.locDot.hidden = !s.location;
    if (s.location) {
      const icon = remote ? "mdi:earth" : "mdi:home-outline";
      if (row.locIcon.icon !== icon) row.locIcon.icon = icon;
      setText(row.locText, remote ? "Remote" : "Local");
      row.loc.className = `loc ${remote ? "wan" : "lan"}`;
    }
    setText(row.rest, extra);
    row.dot.hidden = !extra;

    setText(row.quality, s.quality);
    setText(row.method, s.method === "transcode" ? "Transcode" : s.method === "direct_stream" ? "Direct" : "");
    row.method.className = `badge${s.method === "transcode" ? " transcode" : ""}`;
    row.method.title = METHOD_LABELS[s.method] || "";
    setText(row.server, multiServer ? SERVER_LABELS[s._server] || s._server : "");
    row.progress.hidden = !this._config.show_progress || !s.duration || s.media_type === "live";
    this._applyOpen(row);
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
    let seconds = 0;
    this._timer = setInterval(() => {
      if (this._rows.size) this._tick();
      // Slide the chart window along (and refetch when due) even when nothing changes.
      if (++seconds % 60 === 0 && this._built) this._updateHistory();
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
          history_hours: "History chart (hours, 0 to hide)",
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
        { name: "history_hours", selector: { number: { min: 0, max: 48, step: 1, mode: "box", unit_of_measurement: "h" } } },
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
    this._form.data = { title: "Now Playing", show_artwork: true, show_progress: true, hide_when_empty: false, history_hours: 6, ...this._config };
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
