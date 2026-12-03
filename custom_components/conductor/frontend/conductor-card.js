/*
 * Conductor card: screenshot thumbnail, power state and Shut down / Start buttons.
 *
 *   type: custom:conductor-card
 *   entity: camera.office_pc_screen   # any entity of the Conductor PC
 *   name: Office PC                    # optional
 *   refresh: 10                        # optional, seconds between screenshots
 *
 * Served and loaded automatically by the Conductor integration.
 */
const TEXT = {
  en: {
    shutdown: "Shut down",
    start: "Start",
    abort: "Abort",
    confirm: "Shut down {name}?",
    noImage: "No screenshot",
    waitingFor: "Waiting for",
    dialog: "Dialog waits",
    readyAt: "Can start at",
    notFound: "Entity not found or not a Conductor entity",
  },
  de: {
    shutdown: "Herunterfahren",
    start: "Starten",
    abort: "Abbrechen",
    confirm: "{name} herunterfahren?",
    noImage: "Kein Screenshot",
    waitingFor: "Wartet auf",
    dialog: "Dialog wartet",
    readyAt: "Start möglich ab",
    notFound: "Entität nicht gefunden oder keine Conductor-Entität",
  },
};

const STATE_COLORS = {
  on: "var(--success-color, #43a047)",
  shutdown_pending: "var(--warning-color, #ffa600)",
  waiting_for_programs: "var(--warning-color, #ffa600)",
  starting: "var(--info-color, #039be5)",
  discharging: "var(--info-color, #039be5)",
  standby: "var(--disabled-color, #9e9e9e)",
  off: "var(--disabled-color, #9e9e9e)",
  unreachable: "var(--error-color, #db4437)",
};

class ConductorCard extends HTMLElement {
  setConfig(config) {
    if (!config || !config.entity) {
      throw new Error("entity is required (any entity of the Conductor PC)");
    }
    this._config = { refresh: 10, ...config };
    this._built = false;
  }

  static getStubConfig(hass) {
    const camera = Object.values(hass.entities || {}).find(
      (e) => e.platform === "conductor" && e.entity_id.startsWith("camera.")
    );
    return { entity: camera ? camera.entity_id : "" };
  }

  getCardSize() {
    return 5;
  }

