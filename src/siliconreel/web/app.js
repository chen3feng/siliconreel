/* SiliconReel web UI — Alpine.js, no build step.
 *
 * Everything the UI shows is either a translated string from
 * /api/v1/locales/{locale} or a field of the job payload. The server is the
 * source of truth: the UI never validates frames or dimensions itself, it
 * asks /api/v1/preflight and renders the issues the server returns, so the
 * browser and the worker can never disagree about what is runnable.
 */
"use strict";

const STORAGE_KEY = "siliconreel.locale";
const POLL_MS = 2000;
const PREFLIGHT_DEBOUNCE_MS = 400;
const FPS = 24;

/* Per-model starting points. Sizes are all legal for the model's alignment
 * rule; the server still re-checks them on every preflight. */
const PRESETS = {
  h3: {
    modes: ["t2v", "i2v"],
    width: 832,
    height: 480,
    frames: 56,
    steps: 16,
    sizes: [
      [832, 480],
      [960, 544],
      [1248, 704],
    ],
  },
  ltx: {
    modes: ["t2v"],
    width: 832,
    height: 448,
    frames: 57,
    steps: 8,
    sizes: [
      [832, 448],
      [1024, 576],
      [1216, 704],
    ],
  },
  wan: {
    modes: ["t2v"],
    width: 832,
    height: 480,
    frames: 49,
    steps: 30,
    sizes: [
      [832, 480],
      [1280, 720],
    ],
  },
  "h3-comfy": {
    modes: ["t2v", "i2v"],
    width: 480,
    height: 864,
    frames: 158,
    steps: 8,
    sizes: [
      [480, 864],
      [608, 352],
      [864, 480],
    ],
  },
};

/* The only backend whose CLI takes a negative prompt today. */
const NEGATIVE_PROMPT_MODELS = new Set(["ltx"]);