  getGridOptions() {
    return { columns: 6, min_columns: 4, rows: "auto" };
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._built) this._build();
    this._update();
  }

  connectedCallback() {
    this._timer = setInterval(() => this._refreshImage(), (this._config?.refresh || 10) * 1000);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  _t(key) {
    const lang = (this._hass?.locale?.language || this._hass?.language || "en").slice(0, 2);
    return (TEXT[lang] || TEXT.en)[key];
  }

  _entities() {
    const hass = this._hass;
    const base = hass.entities?.[this._config.entity];
    if (!base || base.platform !== "conductor" || !base.device_id) return null;
    const found = {};
    for (const e of Object.values(hass.entities)) {
      if (e.device_id === base.device_id && e.platform === "conductor" && e.translation_key) {
        found[e.translation_key] = e.entity_id;
      }
    }
    const device = hass.devices?.[base.device_id];
    found._name = this._config.name || device?.name_by_user || device?.name || "PC";
    return found;
  }

  _build() {
    this._built = true;
    const root = this.attachShadow ? this.shadowRoot || this.attachShadow({ mode: "open" }) : this;
    root.innerHTML = `
      <style>
        ha-card { overflow: hidden; }
        .head { display: flex; align-items: center; justify-content: space-between; padding: 12px 16px 8px; gap: 8px; }
        .name { font-size: 16px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .chip { font-size: 12px; padding: 2px 10px; border-radius: 12px; color: #fff; white-space: nowrap; }
        .screen { position: relative; margin: 0 16px; aspect-ratio: 16 / 9; border-radius: 8px; overflow: hidden;
                  background: var(--secondary-background-color, #ececec); cursor: pointer; }
        .screen img { width: 100%; height: 100%; object-fit: contain; display: block; }
        .placeholder { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center;
                       justify-content: center; color: var(--secondary-text-color); gap: 6px; font-size: 13px; }
        .placeholder ha-icon { --mdc-icon-size: 40px; opacity: .5; }
        .info { padding: 8px 16px 0; font-size: 13px; color: var(--secondary-text-color); min-height: 18px; }
        .warn { padding: 6px 16px 0; font-size: 13px; color: var(--warning-color, #ffa600); }
        .buttons { display: flex; gap: 8px; padding: 12px 16px 16px; }
        button { flex: 1; display: flex; align-items: center; justify-content: center; gap: 6px; padding: 10px;
                 border: none; border-radius: 10px; font: inherit; font-size: 14px; cursor: pointer;
                 background: var(--secondary-background-color, #ececec); color: var(--primary-text-color); }
        button ha-icon { --mdc-icon-size: 18px; }
        button.danger { background: var(--error-color, #db4437); color: #fff; }
        button.go { background: var(--success-color, #43a047); color: #fff; }
        button:disabled { opacity: .4; cursor: default; }
        .hidden { display: none !important; }
        .error { padding: 16px; color: var(--error-color); }
      </style>
      <ha-card>
        <div class="error hidden"></div>
        <div class="body">
          <div class="head"><div class="name"></div><div class="chip"></div></div>
          <div class="screen">
            <img class="hidden" alt="">
            <div class="placeholder"><ha-icon icon="mdi:monitor-off"></ha-icon><span></span></div>
          </div>
          <div class="info"></div>
          <div class="warn hidden"></div>
          <div class="buttons">
            <button class="shutdown danger"><ha-icon icon="mdi:power"></ha-icon><span></span></button>
            <button class="abort hidden"><ha-icon icon="mdi:cancel"></ha-icon><span></span></button>
            <button class="start go"><ha-icon icon="mdi:power-on"></ha-icon><span></span></button>
          </div>
        </div>
      </ha-card>`;
    this._el = (sel) => root.querySelector(sel);
    this._el(".shutdown").addEventListener("click", () => this._shutdown());
    this._el(".abort").addEventListener("click", () => this._press("abort"));
    this._el(".start").addEventListener("click", () => this._press("start"));
    this._el(".screen").addEventListener("click", () => this._moreInfo(this._ids?.screen));
    const img = this._el("img");
    img.addEventListener("load", () => this._showImage(true));
    img.addEventListener("error", () => this._showImage(false));
  }

  _update() {
    const ids = this._entities();
    this._ids = ids;
    this._el(".error").classList.toggle("hidden", !!ids);
    this._el(".body").classList.toggle("hidden", !ids);
    if (!ids) {
      this._el(".error").textContent = `${this._t("notFound")}: ${this._config.entity}`;
      return;
    }
    const hass = this._hass;
    const st = (key) => (ids[key] ? hass.states[ids[key]] : undefined);
    const power = st("power_state");
    const state = power?.state || "unreachable";
    const online = st("online")?.state === "on";

    this._el(".name").textContent = ids._name;
    const chip = this._el(".chip");
    chip.textContent = power ? (hass.formatEntityState ? hass.formatEntityState(power) : state) : "";
    chip.style.background = STATE_COLORS[state] || STATE_COLORS.unreachable;

    // Info line
    const parts = [];
    if (online) {
      const user = st("user");
      if (user && !["unknown", "unavailable"].includes(user.state)) parts.push(user.state);
      for (const key of ["cpu", "memory"]) {
        const s = st(key);
        if (s && !isNaN(parseFloat(s.state))) {
          const label = key === "cpu" ? "CPU" : "RAM";
          parts.push(`${label} ${Math.round(parseFloat(s.state))} %`);
        }
      }
    } else if (state === "discharging" && power?.attributes?.ready_at) {
      parts.push(`${this._t("readyAt")} ${new Date(power.attributes.ready_at).toLocaleTimeString(hass.locale?.language || hass.language)}`);
    }
    this._el(".info").textContent = parts.join(" · ");

    // Warnings
    const warn = [];
    const waitingFor = power?.attributes?.waiting_for || [];
    if (waitingFor.length) warn.push(`${this._t("waitingFor")}: ${waitingFor.join(", ")}`);
    const dialog = st("waiting_for_input");
    if (online && dialog?.state === "on") {
      const titles = (dialog.attributes.windows || []).map((w) => w.title || w.process).filter(Boolean);
      warn.push(`${this._t("dialog")}: ${titles.slice(0, 2).join(", ")}`);
    }
    const warnEl = this._el(".warn");
    warnEl.textContent = warn.join(" · ");
    warnEl.classList.toggle("hidden", warn.length === 0);

    // Buttons
    const pending = state === "shutdown_pending" || state === "waiting_for_programs";
    const startBtn = st("start");
    this._el(".shutdown span").textContent = this._t("shutdown");
    this._el(".abort span").textContent = this._t("abort");
    this._el(".start span").textContent = this._t("start");
    this._el(".shutdown").disabled = !online || pending;
    this._el(".abort").classList.toggle("hidden", !pending);
    this._el(".start").disabled =
      online || !startBtn || startBtn.state === "unavailable" || state === "starting" || state === "discharging";

    // Screenshot
    const camera = st("screen");
    const camOk = online && camera && camera.state !== "unavailable";
    this._el(".placeholder span").textContent = camOk ? this._t("noImage") : chip.textContent;
    if (!camOk) this._showImage(false);
    else if (!this._imageLoaded && !this._loading) this._refreshImage();
  }

  _refreshImage() {
    if (!this._hass || !this._ids?.screen) return;
    const camera = this._hass.states[this._ids.screen];
    const online = this._hass.states[this._ids.online]?.state === "on";
    if (!camera || camera.state === "unavailable" || !online || !camera.attributes.entity_picture) return;
    if (document.hidden) return;
    this._loading = true;
    const sep = camera.attributes.entity_picture.includes("?") ? "&" : "?";
    this._el("img").src = `${camera.attributes.entity_picture}${sep}t=${Date.now()}`;
  }

  _showImage(ok) {
    this._loading = false;
    this._imageLoaded = ok;
    this._el("img").classList.toggle("hidden", !ok);
    this._el(".placeholder").classList.toggle("hidden", ok);
  }

  _shutdown() {
    const name = this._ids?._name || "PC";
    if (!confirm(this._t("confirm").replace("{name}", name))) return;
    this._press("shutdown");
  }

  _press(key) {
    const entityId = this._ids?.[key];
    if (!entityId) return;
    this._hass.callService("button", "press", { entity_id: entityId });
  }

  _moreInfo(entityId) {
    if (!entityId) return;
    this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
  }
}

if (!customElements.get("conductor-card")) {
  customElements.define("conductor-card", ConductorCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "conductor-card",
    name: "Conductor",
    description: "Screenshot, state and Shut down / Start for a Conductor PC.",
    preview: true,
  });
}