function reel() {
  return {
    locale: "en",
    localeChoice: "auto",
    catalog: {},
    models: [],
    jobs: [],
    system: null,
    form: {
      model: "h3",
      mode: "t2v",
      prompt: "",
      width: 832,
      height: 480,
      frames: 56,
      steps: 16,
      seed: 6,
      negative_prompt: "",
      image: "",
      upscale: 1,
    },
    issues: [],
    checking: false,
    busy: false,
    toast: "",
    detailJob: null,
    logText: {},
    showLog: {},
    _pollTimer: null,
    _preflightTimer: null,
    _toastTimer: null,
    _preflightToken: 0,
    _lastLogStatus: {},

    // ------------------------------------------------------------- lifecycle

    async init() {
      const saved = this.readStorage();
      this.localeChoice = saved || "auto";
      await this.loadLocale();
      await Promise.allSettled([this.loadModels(), this.loadSystem(), this.loadJobs()]);
      this.applyModelDefaults(this.form.model);
      this.schedulePreflight();
      this._pollTimer = setInterval(() => {
        if (!document.hidden) void this.poll();
      }, POLL_MS);
    },

    async poll() {
      try {
        await this.loadJobs();
        this.system = await this.request("/api/v1/system");
        await this.refreshOpenLogs();
      } catch {
        /* A transient failure keeps the last good snapshot on screen. */
      }
    },

    /** Follow a log while its job is still moving; load once when it stops. */
    async refreshOpenLogs() {
      const open = new Set(
        this.jobs.filter((job) => this.showLog[job.id]).map((job) => job.id),
      );
      if (this.detailJob) open.add(this.detailJob.id);
      for (const job of this.jobs) {
        if (!open.has(job.id)) continue;
        if (this.terminal(job) && this._lastLogStatus[job.id] === job.status) continue;
        await this.loadLog(job.id);
        this._lastLogStatus[job.id] = job.status;
      }
    },

    readStorage() {
      try {
        return localStorage.getItem(STORAGE_KEY);
      } catch {
        return null;
      }
    },

    writeStorage(value) {
      try {
        if (value) localStorage.setItem(STORAGE_KEY, value);
        else localStorage.removeItem(STORAGE_KEY);
      } catch {
        /* Private mode or blocked storage: the choice lasts one session. */
      }
    },

    // ---------------------------------------------------------------- locale

    async loadLocale() {
      let locale = this.localeChoice;
      if (locale === "auto") {
        const meta = await this.request("/api/v1/locales", { skipLang: true });
        locale = meta.default;
      }
      this.catalog = await this.request(
        "/api/v1/locales/" + encodeURIComponent(locale),
        { skipLang: true },
      );
      this.locale = locale;
      document.documentElement.lang = locale;
    },

    async setLocale(choice) {
      this.localeChoice = choice;
      this.writeStorage(choice === "auto" ? null : choice);
      try {
        await this.loadLocale();
      } catch (error) {
        this.showToast(String(error.message || error));
        return;
      }
      await Promise.allSettled([this.loadModels(), this.loadJobs()]);
      this.schedulePreflight();
    },

    t(key, params) {
      let text = this.catalog[key];
      if (text === undefined) text = key;
      if (params) {
        for (const [name, value] of Object.entries(params)) {
          text = text.split("{" + name + "}").join(String(value));
        }
      }
      return text;
    },

    // ------------------------------------------------------------------ data

    async request(path, options = {}) {
      const { skipLang = false, text = false, method = "GET", body } = options;
      const url = new URL(path, window.location.origin);
      if (!skipLang) url.searchParams.set("lang", this.locale);
      const init = { method };
      if (body !== undefined) {
        init.headers = { "content-type": "application/json" };
        init.body = body;
      }
      const response = await fetch(url, init);
      if (!response.ok) {
        let detail = response.statusText || String(response.status);
        try {
          const payload = await response.json();
          if (payload && payload.detail) detail = payload.detail;
        } catch {
          /* not JSON — keep the status text */
        }
        // FastAPI validation errors are a list of objects, not a sentence.
        if (Array.isArray(detail)) {
          detail = detail.map((item) => item.msg || JSON.stringify(item)).join("; ");
        } else if (typeof detail !== "string") {
          detail = JSON.stringify(detail);
        }
        throw new Error(detail);
      }
      if (text) return response.text();
      return response.json();
    },

    async loadModels() {
      const data = await this.request("/api/v1/models");
      this.models = data.models;
      const current = this.models.find((model) => model.key === this.form.model);
      if (!current || !current.available) {
        const fallback = this.models.find((model) => model.available);
        if (fallback) {
          this.form.model = fallback.key;
          this.applyModelDefaults(fallback.key);
        }
      }
    },

    async loadSystem() {
      this.system = await this.request("/api/v1/system");
    },

    async loadJobs() {
      const data = await this.request("/api/v1/jobs?limit=100");
      this.jobs = data.jobs;
      if (this.system) this.system.counts = data.counts;
      if (this.detailJob) {
        const fresh = this.jobs.find((job) => job.id === this.detailJob.id);
        if (fresh) this.detailJob = fresh;
      }
    },

    async refresh() {
      await Promise.allSettled([this.loadJobs(), this.loadSystem(), this.loadModels()]);
    },

    // ------------------------------------------------------------- preflight

    schedulePreflight() {
      clearTimeout(this._preflightTimer);
      // Show the spinner during the debounce window too, so "Ready to queue"
      // never flashes while a check is about to run.
      if (this.form.prompt.trim()) this.checking = true;
      this._preflightTimer = setTimeout(() => void this.runPreflight(), PREFLIGHT_DEBOUNCE_MS);
    },

    async runPreflight() {
      if (!this.form.prompt.trim()) {
        this._preflightToken += 1;
        this.issues = [];
        this.checking = false;
        return;
      }
      const token = ++this._preflightToken;
      this.checking = true;
      try {
        const data = await this.request("/api/v1/preflight", {
          method: "POST",
          body: JSON.stringify(this.payload()),
        });
        if (token === this._preflightToken) this.issues = data.issues;
      } catch {
        if (token === this._preflightToken) this.issues = [];
      } finally {
        if (token === this._preflightToken) this.checking = false;
      }
    },

    get blocking() {
      return this.issues.filter((issue) => issue.severity === "error");
    },

    preflightState() {
      // A check in flight has no verdict yet; neutral beats a stale green.
      if (this.checking) return "idle";
      if (!this.form.prompt.trim()) return "idle";
      if (this.blocking.length > 0) return "error";
      if (this.issues.length > 0) return "warn";
      return "ok";
    },

    payload() {
      return {
        model: this.form.model,
        mode: this.form.mode,
        prompt: this.form.prompt,
        width: Number(this.form.width) || 0,
        height: Number(this.form.height) || 0,
        frames: Number(this.form.frames) || 0,
        steps: Number(this.form.steps) || 0,
        seed: Number(this.form.seed) || 0,
        negative_prompt: this.supportsNegative() ? this.form.negative_prompt : "",
        image:
          this.form.mode === "i2v" && this.form.image.trim() ? this.form.image.trim() : null,
        upscale: Number(this.form.upscale) || 1,
      };
    },

    canSubmit() {
      return (
        !this.busy &&
        !this.checking &&
        this.blocking.length === 0 &&
        this.form.prompt.trim().length > 0
      );
    },

    // -------------------------------------------------------------- composer

    selectModel(key) {
      if (this.form.model === key) return;
      this.form.model = key;
      this.applyModelDefaults(key);
      this.schedulePreflight();
    },

    applyModelDefaults(key) {
      const preset = PRESETS[key];
      if (!preset) return;
      if (!preset.modes.includes(this.form.mode)) this.form.mode = preset.modes[0];
      this.form.width = preset.width;
      this.form.height = preset.height;
      this.form.frames = preset.frames;
      this.form.steps = preset.steps;
    },

    modes() {
      const model = this.models.find((item) => item.key === this.form.model);
      if (!model) return ["t2v"];
      // Text-to-video first: it is the common case and the default.
      return [...model.modes].sort((a, b) => (a === "t2v" ? -1 : b === "t2v" ? 1 : 0));
    },

    sizes() {
      const preset = PRESETS[this.form.model];
      return preset ? preset.sizes : [[this.form.width, this.form.height]];
    },

    spec() {
      return this.models.find((model) => model.key === this.form.model) || null;
    },

    supportsNegative() {
      return NEGATIVE_PROMPT_MODELS.has(this.form.model);
    },

    applySize(value) {
      if (value === "custom") return;
      const [width, height] = value.split("x").map(Number);
      this.form.width = width;
      this.form.height = height;
      this.schedulePreflight();
    },

    modelMeta(model) {
      return "~" + model.mem_peak_gb + " GB · " + model.frame_rule;
    },

    dimHint() {
      const spec = this.spec();
      if (!spec) return "";
      return this.t("ui.dim_hint", {
        align: spec.dim_align,
        max: spec.max_width + " × " + spec.max_height,
      });
    },

    framesHint() {
      const spec = this.spec();
      if (!spec) return "";
      return this.t("ui.frames_hint", {
        rule: spec.frame_rule,
        min: spec.min_frames,
        max: spec.max_frames,
        seconds: (Number(this.form.frames) / FPS).toFixed(1),
      });
    },

    async submit() {
      if (!this.canSubmit()) return;
      this.busy = true;
      try {
        await this.request("/api/v1/jobs", {
          method: "POST",
          body: JSON.stringify(this.payload()),
        });
        this.showToast(this.t("ui.job_queued"));
        await this.loadJobs();
      } catch (error) {
        this.showToast(String(error.message || error));
      } finally {
        this.busy = false;
      }
    },

    // ------------------------------------------------------------------ jobs

    terminal(job) {
      return ["done", "failed", "blocked", "interrupted"].includes(job.status);
    },

    pct(job) {
      return Math.max(0, Math.min(100, Math.round((job.progress || 0) * 100)));
    },

    stageLabel(job) {
      if (job.stage_key) return this.t(job.stage_key);
      return this.t("status." + job.status);
    },

    jobSpec(job) {
      const request = job.request;
      return this.t("ui.job_spec", {
        width: request.width,
        height: request.height,
        frames: request.frames,
      });
    },

    modelName(key) {
      const model = this.models.find((item) => item.key === key);
      return model ? model.name : key || "";
    },

    firstAsset(job) {
      return job.assets && job.assets.length > 0 ? job.assets[0] : null;
    },

    assetUrl(job) {
      const asset = this.firstAsset(job);
      return asset ? "/api/v1/files/" + asset.id : "#";
    },

    fmtTime(timestamp) {
      if (!timestamp) return "";
      try {
        return new Date(timestamp * 1000).toLocaleString(this.locale);
      } catch {
        return new Date(timestamp * 1000).toLocaleString();
      }
    },

    memoryLabel() {
      const host = this.system && this.system.host;
      if (!host) return "—";
      return host.available_memory_gb + " / " + host.total_memory_gb + " GB";
    },

    diskLabel() {
      const host = this.system && this.system.host;
      return host ? host.free_disk_gb + " GB" : "—";
    },

    queueLabel() {
      const counts = (this.system && this.system.counts) || {};
      const active =
        (counts.running || 0) + (counts.preflight || 0) + (counts.postprocess || 0);
      return this.t("ui.queue_value", { active: active, queued: counts.queued || 0 });
    },

    async cancel(job) {
      if (!window.confirm(this.t("ui.confirm_cancel"))) return;
      try {
        await this.request("/api/v1/jobs/" + job.id + "/cancel", { method: "POST" });
        this.showToast(this.t("ui.job_cancelled"));
      } catch (error) {
        this.showToast(String(error.message || error));
      }
      await this.refresh();
    },

    async retry(job) {
      try {
        await this.request("/api/v1/jobs/" + job.id + "/retry", { method: "POST" });
        this.showToast(this.t("ui.job_requeued"));
      } catch (error) {
        this.showToast(String(error.message || error));
      }
      await this.refresh();
    },

    // ------------------------------------------------------------------ logs

    async loadLog(jobId) {
      try {
        this.logText[jobId] = await this.request("/api/v1/jobs/" + jobId + "/log", {
          text: true,
        });
      } catch {
        this.logText[jobId] = "";
      }
    },

    async toggleLog(job) {
      this.showLog[job.id] = !this.showLog[job.id];
      if (this.showLog[job.id] && this.logText[job.id] === undefined) {
        await this.loadLog(job.id);
      }
    },

    async openDetail(job) {
      this.detailJob = job;
      if (this.logText[job.id] === undefined) await this.loadLog(job.id);
    },

    closeDetail() {
      this.detailJob = null;
    },

    // ------------------------------------------------------------------ toast

    showToast(message) {
      this.toast = message;
      clearTimeout(this._toastTimer);
      this._toastTimer = setTimeout(() => {
        this.toast = "";
      }, 4000);
    },
  };
}

window.reel = reel;
