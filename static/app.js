/* Sanourah BETA Frontend — Zero-build vanilla JS with 2FA, Command Palette, Multi-Game Hosting, Worlds, Schedules, Metrics & Webhooks */

(function migrateLegacyLocalStorage() {
  const keys = [
    "theme",
    "last_server_theme",
    "server_theme_ts",
    "cat",
    "last_server_cat",
    "server_cat_ts",
    "pets",
    "srv_view",
    "browse_view",
    "last_active_ts",
  ];
  try {
    for (const k of keys) {
      const oldK = `crafty_neko_${k}`;
      const newK = `sanourah_${k}`;
      const oldVal = localStorage.getItem(oldK);
      if (oldVal !== null && localStorage.getItem(newK) === null) {
        localStorage.setItem(newK, oldVal);
      }
    }
  } catch {}
})();

const state = {
  user: null,
  role: "admin",
  panelName: "Sanourah",
  panelVersion: "1.19",
  channel: "beta",
  activePort: 8081,
  totpEnabled: false,
  setupRequired: false,
  stats: null,
  servers: [],
  gamesCatalog: [],
  cgroupsAvailable: false,
  templates: [],
  createGameFilter: "",
  createGameCat: "all",
  currentServerId: null,
  currentTab: "console",
  createGame: "",
  consoleES: null,
  tunnelES: null,
  docsData: null,
  docsTab: "start",
  consoleLines: [],
  consoleLastSeq: 0,
  consoleLevel: "all",
  cmdHistory: [],
  cmdHistoryIdx: -1,
  shortcuts: [],
  palShortcuts: [],
  addonSource: "modrinth",
  addonOffset: 0,
  installedAddons: [],
  mrTags: null,
  cfTags: null,
  mrType: "mod",
  mrOffset: 0,
  cfClassId: 4471,
  cfOffset: 0,
  _mrReqSeq: 0,
  _cfReqSeq: 0,
  _addonReqSeq: 0,
  _modalReqSeq: 0,
  theme: localStorage.getItem("sanourah_theme") || "dark",
  catAesthetics: localStorage.getItem("sanourah_cat") || "off",
  srvViewMode: localStorage.getItem("sanourah_srv_view") || "cards",
  browseView: localStorage.getItem("sanourah_browse_view") || "grid",
  perfChartOpen: false,
  perfChartMode: "both",
  tunLogSource: "all",
  mrModalProject: null,
  rawPropsMode: false,
  propsCat: "all",
  _origLoadedProps: {},
  filesCwd: "",
  filesEntries: [],
  editingFilePath: "",
  pendingUploadFile: null,
  pendingWorldFile: null,
  activeMotdInput: "motd-line-1",
  paletteItems: [],
  paletteActiveIdx: 0,
  metricsToken: "",
  packInstallMeta: null,
  permEditTarget: null,
  aiChats: {},
  _catalogCache: {},
  _lastMrData: null,
  _lastCfData: null,
  _lastAddonItems: [],
  _usersMap: {},
  _rolesMap: {},
  _allRoles: [],
  _lastServersHash: "",
  _refreshInFlight: false,
};

const $ = (id) => document.getElementById(id);

const JVM_PRESETS = {
  standard: "",
  aikar:
    "-XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=200 -XX:+UnlockExperimentalVMOptions -XX:+DisableExplicitGC -XX:+AlwaysPreTouch -XX:G1NewSizePercent=30 -XX:G1MaxNewSizePercent=40 -XX:G1HeapRegionSize=8M -XX:G1ReservePercent=20 -XX:G1HeapWastePercent=5 -XX:G1MixedGCCountTarget=4 -XX:InitiatingHeapOccupancyPercent=15 -XX:G1MixedGCLiveThresholdPercent=90 -XX:G1RSetUpdatingPauseTimePercent=5 -XX:SurvivorRatio=32 -XX:+PerfDisableSharedMem -XX:MaxTenuringThreshold=1",
  zgc: "-XX:+UseZGC -XX:+ZGenerational -XX:+AlwaysPreTouch",
};

const PALWORLD_LAUNCH_PRESETS = {
  multithread: "-useperfthreads -NoAsyncLoadingThread -UseMultithreadForDS",
  publiclobby: "-publiclobby -useperfthreads -NoAsyncLoadingThread -UseMultithreadForDS",
  basic: "-NoAsyncLoadingThread",
  standard: "",
};

const COMMON_PALWORLD_COMMANDS = [
  "info",
  "players",
  "metrics",
  "settings",
  "save",
  "broadcast ",
  "kick ",
  "ban ",
  "unban ",
  "shutdown ",
  "doexit",
  "help",
];

const COMMON_MC_COMMANDS = [
  "list",
  "save-all",
  "save-on",
  "save-off",
  "tps",
  "stop",
  "say ",
  "op ",
  "deop ",
  "kick ",
  "ban ",
  "pardon ",
  "whitelist add ",
  "whitelist remove ",
  "whitelist list",
  "whitelist on",
  "whitelist off",
  "gamemode survival ",
  "gamemode creative ",
  "gamemode spectator ",
  "gamerule keepInventory true",
  "gamerule mobGriefing false",
  "gamerule doDaylightCycle false",
  "time set day",
  "time set night",
  "weather clear",
  "difficulty peaceful",
  "difficulty normal",
  "difficulty hard",
  "seed",
  "tp ",
  "give ",
];

function debounce(fn, delay = 260) {
  let t = null;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), delay);
  };
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeHttpUrl(url) {
  const raw = String(url ?? "").trim();
  if (!raw || !/^https?:\/\//i.test(raw)) return "";
  try {
    const u = new URL(raw);
    if (u.protocol === "https:" || u.protocol === "http:") return u.href;
  } catch {}
  return "";
}

function copyToClipboard(text, okMsg = "Copied to clipboard") {
  if (!text) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(
      () => toast(okMsg),
      () => fallbackCopy(text, okMsg)
    );
  } else {
    fallbackCopy(text, okMsg);
  }
}

function fallbackCopy(text, okMsg) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try {
    document.execCommand("copy");
    toast(okMsg);
  } catch {
    toast("Could not copy automatically", "err");
  }
  ta.remove();
}

function toast(msg, kind = "ok") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  let text = String(msg ?? "");
  if (state.catAesthetics === "full" && text) {
    if (kind === "err" && !text.startsWith("(=")) text = `(=｀ω´=) ${text}`;
    else if (kind === "ok" && !text.includes("🐾") && !text.includes("(=^")) text = `🐾 ${text}`;
  }
  el.textContent = text;
  $("toast-stack").appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function api(url, opts = {}) {
  const fetchOpts = { ...opts };
  const noTimeout = Boolean(fetchOpts.noTimeout);
  const timeoutMs = Number(fetchOpts.timeoutMs || 30000);
  delete fetchOpts.noTimeout;
  delete fetchOpts.timeoutMs;
  let timer = null;
  if (!noTimeout && !fetchOpts.signal && typeof AbortController !== "undefined") {
    const ctrl = new AbortController();
    fetchOpts.signal = ctrl.signal;
    timer = setTimeout(() => ctrl.abort(), timeoutMs);
  }
  let res;
  try {
    res = await fetch(url, fetchOpts);
  } catch (err) {
    if (timer) clearTimeout(timer);
    if (err?.name === "AbortError") throw new Error("Request timed out");
    throw err;
  }
  if (timer) clearTimeout(timer);
  const ct = res.headers.get("content-type") || "";
  const rawText = await res.text();
  let data = rawText;
  if (ct.includes("application/json")) {
    try {
      data = rawText ? JSON.parse(rawText) : {};
    } catch {
      data = { error: rawText || `Invalid JSON response (${res.status})` };
    }
  }
  if (!res.ok) {
    if (res.status === 401 && !url.startsWith("/api/auth/")) {
      stopPolling();
      stopIdleMonitor();
      closeStreams();
      state.user = null;
      try { localStorage.removeItem(IDLE_STORAGE_KEY); } catch {}
      showAuth(false);
    }
    const err = new Error(data?.error || (typeof data === "string" && data) || `Request failed (${res.status})`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

function formatDuration(sec) {
  if (!sec || sec <= 0) return "--";
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (d > 0) return `${d}d ${h}h`;
  return h > 0 ? `${h}h ${m}m` : m > 0 ? `${m}m ${s}s` : `${s}s`;
}

function formatBytes(bytes) {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1073741824) return `${(bytes / 1048576).toFixed(1)} MB`;
  return `${(bytes / 1073741824).toFixed(2)} GB`;
}

function formatDownloads(n) {
  if (!n) return "0";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

function normalizeScreenshots(rawList) {
  return (rawList || [])
    .map((item) => (typeof item === "string" ? item : item?.url || item?.thumbnailUrl || ""))
    .filter(Boolean);
}

// ---- Safe ANSI-to-HTML Renderer for Console ----
const ANSI_ESCAPE_RE = /\x1b\[([0-9;]*)m/g;
const ANSI_OTHER_RE = /\x1b\[[0-9;?]*[A-Za-z]/g;

function stripAnsi(line) {
  return String(line || "").replace(ANSI_ESCAPE_RE, "").replace(ANSI_OTHER_RE, "");
}

function ansiToSafeHtml(line) {
  const cleaned = String(line || "").replace(ANSI_OTHER_RE, (m) => (m.endsWith("m") ? m : ""));
  let out = "";
  let lastIdx = 0;
  let openSpan = false;
  let colorClass = "";
  let bold = false;
  ANSI_ESCAPE_RE.lastIndex = 0;
  let match;
  while ((match = ANSI_ESCAPE_RE.exec(cleaned)) !== null) {
    if (match.index > lastIdx) {
      out += esc(cleaned.slice(lastIdx, match.index));
    }
    const codes = (match[1] || "0").split(";").map((c) => parseInt(c || "0", 10));
    for (const code of codes) {
      if (code === 0) {
        colorClass = "";
        bold = false;
      } else if (code === 1) {
        bold = true;
      } else if (code === 22) {
        bold = false;
      } else if ((code >= 30 && code <= 37) || (code >= 90 && code <= 97)) {
        colorClass = `ansi-${code}`;
      } else if (code === 39) {
        colorClass = "";
      }
    }
    if (openSpan) {
      out += "</span>";
      openSpan = false;
    }
    const cls = [colorClass, bold ? "ansi-bold" : ""].filter(Boolean).join(" ");
    if (cls) {
      out += `<span class="${cls}">`;
      openSpan = true;
    }
    lastIdx = ANSI_ESCAPE_RE.lastIndex;
  }
  if (lastIdx < cleaned.length) {
    out += esc(cleaned.slice(lastIdx));
  }
  if (openSpan) out += "</span>";
  return out;
}

// ---- Safe Lightweight Markdown Renderer for AI Chat ----
function renderSafeMarkdown(text) {
  const raw = String(text || "");
  const blocks = raw.split(/```(?:[a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g);
  const parts = [];
  for (let i = 0; i < blocks.length; i++) {
    if (i % 2 === 1) {
      parts.push(`<pre><code>${esc(blocks[i].trim())}</code></pre>`);
      continue;
    }
    const lines = blocks[i].split("\n");
    let inUl = false;
    let para = [];
    const flushPara = () => {
      if (para.length) {
        parts.push(`<p>${para.map(inlineMd).join("<br/>")}</p>`);
        para = [];
      }
    };
    const closeUl = () => {
      if (inUl) {
        parts.push("</ul>");
        inUl = false;
      }
    };
    for (const ln of lines) {
      const trimmed = ln.trim();
      if (!trimmed) {
        flushPara();
        closeUl();
        continue;
      }
      if (/^[-*]\s+/.test(trimmed)) {
        flushPara();
        if (!inUl) {
          parts.push("<ul>");
          inUl = true;
        }
        parts.push(`<li>${inlineMd(trimmed.replace(/^[-*]\s+/, ""))}</li>`);
      } else {
        closeUl();
        para.push(trimmed);
      }
    }
    flushPara();
    closeUl();
  }
  return parts.join("");
}

function inlineMd(s) {
  let out = esc(s);
  out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  return out;
}

// ---- Themes & Dynamic Branding ----
const ALLOWED_THEMES = ["dark", "light", "cyber", "sunset", "aurora"];
let _themeSaveInFlight = 0;
let _catSaveInFlight = 0;

function applyTheme(theme, persist = true) {
  const raw = String(theme || "dark").trim().toLowerCase();
  const t = ALLOWED_THEMES.includes(raw) ? raw : "dark";
  state.theme = t;
  document.documentElement.setAttribute("data-theme", t);
  if (persist) {
    try { localStorage.setItem("sanourah_theme", t); } catch {}
  }
  if ($("theme-select")) $("theme-select").value = t;
  if ($("set-default-theme")) $("set-default-theme").value = t;
}

function saveThemePreference(nextTheme, showToast = false) {
  const raw = String(nextTheme || "dark").trim().toLowerCase();
  const next = ALLOWED_THEMES.includes(raw) ? raw : "dark";
  applyTheme(next);
  try { localStorage.setItem("sanourah_last_server_theme", next); } catch {}
  if (state.user && state.role === "admin") {
    _themeSaveInFlight++;
    api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ default_theme: next }),
    }).then((res) => {
      if (res?.theme_updated_at) {
        try { localStorage.setItem("sanourah_server_theme_ts", String(res.theme_updated_at)); } catch {}
      }
      if (showToast) toast(`Default color theme set to ${next}`);
    }).catch((err) => {
      if (showToast) toast(err.message, "err");
    }).finally(() => {
      _themeSaveInFlight = Math.max(0, _themeSaveInFlight - 1);
    });
  }
}

const _savedTheme = localStorage.getItem("sanourah_theme");
applyTheme(_savedTheme || "dark", Boolean(_savedTheme));
$("theme-select").addEventListener("change", (e) => saveThemePreference(e.target.value, false));

const CAT_AESTHETIC_MODES = ["off", "subtle", "cozy", "full"];

function syncNekoMascotMood() {
  const moodEl = $("neko-mascot-mood");
  const subEl = $("neko-mascot-sub");
  if (!moodEl) return;
  const srvs = state.servers || [];
  const errs = srvs.filter((s) => s.state === "error" || s.install_state === "error").length;
  const players = srvs.reduce((a, s) => a + (s.online_count || 0), 0);
  const online = srvs.filter((s) => s.state === "online").length;
  if (errs) moodEl.textContent = `Alert! ${errs} server issue${errs === 1 ? "" : "s"}`;
  else if (players > 0) moodEl.textContent = `Watching ${players} player${players === 1 ? "" : "s"}!`;
  else if (online > 0) moodEl.textContent = `Guarding ${online} online server${online === 1 ? "" : "s"}`;
  else if (srvs.length) moodEl.textContent = `Purring by ${srvs.length} server${srvs.length === 1 ? "" : "s"}`;
  else moodEl.textContent = "Loafing peacefully...";
  if (subEl) {
    let pets = 0;
    try { pets = parseInt(localStorage.getItem("sanourah_pets") || "0", 10) || 0; } catch {}
    subEl.textContent = pets > 0 ? `Petted ${pets}x 🐾` : "Click to pet 🐾";
  }
}

function applyCatAesthetics(mode, persist = true) {
  const raw = String(mode || "off").trim().toLowerCase();
  const m = CAT_AESTHETIC_MODES.includes(raw) ? raw : "off";
  state.catAesthetics = m;
  document.documentElement.setAttribute("data-cat", m);
  if (persist) {
    try { localStorage.setItem("sanourah_cat", m); } catch {}
  }
  if ($("set-cat-aesthetics")) $("set-cat-aesthetics").value = m;
  syncNekoMascotMood();
  if (state.currentView === "servers" && !state.servers.length && $("servers-grid")) {
    renderServersGrid(true);
  }
}

function petNekoMascot() {
  const box = $("neko-mascot-box");
  if (!box) return;
  let pets = 0;
  try {
    pets = (parseInt(localStorage.getItem("sanourah_pets") || "0", 10) || 0) + 1;
    localStorage.setItem("sanourah_pets", String(pets));
  } catch { pets = 1; }
  box.classList.remove("petted");
  void box.offsetWidth;
  box.classList.add("petted");
  const purrs = [
    "Purrrr~ (=^･ω･^=)",
    "Meow! Server kitty approves 🐾",
    "Mrrp~ Happy loaf!",
    "Purring at 60 TPS! (=^･ｪ･^=)",
  ];
  const line = purrs[pets % purrs.length];
  if ($("neko-mascot-mood")) $("neko-mascot-mood").textContent = line;
  if ($("neko-mascot-sub")) $("neko-mascot-sub").textContent = `Petted ${pets}x 🐾`;
  toast(line);
}

function saveCatPreference(nextMode, showToast = false) {
  const raw = String(nextMode || "off").trim().toLowerCase();
  const next = CAT_AESTHETIC_MODES.includes(raw) ? raw : "off";
  applyCatAesthetics(next);
  try { localStorage.setItem("sanourah_last_server_cat", next); } catch {}
  if (state.user && state.role === "admin") {
    _catSaveInFlight++;
    api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cat_aesthetics: next }),
    }).then((res) => {
      if (res?.cat_updated_at) {
        try { localStorage.setItem("sanourah_server_cat_ts", String(res.cat_updated_at)); } catch {}
      }
      if (showToast) toast(`Cat Aesthetics: ${next}`);
    }).catch((err) => {
      if (showToast) toast(err.message, "err");
    }).finally(() => {
      _catSaveInFlight = Math.max(0, _catSaveInFlight - 1);
    });
  } else if (showToast) {
    toast(`Cat Aesthetics: ${next}`);
  }
}

function cycleCatAesthetics() {
  const idx = CAT_AESTHETIC_MODES.indexOf(state.catAesthetics || "off");
  const next = CAT_AESTHETIC_MODES[(idx + 1) % CAT_AESTHETIC_MODES.length];
  saveCatPreference(next, true);
}

const _savedCat = localStorage.getItem("sanourah_cat");
applyCatAesthetics(_savedCat || "off", Boolean(_savedCat));

if ($("neko-mascot-box")) {
  $("neko-mascot-box").addEventListener("click", petNekoMascot);
  $("neko-mascot-box").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      petNekoMascot();
    }
  });
}

document.addEventListener("pointerdown", (e) => {
  if (state.catAesthetics !== "full") return;
  if (window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) return;
  if (!e.target?.closest?.("button, a.btn, .nav-item, .type-pill, .seg-btn, .neko-mascot-box")) return;
  if (document.querySelectorAll(".neko-paw-pop").length >= 6) return;
  const pop = document.createElement("span");
  pop.className = "neko-paw-pop";
  pop.textContent = "🐾";
  pop.style.left = `${e.clientX}px`;
  pop.style.top = `${e.clientY}px`;
  document.body.appendChild(pop);
  setTimeout(() => pop.remove(), 600);
});

function syncPanelBranding(meta) {
  if (!meta) return;
  const hasDynamicBrand = Boolean(meta.panel_name || meta.panel_version);
  const brand = String(meta.panel_name || state.panelName || "Sanourah").trim() || "Sanourah";
  const rawVer = hasDynamicBrand ? (meta.panel_version || meta.version) : "";
  const ver = String(rawVer || state.panelVersion || "1.19").trim() || "1.19";
  const isBeta = (meta.channel || state.channel) === "beta";
  if (meta.channel) state.channel = meta.channel;
  if (meta.active_port) state.activePort = meta.active_port;
  state.panelName = brand;
  state.panelVersion = ver;
  document.title = isBeta
    ? `${brand} BETA — Game Server Hosting`
    : `${brand} — Game Server Hosting`;
  document.querySelectorAll("[data-brand-name]").forEach((el) => {
    el.textContent = brand;
  });
  document.querySelectorAll("[data-ver-pill]").forEach((el) => {
    el.textContent = isBeta ? `v${ver} BETA` : `v${ver}`;
  });
  if ($("about-disp-version")) {
    $("about-disp-version").textContent = isBeta ? `${brand} v${ver} Beta` : `${brand} v${ver}`;
  }
  if ($("beta-host-sub")) {
    $("beta-host-sub").textContent = `v${ver} Beta • Port ${state.activePort || 8081}`;
  }
  const srvTheme = String(meta.default_theme || "").trim();
  if (srvTheme && _themeSaveInFlight === 0) {
    const prevSrvTheme = localStorage.getItem("sanourah_last_server_theme") || "";
    const srvThemeTs = String(meta.theme_updated_at || "");
    const seenTs = localStorage.getItem("sanourah_server_theme_ts") || "";
    if ((srvThemeTs && seenTs !== srvThemeTs) || (prevSrvTheme && prevSrvTheme !== srvTheme) || !localStorage.getItem("sanourah_theme")) {
      applyTheme(srvTheme);
    }
    try {
      localStorage.setItem("sanourah_last_server_theme", srvTheme);
      if (srvThemeTs) localStorage.setItem("sanourah_server_theme_ts", srvThemeTs);
    } catch {}
  }
  const srvCat = String(meta.cat_aesthetics || "").trim();
  if (srvCat && _catSaveInFlight === 0) {
    const prevSrvCat = localStorage.getItem("sanourah_last_server_cat") || "";
    const srvCatTs = String(meta.cat_updated_at || "");
    const seenCatTs = localStorage.getItem("sanourah_server_cat_ts") || "";
    if ((srvCatTs && seenCatTs !== srvCatTs) || (prevSrvCat && prevSrvCat !== srvCat) || !localStorage.getItem("sanourah_cat")) {
      applyCatAesthetics(srvCat);
    }
    try {
      localStorage.setItem("sanourah_last_server_cat", srvCat);
      if (srvCatTs) localStorage.setItem("sanourah_server_cat_ts", srvCatTs);
    } catch {}
  }
}

function gameMeta(srv) {
  const sw = String(srv?.software || "").toLowerCase();
  const gid = String(srv?.game_id || "").toLowerCase();
  return (
    state.gamesCatalog.find((g) => g.id === gid) ||
    state.gamesCatalog.find((g) => Array.isArray(g.software_ids) && g.software_ids.includes(sw)) ||
    null
  );
}

function gameCaps(srv) {
  const m = gameMeta(srv);
  if (m && m.capabilities) return m.capabilities;
  const sw = String(srv?.software || "").toLowerCase();
  const isPal = sw === "palworld";
  return {
    console_transport: isPal ? "rest" : "stdin",
    supports_addons: sw !== "vanilla" && sw !== "bedrock",
    supports_worlds: true,
    supports_properties: true,
    supports_players: true,
    supports_updates: isPal,
    supports_motd: !isPal && sw !== "factorio" && sw !== "terraria" && sw !== "tshock" && sw !== "rust" && sw !== "hytale" && sw !== "cs2" && sw !== "stardew",
    supports_modpack_updater: sw === "fabric" || sw === "neoforge" || sw === "forge",
  };
}

async function loadGamesCatalog() {
  try {
    const res = await api("/api/games/catalog");
    state.gamesCatalog = res.games || [];
    state.cgroupsAvailable = Boolean(res.cgroups_available);
  } catch {}
}

async function loadTemplates() {
  try {
    const res = await api("/api/templates");
    state.templates = res.templates || [];
  } catch {}
}

document.querySelectorAll(".modal").forEach((m) => {
  m.addEventListener("click", (e) => {
    if (e.target === m) m.classList.add("hidden");
  });
});

// ---- Mobile Navigation Drawer ----
function closeMobileDrawer() {
  $("sidebar")?.classList.remove("open");
  $("sidebar-backdrop")?.classList.add("hidden");
}
$("mobile-menu-btn")?.addEventListener("click", () => {
  const open = $("sidebar").classList.toggle("open");
  $("sidebar-backdrop").classList.toggle("hidden", !open);
});
$("sidebar-backdrop")?.addEventListener("click", closeMobileDrawer);

// ---- Auth, Password & TOTP 2FA Management ----
function showAuth(setupRequired) {
  state.setupRequired = setupRequired;
  state.servers = [];
  state.currentServerId = null;
  closeStreams();
  document.querySelectorAll(".modal").forEach((m) => m.classList.add("hidden"));
  $("app-shell").classList.add("hidden");
  $("mobile-topbar").classList.add("hidden");
  closeMobileDrawer();
  $("auth-screen").classList.remove("hidden");
  $("auth-error").classList.add("hidden");
  $("auth-totp-wrap").classList.add("hidden");
  $("auth-totp-code").value = "";
  if (setupRequired) {
    $("auth-title").textContent = "Create Admin Account";
    $("auth-subtitle").textContent = `First-time setup — create your admin login for ${state.panelName || "Sanourah"}.`;
    $("auth-submit").textContent = "Create Account & Enter";
  } else {
    $("auth-title").textContent = "Sign In";
    $("auth-subtitle").textContent = "Log in to manage your game servers.";
    $("auth-submit").textContent = "Sign In";
  }
}

function sync2faButtonBadge() {
  const btn = $("open-2fa-modal-btn");
  if (!btn) return;
  btn.textContent = state.totpEnabled ? "2FA ✓" : "2FA";
  btn.classList.toggle("active-source", state.totpEnabled);
}

function applyRoleVisibility() {
  const isAdmin = state.role === "admin";
  document.querySelectorAll(".admin-only").forEach((el) => el.classList.toggle("hidden", !isAdmin));
  document.querySelectorAll(".admin-only-flex").forEach((el) => el.classList.toggle("hidden", !isAdmin));
  $("current-role-badge").textContent = state.role;
}

const IDLE_TIMEOUT_MS = 30 * 60 * 1000;
const IDLE_STORAGE_KEY = "sanourah_last_active";
let _idleTimer = null;
let _lastActivityWrite = 0;
let _lastPingSent = 0;
let _idleLogoutBusy = false;

function getLastActivityTs() {
  const v = parseInt(localStorage.getItem(IDLE_STORAGE_KEY) || "0", 10);
  return Number.isFinite(v) && v > 0 ? v : Date.now();
}

function markUserActivity(force = false) {
  if (!state.user && !force) return;
  const now = Date.now();
  if (!force && now - _lastActivityWrite < 5000) return;
  _lastActivityWrite = now;
  try { localStorage.setItem(IDLE_STORAGE_KEY, String(now)); } catch {}
}

function stopIdleMonitor() {
  if (_idleTimer) {
    clearInterval(_idleTimer);
    _idleTimer = null;
  }
}

async function performIdleLogout(reason = "Signed out after 30 minutes of inactivity.") {
  if (_idleLogoutBusy || !state.user) return;
  _idleLogoutBusy = true;
  try {
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    stopPolling();
    stopIdleMonitor();
    closeStreams();
    state.user = null;
    state.servers = [];
    state.currentServerId = null;
    state._lastServersHash = "";
    try { localStorage.removeItem(IDLE_STORAGE_KEY); } catch {}
    showAuth(false);
    toast(reason, "err");
  } finally {
    _idleLogoutBusy = false;
  }
}

function startIdleMonitor() {
  stopIdleMonitor();
  _lastPingSent = Date.now();
  _idleTimer = setInterval(async () => {
    if (!state.user) return;
    const now = Date.now();
    const last = getLastActivityTs();
    if (now - last >= IDLE_TIMEOUT_MS) {
      await performIdleLogout();
      return;
    }
    if (now - last < 65000 && now - _lastPingSent >= 45000) {
      _lastPingSent = now;
      try {
        await api("/api/auth/ping", { method: "POST" });
      } catch (err) {
        if (err.status === 401) {
          stopPolling();
          stopIdleMonitor();
          closeStreams();
          state.user = null;
          try { localStorage.removeItem(IDLE_STORAGE_KEY); } catch {}
          showAuth(false);
        }
      }
    }
  }, 15000);
}

["pointerdown", "keydown", "scroll", "click", "touchstart"].forEach((evt) =>
  document.addEventListener(evt, () => markUserActivity(false), { passive: true })
);
window.addEventListener("storage", (e) => {
  if (e.key === IDLE_STORAGE_KEY && !e.newValue && state.user) {
    stopPolling();
    stopIdleMonitor();
    closeStreams();
    state.user = null;
    showAuth(false);
  }
});

async function bootstrap() {
  try {
    const auth = await api("/api/auth/status");
    syncPanelBranding(auth);
    if (!localStorage.getItem("sanourah_theme") && auth.default_theme) {
      applyTheme(auth.default_theme);
    }
    if (!localStorage.getItem("sanourah_cat") && auth.cat_aesthetics) {
      applyCatAesthetics(auth.cat_aesthetics);
    }
    if (!localStorage.getItem("sanourah_browse_view") && auth.default_browse_view) {
      setBrowseView(auth.default_browse_view, false);
    } else {
      syncBrowseViewButtons();
    }
    syncSrvViewButtons();
    if (!auth.authenticated) {
      stopIdleMonitor();
      showAuth(auth.setup_required);
      return;
    }
    const savedActiveTs = parseInt(localStorage.getItem(IDLE_STORAGE_KEY) || "0", 10);
    if (savedActiveTs && (Date.now() - savedActiveTs >= IDLE_TIMEOUT_MS)) {
      await api("/api/auth/logout", { method: "POST" }).catch(() => {});
      try { localStorage.removeItem(IDLE_STORAGE_KEY); } catch {}
      showAuth(false);
      toast("Signed out after 30 minutes of inactivity.", "err");
      return;
    }
    state.user = auth.username;
    state.role = auth.role || "user";
    state.totpEnabled = Boolean(auth.totp_enabled);
    markUserActivity(true);
    $("current-user-label").textContent = auth.username;
    sync2faButtonBadge();
    applyRoleVisibility();
    $("auth-screen").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
    $("mobile-topbar").classList.remove("hidden");
    switchView("servers");
    await Promise.all([refreshAll(), loadShortcuts()]);
    startPolling();
    startIdleMonitor();
  } catch (err) {
    toast(err.message, "err");
  }
}

$("auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("auth-error").classList.add("hidden");
  try {
    const ep = state.setupRequired ? "/api/auth/setup" : "/api/auth/login";
    const payload = {
      username: $("auth-username").value.trim(),
      password: $("auth-password").value,
    };
    const totpCode = $("auth-totp-code").value.trim();
    if (totpCode) payload.totp_code = totpCode;
    await api(ep, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    $("auth-password").value = "";
    $("auth-totp-code").value = "";
    $("auth-totp-wrap").classList.add("hidden");
    markUserActivity(true);
    await bootstrap();
  } catch (err) {
    if (err.data?.totp_required) {
      $("auth-totp-wrap").classList.remove("hidden");
      $("auth-totp-code").focus();
    }
    $("auth-error").textContent = err.message;
    $("auth-error").classList.remove("hidden");
  }
});

// Two-Factor Authentication (TOTP 2FA) Modal
function renderTotpModalState() {
  const b = $("totp-status-badge");
  b.textContent = state.totpEnabled ? "Enabled" : "Disabled";
  b.className = `badge ${state.totpEnabled ? "online" : "offline"}`;
  $("totp-setup-section").classList.toggle("hidden", state.totpEnabled);
  $("totp-disable-section").classList.toggle("hidden", !state.totpEnabled);
  if (!state.totpEnabled) $("totp-pending-box").classList.add("hidden");
  sync2faButtonBadge();
}

$("open-2fa-modal-btn").addEventListener("click", async () => {
  try {
    const st = await api("/api/auth/2fa");
    state.totpEnabled = Boolean(st.enabled);
  } catch {}
  $("totp-enable-form").reset();
  $("totp-disable-form").reset();
  renderTotpModalState();
  $("totp-modal").classList.remove("hidden");
});
$("close-totp-modal-btn").addEventListener("click", () => $("totp-modal").classList.add("hidden"));

$("totp-start-setup-btn").addEventListener("click", async () => {
  try {
    const res = await api("/api/auth/2fa/setup", { method: "POST" });
    $("totp-secret-code").textContent = res.secret;
    $("totp-uri-code").textContent = res.uri;
    $("totp-pending-box").classList.remove("hidden");
    $("totp-enable-code").focus();
  } catch (err) { toast(err.message, "err"); }
});
$("totp-copy-secret-btn").addEventListener("click", () =>
  copyToClipboard($("totp-secret-code").textContent, "Copied 2FA setup secret")
);
$("totp-copy-uri-btn").addEventListener("click", () =>
  copyToClipboard($("totp-uri-code").textContent, "Copied otpauth:// URI")
);
$("totp-enable-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/auth/2fa/enable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        password: $("totp-enable-password").value,
        code: $("totp-enable-code").value.trim(),
      }),
    });
    $("totp-enable-form").reset();
    state.totpEnabled = true;
    renderTotpModalState();
    toast("Two-Factor Authentication enabled!");
  } catch (err) { toast(err.message, "err"); }
});
$("totp-disable-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/auth/2fa/disable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: $("totp-disable-pw").value }),
    });
    state.totpEnabled = false;
    $("totp-disable-form").reset();
    renderTotpModalState();
    toast("Two-Factor Authentication disabled");
  } catch (err) { toast(err.message, "err"); }
});

$("logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" }).catch(() => {});
  stopPolling();
  stopIdleMonitor();
  closeStreams();
  try { localStorage.removeItem(IDLE_STORAGE_KEY); } catch {}
  state.user = null;
  state.servers = [];
  state.currentServerId = null;
  state._lastServersHash = "";
  await bootstrap();
});

// Change Own Password Modal
$("open-pw-modal-btn").addEventListener("click", () => {
  $("pw-error").classList.add("hidden");
  $("pw-form").reset();
  $("pw-modal").classList.remove("hidden");
});
["close-pw-modal-btn", "cancel-pw-modal-btn"].forEach((id) =>
  $(id).addEventListener("click", () => $("pw-modal").classList.add("hidden"))
);
$("pw-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("pw-error").classList.add("hidden");
  const cur = $("pw-current").value;
  const nw = $("pw-new").value;
  const conf = $("pw-confirm").value;
  if (nw !== conf) {
    $("pw-error").textContent = "New password and confirmation do not match.";
    $("pw-error").classList.remove("hidden");
    return;
  }
  try {
    await api("/api/auth/password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ current_password: cur, new_password: nw }),
    });
    $("pw-modal").classList.add("hidden");
    $("pw-form").reset();
    toast("Password updated (other sessions signed out)");
  } catch (err) {
    $("pw-error").textContent = err.message;
    $("pw-error").classList.remove("hidden");
  }
});

// ---- Navigation ----
function switchView(view) {
  state.currentView = view;
  closeMobileDrawer();
  if (view !== "server-detail") closeConsoleStream();
  if (view !== "tunnel") closeTunnelStream();
  document.querySelectorAll(".view-section").forEach((el) => el.classList.add("hidden"));
  document.querySelectorAll(".nav-item").forEach((el) => el.classList.remove("active"));
  if (view === "servers") {
    $("view-servers").classList.remove("hidden");
    document.querySelector('[data-view="servers"]').classList.add("active");
    state.currentServerId = null;
    closeConsoleStream();
  } else if (view === "server-detail") {
    $("view-server-detail").classList.remove("hidden");
    document.querySelector('[data-view="servers"]').classList.add("active");
  } else if (view === "modpacks") {
    $("view-modpacks").classList.remove("hidden");
    document.querySelector('[data-view="modpacks"]').classList.add("active");
    if (!$("mptab-modrinth").classList.contains("hidden")) {
      initModrinthDiscover();
    }
    if (!$("mptab-curseforge").classList.contains("hidden")) {
      $("cf-key-missing-alert").classList.toggle("hidden", Boolean(state.stats?.curseforge_configured));
      initCurseforgeDiscover();
    }
    syncImportSoftwareUi();
  } else if (view === "tunnel") {
    $("view-tunnel").classList.remove("hidden");
    document.querySelector('[data-view="tunnel"]').classList.add("active");
    loadTunnelView();
  } else if (view === "storage") {
    $("view-storage").classList.remove("hidden");
    document.querySelector('[data-view="storage"]').classList.add("active");
    renderStorageView();
  } else if (view === "users") {
    $("view-users").classList.remove("hidden");
    document.querySelector('[data-view="users"]').classList.add("active");
    loadUsersView();
  } else if (view === "logs") {
    $("view-logs").classList.remove("hidden");
    document.querySelector('[data-view="logs"]').classList.add("active");
    loadLogsView();
  } else if (view === "settings") {
    $("view-settings").classList.remove("hidden");
    document.querySelector('[data-view="settings"]').classList.add("active");
    loadSettingsView();
  } else if (view === "docs") {
    $("view-docs").classList.remove("hidden");
    document.querySelector('[data-view="docs"]').classList.add("active");
    loadDocsView();
  } else if (view === "about") {
    $("view-about").classList.remove("hidden");
    document.querySelector('[data-view="about"]').classList.add("active");
    loadAboutView();
  }
}

// ---- Command Palette (Ctrl+K) ----
function buildPaletteActions() {
  const isAdmin = state.role === "admin";
  const items = [
    { label: "View: Game Servers", hint: "Dashboard", run: () => switchView("servers") },
    { label: "View: Documentation & Guides", hint: "Docs & CLI", run: () => switchView("docs") },
    { label: "View: About & Contact", hint: "Host Info", run: () => switchView("about") },
  ];
  if (isAdmin) {
    items.push(
      { label: "+ Create New Server", hint: "Modal", run: () => { switchView("servers"); $("open-create-modal-btn").click(); } },
      { label: "View: Upload / Discover", hint: "Import / Modrinth / CurseForge", run: () => switchView("modpacks") },
      { label: "View: Public Access & Tunnels", hint: "bore / ZeroTier / playit", run: () => switchView("tunnel") },
      { label: "View: Storage & Portable Java", hint: "Disk & JREs", run: () => switchView("storage") },
      { label: "View: Users & Roles (RBAC)", hint: "Accounts", run: () => switchView("users") },
      { label: "View: Activity & System Logs", hint: "Audit", run: () => switchView("logs") },
      { label: "View: Panel Settings & Webhooks", hint: "Config", run: () => switchView("settings") },
      { label: "Bulk Action: Start All Stopped Servers", hint: "Admin", run: () => runBulkServerAction("start_all") },
      { label: "Bulk Action: Stop All Running Servers", hint: "Admin", run: () => runBulkServerAction("stop_all") },
    );
  }
  items.push({ label: "Cat Aesthetics: Cycle Mode (Off / Subtle / Cozy / Maximum Neko)", hint: "Neko 🐾", run: () => cycleCatAesthetics() });
  items.push({ label: "Security: Two-Factor Authentication (2FA)", hint: "TOTP", run: () => $("open-2fa-modal-btn").click() });
  for (const s of state.servers) {
    items.push({
      label: `Server: ${s.name}`,
      hint: `${s.state} • ${s.software} ${s.mc_version} :${s.port}`,
      run: () => openServer(s.id),
    });
    const perms = s.my_permissions || {};
    if (perms.can_start_stop && s.install_state === "ready") {
      const running = ["online", "starting", "stopping"].includes(s.state);
      items.push({
        label: `${running ? "Stop" : "Start"} Server: ${s.name}`,
        hint: running ? "Graceful stop" : "Boot",
        run: () => quickAction(s.id, running ? "stop" : "start"),
      });
    }
  }
  if (state.currentServerId) {
    const tabMap = [
      ["console", "Console"],
      ["addons", "Mods / Plugins"],
      ["worlds", "Worlds Manager"],
      ["properties", "Properties & MOTD"],
      ["players", "Players"],
      ["schedules", "Scheduled Tasks"],
      ["backups", "Backups"],
      ["files", "Files"],
      ["metrics", "Live Metrics"],
      ["ai", "AI Helper"],
      ["srvsettings", "Server Settings"],
    ];
    for (const [tid, tlabel] of tabMap) {
      const btn = $(`tab-btn-${tid}`);
      if (btn && !btn.classList.contains("hidden")) {
        items.push({
          label: `Current Server → ${tlabel}`,
          hint: "Tab",
          run: () => {
            if (state.currentView !== "server-detail" && state.currentServerId) {
              openServer(state.currentServerId).then(() => selectTab(tid));
            } else {
              selectTab(tid);
            }
          },
        });
      }
    }
  }
  return items;
}

function renderPaletteResults() {
  const q = ($("palette-input")?.value || "").trim().toLowerCase();
  const all = buildPaletteActions();
  const filtered = q
    ? all.filter((it) => `${it.label} ${it.hint}`.toLowerCase().includes(q))
    : all.slice(0, 14);
  state.paletteItems = filtered;
  state.paletteActiveIdx = Math.min(state.paletteActiveIdx, Math.max(0, filtered.length - 1));
  const box = $("palette-results");
  if (!filtered.length) {
    box.innerHTML = `<p class="muted sm-text" style="padding:8px">No matching commands or servers.</p>`;
    return;
  }
  box.innerHTML = filtered.map((it, idx) => `
    <button type="button" class="palette-item ${idx === state.paletteActiveIdx ? "active" : ""}" data-action="palette-run" data-idx="${idx}">
      <span>${esc(it.label)}</span>
      <small>${esc(it.hint)}</small>
    </button>`).join("");
}

function openCommandPalette() {
  if (!state.user) return;
  state.paletteActiveIdx = 0;
  $("palette-input").value = "";
  renderPaletteResults();
  $("cmd-palette-modal").classList.remove("hidden");
  $("palette-input").focus();
}

function executePaletteIndex(idx) {
  const item = state.paletteItems[idx];
  $("cmd-palette-modal").classList.add("hidden");
  if (item && typeof item.run === "function") item.run();
}

$("open-palette-btn").addEventListener("click", openCommandPalette);
$("close-palette-btn").addEventListener("click", () => $("cmd-palette-modal").classList.add("hidden"));
$("palette-input").addEventListener("input", () => { state.paletteActiveIdx = 0; renderPaletteResults(); });
$("palette-input").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") {
    e.preventDefault();
    if (state.paletteItems.length) {
      state.paletteActiveIdx = (state.paletteActiveIdx + 1) % state.paletteItems.length;
      renderPaletteResults();
    }
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    if (state.paletteItems.length) {
      state.paletteActiveIdx = (state.paletteActiveIdx - 1 + state.paletteItems.length) % state.paletteItems.length;
      renderPaletteResults();
    }
  } else if (e.key === "Enter") {
    e.preventDefault();
    executePaletteIndex(state.paletteActiveIdx);
  }
});

document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    if (state.user) {
      e.preventDefault();
      openCommandPalette();
    }
    return;
  }
  if (e.key === "Escape") {
    document.querySelectorAll(".modal:not(.hidden)").forEach((m) => m.classList.add("hidden"));
    closeMobileDrawer();
  }
});

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => switchView(btn.dataset.view));
});
$("back-to-servers-btn").addEventListener("click", () => switchView("servers"));
$("goto-modpacks-btn").addEventListener("click", () => switchView("modpacks"));
$("jump-to-settings-btn").addEventListener("click", () => switchView("settings"));

// ---- Polling & Telemetry ----
let pollTimer = null;
function startPolling() {
  stopPolling();
  pollTimer = setInterval(() => {
    if (state.user && !document.hidden) refreshAll();
  }, 4000);
}
function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}
document.addEventListener("visibilitychange", async () => {
  if (!document.hidden && state.user) {
    if (Date.now() - getLastActivityTs() >= IDLE_TIMEOUT_MS) {
      await performIdleLogout();
      return;
    }
    markUserActivity(true);
    if (Date.now() - _lastPingSent >= 45000) {
      _lastPingSent = Date.now();
      api("/api/auth/ping", { method: "POST" }).catch(() => {});
    }
    refreshAll();
  }
});

async function refreshAll() {
  if (state._refreshInFlight) return;
  state._refreshInFlight = true;
  try {
    const [stats, srvRes] = await Promise.all([api("/api/system/stats"), api("/api/servers")]);
    if (!state.gamesCatalog.length) loadGamesCatalog();
    state.stats = stats;
    syncPanelBranding(stats);
    state.servers = srvRes.servers || [];
    syncRamSliderCeilings(stats.recommended_max_ram_mb || 16384);
    renderSidebarAndDashStats();
    renderPerfChart();
    renderServersGrid();
    if (state.currentView === "server-detail" && state.currentServerId) {
      const cur = state.servers.find((s) => s.id === state.currentServerId);
      if (cur) {
        renderServerHero(cur);
        if (state.currentTab === "players") renderOnlinePlayers(cur);
        if (state.currentTab === "metrics") loadServerMetrics();
      }
    }
    if (!$("view-tunnel").classList.contains("hidden") && state.role === "admin") {
      renderTunnelStatus(stats.tunnel, stats.bore, stats.network);
      if (state.tunLogSource === "zerotier") loadTunnelLogs();
    }
    if (!$("view-storage").classList.contains("hidden")) {
      renderStorageView();
    }
  } catch {
    // Handled silently on transient poll errors
  } finally {
    state._refreshInFlight = false;
  }
}

function syncRamSliderCeilings(maxMb) {
  ["cs-ram", "imp-ram", "pm-ram", "cfg-ram"].forEach((id) => {
    const el = $(id);
    if (el) {
      el.max = String(maxMb);
      syncRamLabel(id, `${id}-label`);
    }
  });
}

function getEffectivePublicAddress(srv) {
  if (srv?.bore_address) return srv.bore_address;
  return state.stats?.network?.public_address || "";
}

function renderSidebarAndDashStats() {
  const s = state.stats;
  if (!s) return;
  const ramText = `${(s.memory.used_mb / 1024).toFixed(1)} / ${(s.memory.total_mb / 1024).toFixed(1)} GB`;
  $("side-cpu").textContent = `${s.cpu_percent}%`;
  $("side-ram").textContent = ramText;
  $("side-disk").textContent = `${s.disk.free_gb} GB`;
  $("mobile-cpu-pill").textContent = `CPU ${s.cpu_percent}%`;
  $("nav-srv-count").textContent = String(state.servers.length);
  $("dash-cpu").textContent = `${s.cpu_percent}% (${s.cpu_cores} cores)`;
  $("dash-ram").textContent = ramText;
  $("dash-disk").textContent = `${s.disk.free_gb} GB`;

  const onlineSrvs = state.servers.filter((x) => x.state === "online" || x.state === "starting").length;
  const totalPlayers = state.servers.reduce((acc, x) => acc + (x.online_count || 0), 0);
  $("dash-active-srvs").textContent = `${onlineSrvs} / ${state.servers.length} online • ${totalPlayers} players`;
  const sidePl = $("side-players");
  if (sidePl) {
    const onlineMax = state.servers
      .filter((x) => x.state === "online")
      .reduce((acc, x) => acc + (x.max_players || 20), 0);
    sidePl.textContent = onlineMax > 0 ? `${totalPlayers} / ${onlineMax}` : String(totalPlayers);
  }

  const pubShown = s.bore?.running
    ? (s.bore.tunnels?.length > 1 ? `${s.bore.address} (+${s.bore.tunnels.length - 1})` : s.bore.address || "bore connecting...")
    : s.tunnel?.running
    ? s.tunnel.public_address || "playit running"
    : s.network?.public_address || "Stopped";
  $("dash-tunnel").textContent = pubShown;
  $("dash-tunnel").title = pubShown;

  const bar = $("side-disk-bar");
  bar.style.width = `${Math.min(100, s.disk.percent)}%`;
  bar.className = "progress-fill" + (s.disk.critical ? " danger" : s.disk.low_warning ? " warn" : "");

  const banner = $("low-disk-banner");
  if (s.disk.low_warning) {
    banner.textContent = `Low storage warning: only ${s.disk.free_mb.toFixed(0)} MB free on disk.`;
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
  syncNekoMascotMood();
}

function measureChartSvg(svg, defaultH) {
  const rect = svg.getBoundingClientRect();
  const W = Math.max(320, Math.round(rect.width || svg.parentElement?.clientWidth || 600));
  const H = Math.max(140, Math.round(rect.height || defaultH));
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  return { W, H };
}

function togglePerfChart(mode) {
  if (state.perfChartOpen && (!mode || state.perfChartMode === mode)) {
    state.perfChartOpen = false;
  } else {
    state.perfChartOpen = true;
    if (mode) state.perfChartMode = mode;
  }
  $("dash-perf-chart-card").classList.toggle("hidden", !state.perfChartOpen);
  $("dash-cpu-pill").classList.toggle("active", state.perfChartOpen && state.perfChartMode !== "ram");
  $("dash-ram-pill").classList.toggle("active", state.perfChartOpen && state.perfChartMode !== "cpu");
  ["both", "cpu", "ram"].forEach((m) => $(`chart-mode-${m}`).classList.toggle("active", state.perfChartMode === m));
  if (state.perfChartOpen) requestAnimationFrame(() => renderPerfChart());
}
$("dash-cpu-pill").addEventListener("click", () => togglePerfChart("cpu"));
$("dash-ram-pill").addEventListener("click", () => togglePerfChart("ram"));
$("close-perf-chart-btn").addEventListener("click", () => togglePerfChart(null));
["both", "cpu", "ram"].forEach((m) =>
  $(`chart-mode-${m}`).addEventListener("click", () => {
    state.perfChartMode = m;
    ["both", "cpu", "ram"].forEach((k) => $(`chart-mode-${k}`).classList.toggle("active", k === m));
    renderPerfChart();
  })
);

function renderPerfChart() {
  if (!state.perfChartOpen || !state.stats) return;
  const hist = state.stats.history || [];
  const svg = $("dash-perf-svg");
  const { W, H } = measureChartSvg(svg, 170);
  const padL = 42, padR = 14, padT = 14, padB = 14;
  const plotW = Math.max(10, W - padL - padR);
  const plotH = Math.max(10, H - padT - padB);
  const curRamPct = Math.round(((state.stats.memory.used_mb || 0) / Math.max(1, state.stats.memory.total_mb || 1)) * 100);
  const pts = hist.length >= 2 ? hist : [
    { cpu: state.stats.cpu_percent || 0, ram_pct: curRamPct },
    { cpu: state.stats.cpu_percent || 0, ram_pct: curRamPct },
  ];
  const grid = [0, 25, 50, 75, 100].map((y) => {
    const py = padT + plotH * (1 - y / 100);
    return `<line x1="${padL}" y1="${py.toFixed(1)}" x2="${W - padR}" y2="${py.toFixed(1)}" stroke="rgba(148,163,184,0.16)" stroke-dasharray="${y === 0 || y === 100 ? "none" : "4 4"}"/>` +
           `<text x="${padL - 8}" y="${py.toFixed(1)}" text-anchor="end" dominant-baseline="middle" fill="#8ca0c2" font-size="11" font-family="inherit">${y}%</text>`;
  }).join("");

  const buildSeries = (key, color, fill) => {
    const coords = pts.map((p, idx) => {
      const x = padL + (idx / Math.max(1, pts.length - 1)) * plotW;
      const val = Math.max(0, Math.min(100, Number(p[key] || 0)));
      const y = padT + plotH * (1 - val / 100);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const baseY = (padT + plotH).toFixed(1);
    const areaPts = `${padL},${baseY} ${coords.join(" ")} ${W - padR},${baseY}`;
    return `<polygon points="${areaPts}" fill="${fill}"/><polyline fill="none" stroke="${color}" stroke-width="2.2" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" points="${coords.join(" ")}"/>`;
  };

  let shapes = "";
  if (state.perfChartMode !== "ram") shapes += buildSeries("cpu", "#10b981", "rgba(16,185,129,0.16)");
  if (state.perfChartMode !== "cpu") shapes += buildSeries("ram_pct", "#38bdf8", "rgba(56,189,248,0.14)");
  svg.innerHTML = grid + shapes;

  const cpus = pts.map((p) => Number(p.cpu || 0));
  const rams = pts.map((p) => Number(p.ram_pct || 0));
  const peakCpu = Math.max(...cpus).toFixed(1);
  const peakRam = Math.max(...rams).toFixed(1);
  $("dash-perf-legend").innerHTML =
    `<span style="color:#10b981">&#9632; CPU: ${cpus[cpus.length - 1].toFixed(1)}% (peak ${peakCpu}%)</span> &nbsp;&bull;&nbsp; ` +
    `<span style="color:#38bdf8">&#9632; RAM: ${rams[rams.length - 1].toFixed(1)}% (peak ${peakRam}%)</span> &nbsp;&bull;&nbsp; ` +
    `Window: ${pts.length * 4}s (${pts.length} samples)`;
}

function syncSrvViewButtons() {
  $("srv-view-cards-btn").classList.toggle("active", state.srvViewMode === "cards");
  $("srv-view-detailed-btn").classList.toggle("active", state.srvViewMode === "detailed");
}
$("srv-view-cards-btn").addEventListener("click", () => {
  state.srvViewMode = "cards";
  localStorage.setItem("sanourah_srv_view", "cards");
  syncSrvViewButtons();
  renderServersGrid(true);
});
$("srv-view-detailed-btn").addEventListener("click", () => {
  state.srvViewMode = "detailed";
  localStorage.setItem("sanourah_srv_view", "detailed");
  syncSrvViewButtons();
  renderServersGrid(true);
});
$("srv-search-input").addEventListener("input", () => renderServersGrid(true));
$("srv-status-filter").addEventListener("change", () => renderServersGrid(true));

async function runBulkServerAction(action) {
  if (action === "stop_all" && !confirm("Gracefully stop ALL currently running servers?")) return;
  try {
    const res = await api("/api/servers/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    const count = (res.affected || []).length;
    const errs = (res.errors || []).length;
    toast(
      count
        ? `${action === "start_all" ? "Started" : "Stopping"} ${count} server(s)${errs ? ` (${errs} error(s))` : ""}`
        : `No servers needed ${action === "start_all" ? "starting" : "stopping"}`
    );
    await refreshAll();
  } catch (err) { toast(err.message, "err"); }
}
$("bulk-start-btn").addEventListener("click", () => runBulkServerAction("start_all"));
$("bulk-stop-btn").addEventListener("click", () => runBulkServerAction("stop_all"));

// ---- Servers Grid & Detailed View ----
function renderOnlineChipsHtml(players) {
  if (!players || !players.length) return `<span class="muted sm-text">0 online</span>`;
  return `<div class="player-chips">${players.map((p) => `<span class="player-chip">${esc(p)}</span>`).join("")}</div>`;
}

function renderServersGrid(force = false) {
  const grid = $("servers-grid");
  const net = state.stats?.network || {};
  const lanIp = net.lan_ip || location.hostname || "127.0.0.1";
  const q = ($("srv-search-input")?.value || "").trim().toLowerCase();
  const stFilter = $("srv-status-filter")?.value || "";

  const filtered = state.servers.filter((srv) => {
    if (q) {
      const hay = `${srv.name} ${srv.id} ${srv.software} ${srv.mc_version} ${srv.port}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    if (stFilter === "online") {
      if (!["online", "starting", "stopping"].includes(srv.state)) return false;
    } else if (stFilter === "offline") {
      if (srv.state !== "offline") return false;
    } else if (stFilter === "error") {
      if (srv.state !== "error" && srv.install_state !== "error") return false;
    }
    return true;
  });

  const hash = JSON.stringify([filtered, state.srvViewMode, state.catAesthetics, net.public_address || "", lanIp]);
  if (!force && hash === state._lastServersHash) return;
  state._lastServersHash = hash;

  if (!state.servers.length) {
    const nekoEmpty = state.catAesthetics === "cozy" || state.catAesthetics === "full"
      ? `<div class="muted mono" style="font-size:1.15rem;margin-bottom:8px">(=&#65293;&#969;&#65293;=) &nbsp;zzz</div>` : "";
    grid.className = "servers-grid";
    grid.innerHTML = `<div class="card" style="grid-column:1/-1;text-align:center;padding:42px;">
      ${nekoEmpty}<h3>No accessible servers yet</h3>
      <p class="muted">${state.role === "admin" ? "Click <strong>+ Create Server</strong> or <strong>Upload / Discover</strong> to deploy your first game server." : "Ask an admin to grant you access to a server under Users & Roles."}</p>
    </div>`;
    return;
  }

  if (!filtered.length) {
    grid.className = "servers-grid";
    grid.innerHTML = `<div class="card" style="grid-column:1/-1;text-align:center;padding:30px;">
      <p class="muted" style="margin:0">No servers match your current search/filter.</p>
    </div>`;
    return;
  }

  if (state.srvViewMode === "detailed") {
    grid.className = "servers-detailed-list";
    grid.innerHTML = filtered.map((srv) => {
      const perms = srv.my_permissions || {};
      const isRunning = srv.state === "online" || srv.state === "starting" || srv.state === "stopping";
      const pubAddr = getEffectivePublicAddress(srv);
      const addrText = pubAddr || `${lanIp}:${srv.port}`;
      const iconHtml = srv.has_icon
        ? `<img class="srv-icon-thumb" src="/api/servers/${encodeURIComponent(srv.id)}/icon?t=${srv.icon_mtime || 0}" alt="" />`
        : `<div class="srv-icon-thumb">${esc(srv.name.slice(0, 2).toUpperCase())}</div>`;
      return `
        <div class="server-detail-row" data-action="open-server" data-id="${esc(srv.id)}">
          <div class="server-detail-head">
            <div class="row-gap">
              ${iconHtml}
              <div>
                <div class="row-gap">
                  <strong style="font-size:1.08rem">${esc(srv.name)}</strong>
                  <span class="badge ${esc(srv.state)}">${esc(srv.state)}</span>
                  <span class="badge neutral">${esc(srv.software.toUpperCase())} ${esc(srv.mc_version)}</span>
                </div>
                <div class="muted sm-text">ID: <code>${esc(srv.id)}</code> &bull; Players: ${srv.online_count || 0}/${srv.max_players || 20}</div>
              </div>
            </div>
            <div class="row-gap">
              <button class="btn primary sm" data-action="open-server" data-id="${esc(srv.id)}">Manage</button>
              ${
                perms.can_start_stop && srv.install_state === "ready"
                  ? isRunning
                    ? `<button class="btn warn sm" data-action="quick-server" data-id="${esc(srv.id)}" data-op="restart">Restart</button><button class="btn danger sm" data-action="quick-server" data-id="${esc(srv.id)}" data-op="stop">Stop</button>`
                    : `<button class="btn ghost sm" data-action="quick-server" data-id="${esc(srv.id)}" data-op="start">Start</button>`
                  : ""
              }
              ${
                perms.is_admin && srv.install_state === "error"
                  ? `<button class="btn warn sm" data-action="repair-server" data-id="${esc(srv.id)}">Retry Install</button>`
                  : ""
              }
            </div>
          </div>
          <div class="server-detail-specs">
            <div class="spec-item"><span>Address</span><div class="row-gap" style="gap:4px"><code>${esc(addrText)}</code><button class="btn ghost xs" data-action="copy-text" data-text="${esc(addrText)}" data-msg="Copied address">Copy</button></div></div>
            <div class="spec-item"><span>Port</span><strong>${srv.port}</strong></div>
            <div class="spec-item"><span>Memory / CPU</span><strong>${srv.ram_mb || 0} / ${srv.memory_mb} MB &bull; ${srv.cpu_percent || 0}%</strong></div>
            <div class="spec-item"><span>Uptime</span><strong>${formatDuration(srv.uptime_sec)}</strong></div>
            <div class="spec-item"><span>${srv.java_major === 0 ? "Engine / Runtime" : "Java Runtime"}</span><strong>${srv.java_major === 0 ? (srv.software === "palworld" ? "Palworld UE5" : "Native") : `Java ${srv.java_major}`}</strong></div>
            <div class="spec-item"><span>Launch Mode</span><strong>${esc(srv.launch_mode)} (${esc(srv.launch_target)})</strong></div>
            <div class="spec-item"><span>Disk Size</span><strong>${srv.disk_mb} MB</strong></div>
            <div class="spec-item"><span>Automation</span><strong>${srv.auto_start ? "Boot-Start • " : ""}${srv.auto_restart ? "Crash-Restart" : "Manual"} &bull; ${srv.idle_stop_minutes ? `Idle ${srv.idle_stop_minutes}m` : "No idle stop"} &bull; ${srv.backup_enabled ? `Backup ${srv.backup_interval_hours}h` : "No auto-bkp"}</strong></div>
          </div>
          <div>
            <span class="muted sm-text">Players Online (${srv.online_count || 0}):</span>
            ${renderOnlineChipsHtml(srv.online_players)}
          </div>
          ${srv.install_error ? `<div class="alert error" style="margin:0">${esc(srv.install_error)}</div>` : ""}
        </div>`;
    }).join("");
    return;
  }

  grid.className = "servers-grid";
  grid.innerHTML = filtered.map((srv) => {
    const perms = srv.my_permissions || {};
    const isRunning = srv.state === "online" || srv.state === "starting" || srv.state === "stopping";
    const pubAddr = getEffectivePublicAddress(srv);
    const addrText = pubAddr || `${lanIp}:${srv.port}`;
    const players = srv.online_players || [];
    const ramPct = Math.min(100, Math.round(((srv.ram_mb || 0) / Math.max(1, srv.memory_mb || 1)) * 100));
    const iconHtml = srv.has_icon
      ? `<img class="srv-icon-thumb" src="/api/servers/${encodeURIComponent(srv.id)}/icon?t=${srv.icon_mtime || 0}" alt="" />`
      : `<div class="srv-icon-thumb">${esc(srv.name.slice(0, 2).toUpperCase())}</div>`;
    return `
      <div class="server-card" data-action="open-server" data-id="${esc(srv.id)}">
        <div class="server-card-top">
          <div class="row-gap" style="flex-wrap:nowrap;min-width:0">
            ${iconHtml}
            <div style="min-width:0">
              <h3 class="trunc-text">${esc(srv.name)}</h3>
              <div class="muted sm-text">${esc(srv.software.toUpperCase())} ${esc(srv.mc_version)} &bull; ${srv.java_major === 0 ? (srv.software === "palworld" ? "Palworld UE5" : "Native") : `Java ${srv.java_major}`}</div>
            </div>
          </div>
          <span class="badge ${esc(srv.state)}">${esc(srv.state)}</span>
        </div>
        <div class="server-addr-row">
          <code class="trunc-text" style="background:none;padding:0">${esc(addrText)}</code>
          <button class="btn ghost xs" data-action="copy-text" data-text="${esc(addrText)}" data-msg="Copied server address">Copy</button>
        </div>
        <div class="server-meta">
          <span>RAM: <strong>${srv.ram_mb || 0}</strong> / ${srv.memory_mb} MB</span>
          <span>CPU: <strong>${srv.cpu_percent || 0}%</strong></span>
          <span>Players: <strong>${srv.online_count || 0}/${srv.max_players || 20}</strong></span>
          <span>Disk: ${srv.disk_mb} MB</span>
        </div>
        <div class="progress-track" style="margin-top:0">
          <div class="progress-fill ${ramPct > 90 ? "danger" : ramPct > 75 ? "warn" : ""}" style="width:${ramPct}%"></div>
        </div>
        ${players.length ? renderOnlineChipsHtml(players.slice(0, 5)) : ""}
        ${srv.install_error ? `<div class="alert error" style="margin:0">${esc(srv.install_error)}</div>` : ""}
        <div class="server-card-actions">
          <button class="btn primary sm" data-action="open-server" data-id="${esc(srv.id)}">Manage</button>
          ${
            perms.can_start_stop && srv.install_state === "ready"
              ? isRunning
                ? `<button class="btn warn sm" data-action="quick-server" data-id="${esc(srv.id)}" data-op="restart">Restart</button><button class="btn danger sm" data-action="quick-server" data-id="${esc(srv.id)}" data-op="stop">Stop</button>`
                : `<button class="btn ghost sm" data-action="quick-server" data-id="${esc(srv.id)}" data-op="start">Start</button>`
              : ""
          }
          ${
            perms.is_admin && srv.install_state === "error"
              ? `<button class="btn warn sm" data-action="repair-server" data-id="${esc(srv.id)}">Retry Install</button>`
              : ""
          }
        </div>
      </div>`;
  }).join("");
}

async function quickAction(id, action) {
  try {
    await api(`/api/servers/${encodeURIComponent(id)}/${action}`, { method: "POST" });
    toast(`Server ${action} requested`);
    await refreshAll();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function repairServer(id) {
  try {
    await api(`/api/servers/${encodeURIComponent(id)}/reinstall`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    toast("Re-install started! Watch Console for live progress.");
    await refreshAll();
    openServer(id);
  } catch (err) {
    toast(err.message, "err");
  }
}

function firstVisibleServerTab() {
  const btn = Array.from(document.querySelectorAll("#view-server-detail .tab-btn")).find((b) => !b.classList.contains("hidden"));
  return btn?.dataset?.tab || "metrics";
}

async function openServer(id) {
  state.currentServerId = id;
  $("addon-updates-banner")?.classList.add("hidden");
  if ($("addon-updates-banner")) $("addon-updates-banner").innerHTML = "";
  if ($("addon-query")) $("addon-query").value = "";
  if ($("installed-addons-filter")) $("installed-addons-filter").value = "";
  if ($("props-search-input")) $("props-search-input").value = "";
  if ($("alog-search-input")) $("alog-search-input").value = "";
  if ($("alog-level-select")) $("alog-level-select").value = "";
  if ($("alog-search-results")) {
    $("alog-search-results").classList.add("hidden");
    $("alog-search-results").innerHTML = "";
  }
  switchView("server-detail");
  const srv = state.servers.find((s) => s.id === id) || (await api(`/api/servers/${encodeURIComponent(id)}`)).server;
  renderServerHero(srv);
  const startTab = srv?.my_permissions?.can_console ? "console" : firstVisibleServerTab();
  selectTab(startTab);
  if (srv?.my_permissions?.can_console) {
    openConsoleStream(id);
  } else {
    closeConsoleStream();
  }
}

// ---- Create Server Modal & Helpers ----
async function prefillNextPort(inputId, software = "") {
  try {
    const qs = software ? `?software=${encodeURIComponent(software)}` : "";
    const res = await api(`/api/servers/next-port${qs}`);
    if (res.port && $(inputId)) $(inputId).value = String(res.port);
  } catch {}
}

async function updateJavaHint(version, badgeId, software = "") {
  if (!version || !$(badgeId)) return;
  try {
    const swQ = software ? `&software=${encodeURIComponent(software)}` : "";
    const res = await api(`/api/mc/java-hint?version=${encodeURIComponent(version)}${swQ}`);
    $(badgeId).textContent = res.java_major === 0 ? "Native (No Java)" : `Java ${res.java_major}`;
  } catch {}
}

async function loadMcVersions(software, selectId = "cs-version", hintId = "cs-java-hint", preferredVer = "") {
  const sel = $(selectId);
  sel.innerHTML = "<option>Loading...</option>";
  try {
    const data = await api(`/api/mc/versions?software=${encodeURIComponent(software)}`);
    const vers = data.versions || [];
    sel.innerHTML = vers.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
    if (preferredVer && vers.includes(preferredVer)) sel.value = preferredVer;
    if (sel.value) updateJavaHint(sel.value, hintId, software);
  } catch (err) {
    sel.innerHTML = "";
    toast(err.message, "err");
  }
}

function getSelectedCreateSoftware() {
  const g = state.gamesCatalog.find((x) => x.id === state.createGame);
  if (state.createGame === "minecraft" || !g) {
    return document.querySelector('input[name="software"]:checked')?.value || "paper";
  }
  if (g.variants && g.variants.length > 1) {
    return document.querySelector('input[name="cs_variant"]:checked')?.value || g.variants[0].id;
  }
  return g.variants?.[0]?.id || g.software_ids?.[0] || g.id;
}

function renderTemplateSelector() {
  const wrap = $("cs-template-wrap");
  const sel = $("cs-template-select");
  if (!wrap || !sel) return;
  const list = state.templates || [];
  wrap.classList.toggle("hidden", !list.length);
  sel.innerHTML = list.map((t) => `<option value="${esc(t.id)}">${esc(t.name)} (${esc(t.game_id || t.software || "")})</option>`).join("");
}

function renderCreateGameCatalog() {
  const grid = $("cs-game-grid");
  const catsEl = $("cs-game-cats");
  if (!grid) return;
  const catalog = state.gamesCatalog || [];
  if (!catalog.length) {
    grid.innerHTML = `<p class="muted sm-text">Loading game catalog...</p>`;
    return;
  }
  const cats = ["all", ...Array.from(new Set(catalog.map((g) => g.category).filter(Boolean)))];
  if (catsEl) {
    catsEl.innerHTML = cats
      .map((c) => `<button type="button" class="chip ${state.createGameCat === c ? "active" : ""}" data-cs-cat="${esc(c)}">${esc(c === "all" ? "All Games" : c)}</button>`)
      .join("");
    catsEl.querySelectorAll("[data-cs-cat]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.createGameCat = btn.dataset.csCat || "all";
        renderCreateGameCatalog();
      })
    );
  }
  const q = (state.createGameFilter || "").trim().toLowerCase();
  const filtered = catalog.filter((g) => {
    if (state.createGameCat !== "all" && g.category !== state.createGameCat) return false;
    if (q) {
      const hay = `${g.name} ${g.id} ${g.category} ${g.tagline} ${(g.software_ids || []).join(" ")}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  if (!filtered.length) {
    grid.innerHTML = `<p class="muted sm-text">No games matched your filter.</p>`;
    return;
  }
  grid.innerHTML = filtered
    .map((g) => {
      const pf = g.preflight || { can_install: true, blockers: [], warnings: [] };
      const pfCls = !pf.can_install ? "offline" : pf.warnings?.length ? "starting" : "online";
      const pfTxt = !pf.can_install ? "Missing Prereqs" : pf.warnings?.length ? "Check Notes" : "Ready";
      return `<button type="button" class="sw-option game-choice-card" data-cs-game-pick="${esc(g.id)}">
        <div class="game-choice-head">
          <strong>${esc(g.name)}</strong>
          <span class="badge ${pfCls}">${esc(pfTxt)}</span>
        </div>
        <small>${esc(g.tagline || "")}</small>
        <div class="game-choice-meta">
          <span class="badge neutral">${esc(g.category || "Game")}</span>
          <span class="badge neutral">${esc(g.port_protocol || "TCP")} ${Number(g.default_port || 25565)}</span>
          <span class="badge neutral">${esc(g.disk_hint || "")}</span>
        </div>
      </button>`;
    })
    .join("");
  grid.querySelectorAll("[data-cs-game-pick]").forEach((btn) =>
    btn.addEventListener("click", () => selectCreateGame(btn.dataset.csGamePick))
  );
}

function showCreateStep1() {
  state.createGame = "";
  $("cs-error")?.classList.add("hidden");
  if ($("cs-modal-title")) $("cs-modal-title").textContent = "Create Server — Choose Game";
  $("cs-step-game")?.classList.remove("hidden");
  $("create-server-form")?.classList.add("hidden");
  renderCreateGameCatalog();
  renderTemplateSelector();
}

function selectCreateGame(gameId) {
  const g = state.gamesCatalog.find((x) => x.id === gameId);
  state.createGame = gameId || "minecraft";
  $("cs-error")?.classList.add("hidden");
  $("cs-step-game")?.classList.add("hidden");
  $("create-server-form")?.classList.remove("hidden");
  const gName = g?.name || (gameId === "palworld" ? "Palworld" : "Minecraft");
  if ($("cs-modal-title")) $("cs-modal-title").textContent = `Create ${gName} Server`;
  if ($("cs-selected-game-badge")) $("cs-selected-game-badge").textContent = gName;
  if ($("submit-create-btn")) $("submit-create-btn").textContent = `Create ${gName} Server`;
  if ($("cs-name")) $("cs-name").placeholder = `${gName} Server`;
  const proto = g?.port_protocol || "TCP";
  if ($("cs-port-label")) $("cs-port-label").textContent = `${proto} Game Port (auto-assigned)`;

  const varWrap = $("cs-variant-wrap");
  const varPicker = $("cs-variant-picker");
  const isMc = state.createGame === "minecraft";
  $("cs-mc-sw-wrap")?.classList.toggle("hidden", !isMc);
  if (!isMc && g?.variants && g.variants.length > 1 && varWrap && varPicker) {
    varWrap.classList.remove("hidden");
    varPicker.innerHTML = g.variants
      .map(
        (v, idx) =>
          `<label class="sw-option"><input type="radio" name="cs_variant" value="${esc(v.id)}" ${idx === 0 ? "checked" : ""} /><div><strong>${esc(v.label)}</strong><small>${esc(v.desc || "")}</small></div></label>`
      )
      .join("");
    varPicker.querySelectorAll('input[name="cs_variant"]').forEach((r) =>
      r.addEventListener("change", () => syncCreateModalForSoftware(r.value))
    );
  } else {
    varWrap?.classList.add("hidden");
  }

  const pfBox = $("cs-preflight-box");
  const submitBtn = $("submit-create-btn");
  const pf = g?.preflight || { can_install: true, blockers: [], warnings: [] };
  const lims = g?.limitations || [];
  if (pfBox) {
    const msgs = [];
    if (pf.blockers?.length) msgs.push(...pf.blockers.map((b) => `<strong>Blocker:</strong> ${esc(b)}`));
    if (pf.warnings?.length) msgs.push(...pf.warnings.map((w) => `<strong>Note:</strong> ${esc(w)}`));
    if (lims.length) msgs.push(...lims.map((l) => `${esc(l)}`));
    if (msgs.length) {
      pfBox.innerHTML = msgs.join("<br />");
      pfBox.className = `alert ${pf.can_install ? "warn" : "error"}`;
    } else {
      pfBox.classList.add("hidden");
    }
  }
  if (submitBtn) submitBtn.disabled = !pf.can_install;

  const extraPortsEl = $("cs-extra-ports");
  if (extraPortsEl) {
    if (g?.extra_ports?.length) {
      const baseP = Number(g.default_port || 25565);
      extraPortsEl.textContent =
        "Additional ports: " +
        g.extra_ports.map((ep) => `${ep.label} (${ep.protocol} ${baseP + Number(ep.offset || 0)})`).join(", ");
      extraPortsEl.classList.remove("hidden");
    } else {
      extraPortsEl.classList.add("hidden");
    }
  }

  const extraFieldsEl = $("cs-extra-fields");
  if (extraFieldsEl) {
    const fields = g?.extra_fields || [];
    extraFieldsEl.innerHTML = fields
      .map((f) => {
        if (f.type === "select" && Array.isArray(f.options)) {
          return `<label><span>${esc(f.label)}</span><select data-cs-extra="${esc(f.key)}">${f.options
            .map((o) => `<option value="${esc(o)}" ${String(o) === String(f.default ?? "") ? "selected" : ""}>${esc(o)}</option>`)
            .join("")}</select></label>`;
        }
        const itype = f.type === "number" ? "number" : f.type === "password" ? "password" : "text";
        return `<label><span>${esc(f.label)}</span><input data-cs-extra="${esc(f.key)}" type="${itype}" value="${esc(f.default ?? "")}" placeholder="${esc(f.placeholder || "")}" /></label>`;
      })
      .join("");
  }

  syncCreateModalForSoftware(getSelectedCreateSoftware());
  $("cs-name")?.focus();
}

function syncCreateModalForSoftware(sw) {
  const g = state.gamesCatalog.find((x) => x.id === state.createGame);
  const isMc = state.createGame === "minecraft" || !g;
  const isPal = sw === "palworld";
  $("cs-mc-sw-wrap")?.classList.toggle("hidden", !isMc);
  const verLbl = $("cs-version-label");
  if (verLbl) verLbl.textContent = isMc ? "Minecraft Version" : "Build / Branch";
  const motdLbl = $("cs-motd-label");
  if (motdLbl) motdLbl.textContent = isMc ? "MOTD" : "Server Description / Name";
  if ($("cs-motd")) {
    $("cs-motd").placeholder = isMc ? "Hosted on Sanourah" : `Hosted on Sanourah (${g?.name || sw})`;
  }
  $("cs-online-row")?.classList.toggle("hidden", !isMc);
  const needEula = g ? Boolean(g.requires_eula) : !isPal;
  $("cs-eula-row")?.classList.toggle("hidden", !needEula);
  if ($("cs-eula")) {
    $("cs-eula").required = needEula;
    if (!needEula) $("cs-eula").checked = true;
  }
  const ramInp = $("cs-ram");
  if (ramInp && g) {
    const minR = Number(g.min_ram_mb || 1024);
    const maxR = Math.max(minR, Number(g.max_ram_mb || 16384));
    const defR = Math.min(maxR, Math.max(minR, Number(g.default_ram_mb || 4096)));
    ramInp.min = String(minR);
    ramInp.max = String(maxR);
    ramInp.value = String(defR);
    syncRamLabel("cs-ram", "cs-ram-label");
  }
  prefillNextPort("cs-port", sw);
  loadMcVersions(sw, "cs-version", "cs-java-hint");
}

$("open-create-modal-btn").addEventListener("click", async () => {
  syncRamLabel("cs-ram", "cs-ram-label");
  await Promise.all([loadGamesCatalog(), loadTemplates()]);
  showCreateStep1();
  $("create-modal").classList.remove("hidden");
});
$("cs-game-search")?.addEventListener("input", (e) => {
  state.createGameFilter = e.target.value || "";
  renderCreateGameCatalog();
});
$("cs-template-create-btn")?.addEventListener("click", async () => {
  const tid = $("cs-template-select")?.value;
  const name = $("cs-template-name")?.value.trim();
  if (!tid || !name) return toast("Select a template and enter a server name", "err");
  const btn = $("cs-template-create-btn");
  btn.disabled = true;
  try {
    const res = await api("/api/templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ template_id: tid, name }),
    });
    $("create-modal").classList.add("hidden");
    if ($("cs-template-name")) $("cs-template-name").value = "";
    toast(`Created '${res.server.name}' from template`);
    await refreshAll();
    openServer(res.server.id);
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
});
$("cs-template-delete-btn")?.addEventListener("click", async () => {
  const tid = $("cs-template-select")?.value;
  if (!tid || !confirm("Delete this saved server template?")) return;
  try {
    await api(`/api/templates/${encodeURIComponent(tid)}`, { method: "DELETE" });
    await loadTemplates();
    renderTemplateSelector();
    toast("Template deleted");
  } catch (err) {
    toast(err.message, "err");
  }
});
$("cs-change-game-btn")?.addEventListener("click", showCreateStep1);
["close-create-modal-btn", "cancel-create-btn", "cancel-create-step1-btn"].forEach((id) =>
  $(id)?.addEventListener("click", () => $("create-modal").classList.add("hidden"))
);
document.querySelectorAll('input[name="software"]').forEach((r) =>
  r.addEventListener("change", () => syncCreateModalForSoftware(r.value))
);
$("cs-version").addEventListener("change", () => {
  updateJavaHint($("cs-version").value, "cs-java-hint", getSelectedCreateSoftware());
});

function syncRamLabel(inputId, labelId) {
  const inp = $(inputId);
  const lbl = $(labelId);
  if (!inp || !lbl) return;
  const mb = parseInt(inp.value, 10);
  lbl.textContent = `${mb} MB (${(mb / 1024).toFixed(1)} GB)`;
}

function bindRamLabel(inputId, labelId) {
  $(inputId)?.addEventListener("input", () => syncRamLabel(inputId, labelId));
}
bindRamLabel("cs-ram", "cs-ram-label");
bindRamLabel("imp-ram", "imp-ram-label");
bindRamLabel("impl-ram", "impl-ram-label");
bindRamLabel("pm-ram", "pm-ram-label");
bindRamLabel("cfg-ram", "cfg-ram-label");

$("create-server-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("cs-error").classList.add("hidden");
  const btn = $("submit-create-btn");
  btn.disabled = true;
  try {
    const chosenSw = getSelectedCreateSoftware();
    const g = state.gamesCatalog.find((x) => x.id === state.createGame);
    const needEula = g ? Boolean(g.requires_eula) : chosenSw !== "palworld";
    const gameConfig = {};
    document.querySelectorAll("[data-cs-extra]").forEach((el) => {
      const k = el.dataset.csExtra;
      if (k) gameConfig[k] = el.value;
    });
    const res = await api("/api/servers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("cs-name").value.trim(),
        software: chosenSw,
        mc_version: $("cs-version").value,
        port: parseInt($("cs-port").value, 10),
        memory_mb: parseInt($("cs-ram").value, 10),
        motd: $("cs-motd").value.trim(),
        online_mode: $("cs-online-mode").checked,
        eula_accepted: needEula ? $("cs-eula").checked : true,
        game_config: gameConfig,
      }),
    });
    $("create-modal").classList.add("hidden");
    $("create-server-form").reset();
    showCreateStep1();
    syncRamLabel("cs-ram", "cs-ram-label");
    toast(`Server '${res.server.name}' created — installing runtime & files...`);
    await refreshAll();
    openServer(res.server.id);
  } catch (err) {
    $("cs-error").textContent = err.message;
    $("cs-error").classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
});

// ---- Discover (Modrinth + CurseForge Filters + Grid / Pictures / List Views) ----
function syncBrowseViewButtons() {
  ["mr", "cf", "addon"].forEach((prefix) => {
    ["grid", "pictures", "list"].forEach((mode) => {
      const btn = $(`${prefix}-view-${mode}`);
      if (btn) btn.classList.toggle("active", state.browseView === mode);
    });
  });
}

function setBrowseView(mode, rerender = true) {
  state.browseView = mode || "grid";
  localStorage.setItem("sanourah_browse_view", state.browseView);
  syncBrowseViewButtons();
  if (rerender) {
    if (state._lastMrData) renderModrinthResults(state._lastMrData);
    if (state._lastCfData) renderCurseforgeResults(state._lastCfData);
    if (state._lastAddonItems.length && state.currentServerId) renderServerAddonItems(state._lastAddonItems, true);
  }
}

["mr", "cf", "addon"].forEach((prefix) => {
  ["grid", "pictures", "list"].forEach((mode) => {
    const btn = $(`${prefix}-view-${mode}`);
    if (btn) btn.addEventListener("click", () => setBrowseView(mode, true));
  });
});

function renderCatalogCards(box, items, viewMode, opts = {}) {
  const mode = viewMode || "grid";
  const setCatalogLayout = (cls) => {
    box.classList.remove("browse-grid", "pictures-grid", "list-stack");
    box.classList.add(cls);
  };
  if (!items.length) {
    setCatalogLayout("list-stack");
    box.innerHTML = `<p class="muted sm-text">${esc(opts.emptyText || "No matching results found.")}</p>`;
    return;
  }

  const renderCardClickAttrs = (it) =>
    it.cardAction ? `data-action="${esc(it.cardAction)}" data-key="${esc(it.key)}"` : "";

  if (mode === "list") {
    setCatalogLayout("list-stack");
    box.innerHTML = items.map((it) => {
      const iconUrl = safeHttpUrl(it.icon);
      const linkUrl = safeHttpUrl(it.url);
      return `
      <div class="list-item">
        <div class="addon-meta">
          ${iconUrl ? `<img class="addon-icon" src="${esc(iconUrl)}" alt="" loading="lazy" />` : `<div class="addon-icon"></div>`}
          <div>
            <div class="addon-title">
              ${linkUrl ? `<a href="${esc(linkUrl)}" target="_blank" rel="noopener noreferrer">${esc(it.title)}</a>` : esc(it.title)}
              <span class="muted sm-text">by ${esc(it.author)} &bull; ${formatDownloads(it.downloads)} dl${it.badge ? ` &bull; ${esc(it.badge)}` : ""}</span>
            </div>
            <div class="addon-desc">${esc(it.desc)}</div>
          </div>
        </div>
        <div class="row-gap">${it.actionHtml}</div>
      </div>`;
    }).join("");
    return;
  }

  if (mode === "pictures") {
    setCatalogLayout("pictures-grid");
    box.innerHTML = items.map((it) => {
      const cover = safeHttpUrl(it.cover);
      const icon = safeHttpUrl(it.icon);
      const artHtml = cover
        ? `<img class="cover-img" src="${esc(cover)}" alt="" loading="lazy" />`
        : icon
        ? `<img class="blur-bg" src="${esc(icon)}" alt="" loading="lazy" /><img class="center-icon" src="${esc(icon)}" alt="" loading="lazy" />`
        : `<div class="browse-cover-badge" style="position:static">No Image</div>`;
      return `
        <div class="pic-card" title="${esc(it.title)}" ${renderCardClickAttrs(it)}>
          ${artHtml}
          <div class="browse-cover-badge">${esc(it.badge || formatDownloads(it.downloads))}</div>
          <div class="pic-overlay">
            <div style="min-width:0">
              <div class="pic-title">${esc(it.title)}</div>
              <div class="sm-text" style="color:#cbd5e1;font-size:0.74rem">${esc(it.author)} &bull; ${formatDownloads(it.downloads)}</div>
            </div>
            <div class="stop-prop">${it.actionHtml}</div>
          </div>
        </div>`;
    }).join("");
    return;
  }

  // Visual Grid Mode (default)
  setCatalogLayout("browse-grid");
  box.innerHTML = items.map((it) => {
    const cover = safeHttpUrl(it.cover);
    const icon = safeHttpUrl(it.icon);
    const linkUrl = safeHttpUrl(it.url);
    const coverHtml = cover
      ? `<img class="cover-img" src="${esc(cover)}" alt="" loading="lazy" />`
      : icon
      ? `<img class="blur-bg" src="${esc(icon)}" alt="" loading="lazy" /><img class="center-icon" src="${esc(icon)}" alt="" loading="lazy" />`
      : `<div class="muted sm-text">No Preview</div>`;
    return `
      <div class="browse-card">
        <div class="browse-cover" ${renderCardClickAttrs(it)}>
          ${coverHtml}
          <span class="browse-cover-badge">${esc(it.badge || "")} &bull; ${formatDownloads(it.downloads)}</span>
        </div>
        <div class="browse-body">
          <div class="browse-head">
            ${icon ? `<img class="addon-icon" src="${esc(icon)}" alt="" loading="lazy" style="width:32px;height:32px" />` : ""}
            <div style="min-width:0">
              <div class="addon-title trunc-text">
                ${linkUrl ? `<a href="${esc(linkUrl)}" target="_blank" rel="noopener noreferrer">${esc(it.title)}</a>` : esc(it.title)}
              </div>
              <div class="muted sm-text" style="font-size:0.76rem">by ${esc(it.author)}</div>
            </div>
          </div>
          <div class="addon-desc">${esc(it.desc)}</div>
          <div class="browse-foot">
            <span class="muted sm-text trunc-text">${esc(it.subMeta || "")}</span>
            <div class="row-gap">${it.actionHtml}</div>
          </div>
        </div>
      </div>`;
  }).join("");
}

document.querySelectorAll(".mp-tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".mp-tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".mp-tab-panel").forEach((p) => p.classList.add("hidden"));
    btn.classList.add("active");
    $(`mptab-${btn.dataset.mptab}`).classList.remove("hidden");
    if (btn.dataset.mptab === "modrinth") {
      initModrinthDiscover();
    }
    if (btn.dataset.mptab === "curseforge") {
      $("cf-key-missing-alert").classList.toggle("hidden", Boolean(state.stats?.curseforge_configured));
      initCurseforgeDiscover();
    }
    if (btn.dataset.mptab === "upload") syncImportSoftwareUi();
  });
});

async function ensureModrinthTags() {
  if (state.mrTags) return state.mrTags;
  state.mrTags = await api("/api/modrinth/tags");
  const verSel = $("mr-version");
  verSel.innerHTML = `<option value="">All MC Versions</option>` +
    state.mrTags.game_versions.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
  return state.mrTags;
}

function populateModrinthFiltersForType(ptype, loaderSelId, catSelId) {
  if (!state.mrTags) return;
  const loaderSel = $(loaderSelId);
  const catSel = $(catSelId);
  if (loaderSel) {
    const prevLoader = loaderSel.value;
    const loaders = state.mrTags.loaders.filter(
      (l) => !ptype || (l.supported_project_types || []).includes(ptype)
    );
    loaderSel.innerHTML = `<option value="">All Loaders</option>` +
      loaders.map((l) => `<option value="${esc(l.name)}">${esc(l.name)}</option>`).join("");
    if (prevLoader && loaders.some((l) => l.name === prevLoader)) loaderSel.value = prevLoader;
  }
  if (catSel) {
    const prevCat = catSel.value;
    const cats = state.mrTags.categories.filter((c) => !ptype || c.project_type === ptype);
    catSel.innerHTML = `<option value="">All Categories</option>` +
      cats.map((c) => `<option value="${esc(c.name)}">${esc(c.name)} (${esc(c.header)})</option>`).join("");
    if (prevCat && cats.some((c) => c.name === prevCat)) catSel.value = prevCat;
  }
}

async function initModrinthDiscover() {
  await ensureModrinthTags();
  populateModrinthFiltersForType(state.mrType, "mr-loader", "mr-category");
  syncBrowseViewButtons();
  if (!$("mr-results").innerHTML.trim()) runModrinthDiscover(0);
}

document.querySelectorAll("#mr-type-pills .type-pill").forEach((pill) => {
  pill.addEventListener("click", () => {
    document.querySelectorAll("#mr-type-pills .type-pill").forEach((p) => p.classList.remove("active"));
    pill.classList.add("active");
    state.mrType = pill.dataset.ptype;
    populateModrinthFiltersForType(state.mrType, "mr-loader", "mr-category");
    runModrinthDiscover(0);
  });
});

["mr-sort", "mr-version", "mr-loader", "mr-category", "mr-env", "mr-opensource"].forEach((id) => {
  $(id).addEventListener("change", () => runModrinthDiscover(0));
});
$("mr-q").addEventListener("input", debounce(() => runModrinthDiscover(0), 300));
$("mr-discover-form").addEventListener("submit", (e) => { e.preventDefault(); runModrinthDiscover(0); });
$("mr-prev-btn").addEventListener("click", () => runModrinthDiscover(Math.max(0, state.mrOffset - 20)));
$("mr-next-btn").addEventListener("click", () => runModrinthDiscover(state.mrOffset + 20));

function renderModrinthResults(data) {
  state._lastMrData = data;
  const box = $("mr-results");
  const total = data.total_hits || 0;
  const page = Math.floor(state.mrOffset / 20) + 1;
  $("mr-total-label").textContent = `${total.toLocaleString()} results found`;
  $("mr-page-label").textContent = `Page ${page}`;
  $("mr-prev-btn").disabled = state.mrOffset <= 0;
  $("mr-next-btn").disabled = state.mrOffset + 20 >= total;

  const items = (data.hits || []).map((p) => {
    const key = `mr:${p.project_id}`;
    state._catalogCache[key] = p;
    const isPack = p.project_type === "modpack";
    const isServerListing = p.project_type === "minecraft_java_server";
    const cover = p.featured_gallery || (p.gallery && p.gallery[0]) || "";
    const safeUrl = safeHttpUrl(p.url);
    const actionHtml = isPack
      ? `<button class="btn primary xs" data-action="open-pack" data-key="${esc(key)}">Create Server</button>`
      : isServerListing
      ? (safeUrl ? `<a class="btn ghost xs" href="${esc(safeUrl)}" target="_blank" rel="noopener noreferrer">Open Page</a>` : "")
      : `<button class="btn primary xs" data-action="open-mr-ver" data-key="${esc(key)}">Install / DL</button>`;
    const cardAction = isPack ? "open-pack" : !isServerListing ? "open-mr-ver" : "";
    return {
      key,
      title: p.title,
      author: p.author,
      desc: p.description,
      icon: p.icon_url,
      cover,
      url: p.url,
      downloads: p.downloads,
      badge: p.project_type,
      subMeta: `${p.server_side || "?"} srv`,
      actionHtml,
      cardAction,
    };
  });
  renderCatalogCards(box, items, state.browseView, { emptyText: "No matching Modrinth projects found." });
}

async function runModrinthDiscover(offset) {
  state.mrOffset = offset;
  const reqId = ++state._mrReqSeq;
  const box = $("mr-results");
  if (!box.children.length) {
    box.innerHTML = `<p class="muted sm-text" style="grid-column:1/-1">Loading Modrinth...</p>`;
  } else {
    box.classList.add("is-loading");
  }
  if ($("mr-total-label")) $("mr-total-label").textContent = "Loading...";
  try {
    const qs = new URLSearchParams({
      q: $("mr-q").value.trim(),
      project_type: state.mrType,
      sort: $("mr-sort").value,
      mc_version: $("mr-version").value,
      loaders: $("mr-loader").value,
      categories: $("mr-category").value,
      environment: $("mr-env").value,
      open_source: String($("mr-opensource").checked),
      limit: "20",
      offset: String(offset),
    });
    const data = await api(`/api/modrinth/search?${qs.toString()}`);
    if (reqId !== state._mrReqSeq) return;
    renderModrinthResults(data);
  } catch (err) {
    if (reqId !== state._mrReqSeq) return;
    box.innerHTML = `<div class="alert error" style="grid-column:1/-1">${esc(err.message)}</div>`;
  } finally {
    if (reqId === state._mrReqSeq) box.classList.remove("is-loading");
  }
}

// ---- Full CurseForge Browser (Fixed category classId, banner/screenshots & links) ----
async function ensureCurseforgeTags() {
  if (state.cfTags) return state.cfTags;
  try {
    state.cfTags = await api("/api/curseforge/tags");
    const verSel = $("mp-cf-version");
    if (verSel) {
      verSel.innerHTML = `<option value="">All MC Versions</option>` +
        (state.cfTags.game_versions || []).map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
    }
    return state.cfTags;
  } catch {
    return null;
  }
}

function populateCurseforgeCategories(classId, selEl) {
  if (!state.cfTags || !selEl) return;
  const cats = (state.cfTags.categories || []).filter(
    (c) => Number(c.class_id ?? c.classId) === Number(classId)
  );
  selEl.innerHTML = `<option value="0">All Categories</option>` +
    cats.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join("");
}

function syncCurseforgeLoaderVisibility(classId) {
  const loaderSel = $("mp-cf-loader");
  if (!loaderSel) return;
  const show = Number(classId) === 4471 || Number(classId) === 6;
  loaderSel.classList.toggle("hidden", !show);
  if (!show) loaderSel.value = "";
}

async function initCurseforgeDiscover() {
  await ensureCurseforgeTags();
  populateCurseforgeCategories(state.cfClassId, $("mp-cf-category"));
  syncCurseforgeLoaderVisibility(state.cfClassId);
  syncBrowseViewButtons();
  if (!state._lastCfData && state.stats?.curseforge_configured) {
    runCurseforgeDiscover(0);
  }
}

document.querySelectorAll("#cf-type-pills .type-pill").forEach((pill) => {
  pill.addEventListener("click", () => {
    document.querySelectorAll("#cf-type-pills .type-pill").forEach((p) => p.classList.remove("active"));
    pill.classList.add("active");
    state.cfClassId = parseInt(pill.dataset.classid, 10) || 4471;
    populateCurseforgeCategories(state.cfClassId, $("mp-cf-category"));
    syncCurseforgeLoaderVisibility(state.cfClassId);
    runCurseforgeDiscover(0);
  });
});

["mp-cf-sort", "mp-cf-version", "mp-cf-loader", "mp-cf-category"].forEach((id) => {
  $(id).addEventListener("change", () => runCurseforgeDiscover(0));
});
$("mp-cf-q").addEventListener("input", debounce(() => runCurseforgeDiscover(0), 320));
$("mp-cf-form").addEventListener("submit", (e) => { e.preventDefault(); runCurseforgeDiscover(0); });
$("cf-prev-btn").addEventListener("click", () => runCurseforgeDiscover(Math.max(0, state.cfOffset - 20)));
$("cf-next-btn").addEventListener("click", () => runCurseforgeDiscover(state.cfOffset + 20));

function renderCurseforgeResults(data) {
  state._lastCfData = data;
  const box = $("mp-cf-results");
  const hits = data.hits || data.results || [];
  const total = data.total_hits || hits.length;
  const page = Math.floor(state.cfOffset / 20) + 1;
  $("cf-total-label").textContent = `${total.toLocaleString()} results found`;
  $("cf-page-label").textContent = `Page ${page}`;
  $("cf-prev-btn").disabled = state.cfOffset <= 0;
  $("cf-next-btn").disabled = state.cfOffset + 20 >= total;

  const classLabel = { 4471: "Modpack", 6: "Mod", 12: "Resource Pack", 6552: "Shader", 6945: "Data Pack", 5: "Plugin", 17: "World" };
  const items = hits.map((p) => {
    const key = `cf:${p.id}`;
    const shots = normalizeScreenshots(p.screenshots);
    const enriched = { ...p, screenshots: shots, url: p.url || p.website_url || "", class_id: Number(p.class_id || state.cfClassId) };
    state._catalogCache[key] = enriched;
    const isPack = enriched.class_id === 4471;
    const cover = p.banner_url || shots[0] || "";
    const actionHtml = isPack
      ? `<button class="btn primary xs" data-action="open-pack" data-key="${esc(key)}">Create Server</button>`
      : `<button class="btn primary xs" data-action="open-cf-ver" data-key="${esc(key)}">Install / DL</button>`;
    return {
      key,
      title: p.name,
      author: p.author,
      desc: p.summary,
      icon: p.icon_url,
      cover,
      url: enriched.url,
      downloads: p.downloads,
      badge: classLabel[enriched.class_id] || "CurseForge",
      subMeta: (p.categories || []).slice(0, 2).join(", "),
      actionHtml,
      cardAction: isPack ? "open-pack" : "open-cf-ver",
    };
  });
  renderCatalogCards(box, items, state.browseView, { emptyText: "No CurseForge results found." });
}

async function runCurseforgeDiscover(offset) {
  state.cfOffset = offset;
  const reqId = ++state._cfReqSeq;
  const box = $("mp-cf-results");
  if (!box.children.length) {
    box.innerHTML = `<p class="muted sm-text" style="grid-column:1/-1">Searching CurseForge...</p>`;
  } else {
    box.classList.add("is-loading");
  }
  if ($("cf-total-label")) $("cf-total-label").textContent = "Searching...";
  try {
    const qs = new URLSearchParams({
      q: $("mp-cf-q").value.trim(),
      class_id: String(state.cfClassId),
      sort: $("mp-cf-sort").value,
      mc_version: $("mp-cf-version").value,
      loader: $("mp-cf-loader").value,
      category_id: $("mp-cf-category").value || "0",
      limit: "20",
      offset: String(offset),
    });
    const data = await api(`/api/curseforge/search?${qs.toString()}`);
    if (reqId !== state._cfReqSeq) return;
    renderCurseforgeResults(data);
  } catch (err) {
    if (reqId !== state._cfReqSeq) return;
    box.innerHTML = `<div class="alert error" style="grid-column:1/-1">${esc(err.message)}</div>`;
  } finally {
    if (reqId === state._cfReqSeq) box.classList.remove("is-loading");
  }
}

function populateModalGallery(screenshots, desc) {
  const gal = $("mvm-gallery");
  const imgs = normalizeScreenshots(screenshots).map(safeHttpUrl).filter(Boolean);
  if (imgs.length) {
    gal.innerHTML = imgs.map((u) => `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer"><img src="${esc(u)}" alt="" loading="lazy" /></a>`).join("");
    gal.classList.remove("hidden");
  } else {
    gal.innerHTML = "";
    gal.classList.add("hidden");
  }
  $("mvm-desc").textContent = desc || "";
}

async function openMrVersionModal(cached) {
  const mSeq = ++state._modalReqSeq;
  const projectId = cached.project_id;
  const title = cached.title || projectId;
  const projectType = cached.project_type || "mod";
  state.mrModalProject = { source: "modrinth", projectId, title, projectType };
  $("mvm-title").textContent = title;
  $("mvm-deps").classList.add("hidden");
  if ($("mvm-direct-dl")) $("mvm-direct-dl").href = "#";
  populateModalGallery(cached.gallery || (cached.featured_gallery ? [cached.featured_gallery] : []), cached.description || "");
  $("mvm-version").innerHTML = `<option value="">Loading versions...</option>`;
  const srvSel = $("mvm-server");
  const eligible = state.servers.filter((s) => s.install_state === "ready" && s.my_permissions?.can_mods);
  srvSel.innerHTML = eligible.length
    ? eligible.map((s) => `<option value="${esc(s.id)}">${esc(s.name)} (${esc(s.software)} ${esc(s.mc_version)})</option>`).join("")
    : `<option value="">No permitted servers ready</option>`;
  if (state.currentServerId && eligible.some((s) => s.id === state.currentServerId)) {
    srvSel.value = state.currentServerId;
  }
  $("mvm-install-btn").disabled = true;
  $("mvm-install-btn").classList.remove("hidden");
  $("mvm-auto-deps-wrap").classList.remove("hidden");
  $("mr-ver-modal").classList.remove("hidden");

  try {
    const data = await api(`/api/modrinth/project/${encodeURIComponent(projectId)}/versions`);
    if (mSeq !== state._modalReqSeq) return;
    const vers = data.versions || [];
    $("mvm-version").innerHTML = vers.length
      ? vers.map((v) => `<option value="${esc(v.id)}" data-url="${esc(v.url)}">${esc(v.version_number)} (${esc((v.game_versions || []).slice(0, 3).join(", "))} ${esc((v.loaders || []).join("/"))})</option>`).join("")
      : `<option value="">No compatible versions found</option>`;
    $("mvm-install-btn").disabled = eligible.length === 0 || !vers.length;
    const syncDlAndDeps = () => {
      const opt = $("mvm-version").selectedOptions[0];
      $("mvm-direct-dl").href = safeHttpUrl(opt?.dataset?.url) || "#";
      const cur = vers.find((x) => x.id === $("mvm-version").value);
      const reqDeps = (cur?.dependencies || []).filter((d) => d.dependency_type === "required");
      if (reqDeps.length) {
        $("mvm-deps").textContent = `Requires ${reqDeps.length} required dependency project(s) — ${state.panelName || "Sanourah"} will install them automatically when auto-install is checked.`;
        $("mvm-deps").classList.remove("hidden");
      } else {
        $("mvm-deps").classList.add("hidden");
      }
    };
    $("mvm-version").onchange = syncDlAndDeps;
    syncDlAndDeps();
  } catch (err) {
    if (mSeq !== state._modalReqSeq) return;
    $("mvm-version").innerHTML = `<option value="">Failed to load versions</option>`;
    $("mvm-install-btn").disabled = true;
    toast(err.message, "err");
  }
}

async function openCfItemModal(cached) {
  const mSeq = ++state._modalReqSeq;
  const modId = cached.id;
  const classId = Number(cached.class_id || 6);
  state.mrModalProject = { source: "curseforge", modId, classId, title: cached.name || `CurseForge #${modId}` };
  $("mvm-title").textContent = state.mrModalProject.title;
  $("mvm-deps").classList.add("hidden");
  populateModalGallery(cached.screenshots || [], cached.summary || "");
  $("mvm-version").innerHTML = `<option value="">Loading CurseForge files...</option>`;
  const srvSel = $("mvm-server");
  const eligible = state.servers.filter((s) => s.install_state === "ready" && s.my_permissions?.can_mods);
  srvSel.innerHTML = eligible.length
    ? eligible.map((s) => `<option value="${esc(s.id)}">${esc(s.name)} (${esc(s.software)} ${esc(s.mc_version)})</option>`).join("")
    : `<option value="">No permitted servers ready</option>`;
  if (state.currentServerId && eligible.some((s) => s.id === state.currentServerId)) {
    srvSel.value = state.currentServerId;
  }
  const installSupported = classId !== 17;
  $("mvm-install-btn").disabled = true;
  $("mvm-install-btn").classList.toggle("hidden", !installSupported);
  $("mvm-auto-deps-wrap").classList.add("hidden");
  $("mr-ver-modal").classList.remove("hidden");

  try {
    const data = await api(`/api/modpacks/curseforge/${encodeURIComponent(modId)}/files`);
    if (mSeq !== state._modalReqSeq) return;
    const files = data.files || [];
    $("mvm-version").innerHTML = files.length
      ? files.map((f) => `<option value="${esc(f.id)}" data-url="${esc(f.downloadUrl || cached.url || "#")}">${esc(f.displayName || f.fileName)}</option>`).join("")
      : `<option value="">No files found</option>`;
    $("mvm-install-btn").disabled = eligible.length === 0 || !installSupported || !files.length;
    const syncDl = () => {
      const opt = $("mvm-version").selectedOptions[0];
      $("mvm-direct-dl").href = safeHttpUrl(opt?.dataset?.url) || "#";
    };
    $("mvm-version").onchange = syncDl;
    syncDl();
  } catch (err) {
    if (mSeq !== state._modalReqSeq) return;
    $("mvm-version").innerHTML = `<option value="">Failed to load files</option>`;
    $("mvm-install-btn").disabled = true;
    toast(err.message, "err");
  }
}

$("close-mvm-btn").addEventListener("click", () => $("mr-ver-modal").classList.add("hidden"));
$("mvm-install-btn").addEventListener("click", async () => {
  const sid = $("mvm-server").value;
  const vid = $("mvm-version").value;
  if (!sid || !vid) return;
  const btn = $("mvm-install-btn");
  btn.disabled = true;
  btn.textContent = "Installing...";
  try {
    let res;
    if (state.mrModalProject.source === "curseforge") {
      res = await api(`/api/servers/${encodeURIComponent(sid)}/addons/curseforge/install`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mod_id: parseInt(state.mrModalProject.modId, 10),
          file_id: parseInt(vid, 10),
          class_id: parseInt(state.mrModalProject.classId || 6, 10),
        }),
      });
    } else {
      res = await api(`/api/servers/${encodeURIComponent(sid)}/addons/install`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: state.mrModalProject.projectId,
          version_id: vid,
          project_type: state.mrModalProject.projectType,
          install_deps: Boolean($("mvm-auto-deps")?.checked),
        }),
      });
    }
    $("mr-ver-modal").classList.add("hidden");
    const depsCount = (res.installed_deps || []).length;
    toast(`Installed ${res.filename}${depsCount ? ` (+${depsCount} dependency mod${depsCount > 1 ? "s" : ""})` : ""}`);
    if (state.currentServerId === sid && state.currentTab === "addons") loadInstalledAddons();
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Install to Server";
  }
});

async function openPackModal(source, id, title) {
  const mSeq = ++state._modalReqSeq;
  state.packInstallMeta = { source, id };
  $("pm-error").classList.add("hidden");
  $("pm-title").textContent = `Install ${title}`;
  $("pm-name").value = String(title || "").slice(0, 48);
  $("pm-version").innerHTML = `<option value="">Loading versions...</option>`;
  $("submit-pack-btn").disabled = true;
  syncRamLabel("pm-ram", "pm-ram-label");
  $("pack-modal").classList.remove("hidden");
  prefillNextPort("pm-port");
  try {
    if (source === "modrinth") {
      const data = await api(`/api/modpacks/modrinth/${encodeURIComponent(id)}/versions`);
      if (mSeq !== state._modalReqSeq) return;
      const vers = data.versions || [];
      $("pm-version").innerHTML = vers.length
        ? vers.map((v) => `<option value="${esc(v.id)}">${esc(v.version_number)} (${esc((v.game_versions || [])[0] || "")} ${esc((v.loaders || []).join("/"))})</option>`).join("")
        : `<option value="">No versions found</option>`;
      $("submit-pack-btn").disabled = vers.length === 0;
    } else {
      const data = await api(`/api/modpacks/curseforge/${encodeURIComponent(id)}/files`);
      if (mSeq !== state._modalReqSeq) return;
      const files = data.files || [];
      $("pm-version").innerHTML = files.length
        ? files.map((f) => `<option value="${esc(f.id)}">${esc(f.displayName || f.fileName)}${f.serverPackFileId || f.isServerPack ? " [Server Pack]" : ""}</option>`).join("")
        : `<option value="">No files found</option>`;
      $("submit-pack-btn").disabled = files.length === 0;
    }
  } catch (err) {
    if (mSeq !== state._modalReqSeq) return;
    $("pm-version").innerHTML = `<option value="">Failed to load versions</option>`;
    $("submit-pack-btn").disabled = true;
    $("pm-error").textContent = err.message;
    $("pm-error").classList.remove("hidden");
  }
}
["close-pack-modal-btn", "cancel-pack-btn"].forEach((id) =>
  $(id).addEventListener("click", () => $("pack-modal").classList.add("hidden"))
);

$("pack-install-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("pm-error").classList.add("hidden");
  const btn = $("submit-pack-btn");
  btn.disabled = true;
  try {
    const meta = state.packInstallMeta;
    const common = {
      name: $("pm-name").value.trim(),
      port: parseInt($("pm-port").value, 10),
      memory_mb: parseInt($("pm-ram").value, 10),
      online_mode: $("pm-online-mode").checked,
      eula_accepted: $("pm-eula").checked,
    };
    const ep = meta.source === "modrinth" ? "/api/servers/import-modrinth" : "/api/servers/import-curseforge";
    const body = meta.source === "modrinth"
      ? { ...common, project_id: meta.id, version_id: $("pm-version").value }
      : { ...common, mod_id: parseInt(meta.id, 10), file_id: parseInt($("pm-version").value, 10) };
    const res = await api(ep, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    $("pack-modal").classList.add("hidden");
    toast("Modpack install started!");
    await refreshAll();
    openServer(res.server.id);
  } catch (err) {
    $("pm-error").textContent = err.message;
    $("pm-error").classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
});

// Archive Upload / URL Import
const dz = $("imp-dropzone");
dz.addEventListener("click", () => $("imp-file-input").click());
dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
dz.addEventListener("drop", (e) => {
  e.preventDefault();
  dz.classList.remove("dragover");
  if (e.dataTransfer.files.length) setPendingImportFile(e.dataTransfer.files[0]);
});
$("imp-file-input").addEventListener("change", (e) => {
  if (e.target.files.length) setPendingImportFile(e.target.files[0]);
});
function syncImportSoftwareUi() {
  const sw = $("imp-software")?.value || "auto";
  const isPal = sw === "palworld";
  $("imp-java-wrap")?.classList.toggle("hidden", isPal);
  $("imp-online-wrap")?.classList.toggle("hidden", isPal);
  $("imp-eula-wrap")?.classList.toggle("hidden", isPal);
  if ($("imp-eula")) {
    $("imp-eula").required = !isPal && sw !== "auto";
    if (isPal) $("imp-eula").checked = true;
  }
  prefillNextPort("imp-port", isPal ? "palworld" : "paper");
}
$("imp-software")?.addEventListener("change", syncImportSoftwareUi);
syncImportSoftwareUi();

$("impl-software")?.addEventListener("change", () => {
  const sw = $("impl-software").value;
  prefillNextPort("impl-port", sw === "palworld" ? "palworld" : "paper");
});

function setPendingImportFile(file) {
  state.pendingUploadFile = file;
  $("imp-file-label").textContent = `Selected: ${file.name} (${formatBytes(file.size)})`;
  if (!$("imp-name").value.trim()) $("imp-name").value = file.name.replace(/\.(tar\.gz|tgz|zip|mrpack|jar)$/i, "").slice(0, 48);
}

$("import-archive-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("imp-error").classList.add("hidden");
  const btn = $("imp-submit-btn");
  const urlVal = $("imp-url").value.trim();
  const file = state.pendingUploadFile;
  if (!file && !urlVal) {
    $("imp-error").textContent = "Select a file or enter a direct download URL.";
    $("imp-error").classList.remove("hidden");
    return;
  }
  const swChoice = $("imp-software")?.value || "auto";
  btn.disabled = true;
  try {
    let createdServer;
    if (file) {
      const qs = new URLSearchParams({
        name: $("imp-name").value.trim(),
        software: swChoice,
        port: $("imp-port").value,
        memory_mb: $("imp-ram").value,
        java_major: $("imp-java").value,
        online_mode: String($("imp-online-mode").checked),
        eula_accepted: String(swChoice === "palworld" ? true : $("imp-eula").checked),
        filename: file.name,
      });
      $("imp-progress-wrap").classList.remove("hidden");
      createdServer = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", `/api/servers/import-upload?${qs.toString()}`);
        xhr.upload.onprogress = (ev) => {
          if (ev.lengthComputable) {
            const pct = Math.round((ev.loaded / ev.total) * 100);
            $("imp-progress-pct").textContent = `${pct}%`;
            $("imp-progress-bar").style.width = `${pct}%`;
          }
        };
        xhr.onload = () => {
          try {
            const resp = JSON.parse(xhr.responseText);
            if (xhr.status >= 200 && xhr.status < 300) resolve(resp.server);
            else reject(new Error(resp.error || `Upload failed (${xhr.status})`));
          } catch { reject(new Error(`Upload failed (${xhr.status})`)); }
        };
        xhr.onerror = () => reject(new Error("Network error during upload."));
        xhr.send(file);
      });
    } else {
      const res = await api("/api/servers/import-url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: $("imp-name").value.trim(),
          software: swChoice,
          port: parseInt($("imp-port").value, 10),
          memory_mb: parseInt($("imp-ram").value, 10),
          java_major: parseInt($("imp-java").value, 10),
          online_mode: $("imp-online-mode").checked,
          eula_accepted: swChoice === "palworld" ? true : $("imp-eula").checked,
          url: urlVal,
        }),
      });
      createdServer = res.server;
    }
    state.pendingUploadFile = null;
    $("imp-progress-wrap").classList.add("hidden");
    $("import-archive-form").reset();
    syncImportSoftwareUi();
    syncRamLabel("imp-ram", "imp-ram-label");
    $("imp-file-label").textContent = "Drag & drop a .zip, .tar.gz, .tgz, .mrpack, or .jar here — or click to browse";
    toast("Import started!");
    await refreshAll();
    openServer(createdServer.id);
  } catch (err) {
    $("imp-progress-wrap").classList.add("hidden");
    $("imp-error").textContent = err.message;
    $("imp-error").classList.remove("hidden");
  } finally {
    btn.disabled = false;
  }
});

$("import-local-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  $("impl-error")?.classList.add("hidden");
  const btn = $("impl-submit-btn");
  btn.disabled = true;
  try {
    const swChoice = $("impl-software")?.value || "palworld";
    const res = await api("/api/servers/import-local", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("impl-name").value.trim(),
        source_path: $("impl-path").value.trim(),
        software: swChoice,
        port: parseInt($("impl-port").value, 10),
        memory_mb: parseInt($("impl-ram").value, 10),
        eula_accepted: true,
      }),
    });
    $("import-local-form").reset();
    syncRamLabel("impl-ram", "impl-ram-label");
    toast("Local folder import started!");
    await refreshAll();
    openServer(res.server.id);
  } catch (err) {
    if ($("impl-error")) {
      $("impl-error").textContent = err.message;
      $("impl-error").classList.remove("hidden");
    } else toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
});

// ---- Server Control View ----
function renderServerHero(srv) {
  const perms = srv.my_permissions || {};
  const net = state.stats?.network || {};
  const lanIp = net.lan_ip || location.hostname || "127.0.0.1";
  const pubAddr = getEffectivePublicAddress(srv);

  const iconBox = $("srv-hero-icon");
  if (srv.has_icon) {
    iconBox.innerHTML = `<img src="/api/servers/${encodeURIComponent(srv.id)}/icon?t=${srv.icon_mtime || 0}" alt="" />`;
  } else {
    iconBox.textContent = srv.name.slice(0, 2).toUpperCase();
  }

  $("srv-title").textContent = srv.name;
  const badge = $("srv-status-badge");
  badge.textContent = srv.state;
  badge.className = `badge ${srv.state}`;
  $("srv-software-badge").textContent = `${srv.software} ${srv.mc_version}`;

  const isPal = srv.software === "palworld";
  const meta = gameMeta(srv);
  const caps = gameCaps(srv);
  const proto = meta?.port_protocol || (isPal || srv.software === "bedrock" ? "UDP" : "TCP");
  const isUdp = proto.includes("UDP");
  $("hytale-auth-btn")?.classList.toggle("hidden", srv.software !== "hytale");
  $("srv-public-addr").textContent = pubAddr || (isUdp ? "Use ZeroTier or playit.gg (UDP)" : "Not exposed yet");
  $("srv-public-addr").dataset.realAddr = pubAddr || "";
  $("srv-lan-addr").textContent = isUdp ? `${lanIp}:${srv.port} (${proto})` : `${lanIp}:${srv.port}`;
  $("srv-lan-addr").dataset.copyAddr = `${lanIp}:${srv.port}`;

  const qBore = $("srv-quick-bore-btn");
  const qUdp = $("srv-quick-udp-btn");
  if (qBore) {
    if (perms.is_admin && !isUdp) {
      qBore.classList.remove("hidden");
      if (srv.bore_address) {
        qBore.textContent = "Stop bore";
        qBore.className = "btn danger xs admin-only";
      } else {
        qBore.textContent = "Expose via bore";
        qBore.className = "btn primary xs admin-only";
      }
    } else {
      qBore.classList.add("hidden");
    }
  }
  if (qUdp) {
    qUdp.classList.toggle("hidden", !(perms.is_admin && isUdp));
    qUdp.textContent = pubAddr ? "Public Access" : "Setup UDP Access";
  }

  const cmdInput = $("console-cmd-input");
  if (cmdInput) {
    cmdInput.placeholder = isPal
      ? "Palworld REST command (info, players, metrics, settings, save, broadcast <msg>, help)..."
      : "Type server command (Up/Down for history, Tab to autocomplete)...";
  }

  const ramPct = Math.min(100, Math.round(((srv.ram_mb || 0) / Math.max(1, srv.memory_mb || 1)) * 100));
  $("srv-ram-stat").textContent = `${srv.ram_mb || 0} / ${srv.memory_mb} MB`;
  const rbar = $("srv-ram-bar");
  rbar.style.width = `${ramPct}%`;
  rbar.className = "progress-fill" + (ramPct > 90 ? " danger" : ramPct > 75 ? " warn" : "");
  $("srv-cpu-stat").textContent = `${srv.cpu_percent || 0}%`;
  const pingPart = srv.ping_ms != null ? ` • ${srv.ping_ms}ms` : "";
  const defaultMaxP = isPal ? 32 : 20;
  if ($("srv-players-label")) {
    $("srv-players-label").textContent = isPal ? "Players / FPS" : "Players / Ping";
  }
  const palPerfPart = isPal && srv.palworld_fps != null ? ` • ${Math.round(srv.palworld_fps)} FPS` : pingPart;
  $("srv-players-stat").textContent = `${srv.online_count || 0} / ${srv.max_players || defaultMaxP}${palPerfPart}`;
  $("srv-uptime-stat").textContent =
    isPal && srv.palworld_days != null
      ? `${formatDuration(srv.uptime_sec)} • Day ${srv.palworld_days}`
      : formatDuration(srv.uptime_sec);
  if ($("srv-disk-label")) {
    $("srv-disk-label").textContent = isPal ? "Disk & Engine" : "Disk & Runtime";
  }
  $("srv-disk-stat").textContent = `${srv.disk_mb} MB • ${srv.java_major === 0 ? (isPal ? "Palworld UE5" : "Native") : `Java ${srv.java_major}`}`;
  if ($("tab-btn-addons")) $("tab-btn-addons").textContent = isPal ? "Mods" : "Mods / Plugins";
  if ($("tab-btn-worlds")) $("tab-btn-worlds").textContent = isPal ? "Saves" : "Worlds";
  if ($("tab-btn-properties")) $("tab-btn-properties").textContent = isPal ? "PalWorldSettings" : "Properties";
  if ($("alog-subtitle")) {
    $("alog-subtitle").innerHTML = isPal
      ? "Inspect or search across <code>Pal/Saved/Logs/Pal.log</code> and rotated <code>*.log</code> archives."
      : "Inspect or search across <code>latest.log</code> and compressed <code>*.log.gz</code> archives.";
  }
  renderShortcuts(srv);

  const errBanner = $("srv-install-err-banner");
  if (srv.install_error) {
    errBanner.textContent = `Install error: ${srv.install_error}`;
    errBanner.classList.remove("hidden");
  } else {
    errBanner.classList.add("hidden");
  }

  const isRunning = srv.state === "online" || srv.state === "starting" || srv.state === "stopping";
  $("srv-start-btn").classList.toggle("hidden", !perms.can_start_stop);
  $("srv-stop-btn").classList.toggle("hidden", !perms.can_start_stop);
  $("srv-restart-btn").classList.toggle("hidden", !perms.can_start_stop);
  $("srv-kill-btn").classList.toggle("hidden", !perms.can_start_stop);
  $("srv-repair-btn").classList.toggle("hidden", !(perms.is_admin && srv.install_state === "error"));
  $("srv-delete-btn").classList.toggle("hidden", !perms.is_admin);

  $("srv-start-btn").disabled = isRunning || srv.install_state !== "ready";
  $("srv-stop-btn").disabled = !isRunning;
  $("srv-restart-btn").disabled = srv.install_state !== "ready";
  $("srv-kill-btn").disabled = !isRunning;
  $("srv-delete-btn").disabled = isRunning;

  $("console-download-btn").href = `/api/servers/${encodeURIComponent(srv.id)}/console/download`;
  $("console-clear-btn").classList.toggle("hidden", !perms.can_console);
  $("console-share-btn").classList.toggle("hidden", !perms.can_console);
  $("console-cmd-form").classList.toggle("hidden", !perms.can_console);
  $("console-shortcuts-row").classList.toggle("hidden", !perms.can_console);
  $("crash-reports-card")?.classList.toggle("hidden", !perms.can_console);
  $("alog-file-select")?.closest(".card")?.classList.toggle("hidden", !perms.can_console);
  $("backup-upload-input")?.closest("label")?.classList.toggle("hidden", !perms.is_admin);
  renderRecentCommands(srv.id, Boolean(perms.can_console));
  $("tab-btn-console").classList.toggle("hidden", !perms.can_console);
  $("tab-btn-addons").classList.toggle("hidden", !(srv.addons_supported && perms.can_mods));
  $("tab-btn-worlds").classList.toggle("hidden", !perms.can_files);
  $("tab-btn-properties").classList.toggle("hidden", !perms.can_files);
  $("tab-btn-files").classList.toggle("hidden", !perms.can_files);
  $("tab-btn-players").classList.toggle("hidden", !perms.can_console);
  $("tab-btn-backups").classList.toggle("hidden", !perms.can_backups);
  $("tab-btn-ai").classList.toggle("hidden", !perms.can_console);
  $("tab-btn-srvsettings").classList.toggle("hidden", !perms.is_admin);
  const curTabBtn = state.currentTab ? $(`tab-btn-${state.currentTab}`) : null;
  if (state.currentServerId === srv.id && curTabBtn && curTabBtn.classList.contains("hidden")) {
    selectTab(firstVisibleServerTab());
  }
}

$("copy-public-btn").addEventListener("click", () => {
  const real = $("srv-public-addr").dataset.realAddr;
  if (!real) return toast("Start a bore.pub or playit.gg tunnel first", "err");
  copyToClipboard(real, "Copied public address");
});
$("copy-lan-btn").addEventListener("click", () =>
  copyToClipboard($("srv-lan-addr").dataset.copyAddr || $("srv-lan-addr").textContent, "Copied LAN address")
);

$("srv-quick-bore-btn").addEventListener("click", async () => {
  const srv = state.servers.find((s) => s.id === state.currentServerId);
  if (!srv) return;
  const btn = $("srv-quick-bore-btn");
  btn.disabled = true;
  try {
    if (srv.bore_address) {
      await api("/api/tunnel/bore/stop", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ port: srv.port }),
      });
      toast(`Stopped bore.pub on port ${srv.port}`);
    } else {
      await api("/api/tunnel/bore/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ port: srv.port }),
      });
      toast(`Exposed port ${srv.port} on bore.pub!`);
    }
    await refreshAll();
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
});

$("srv-quick-udp-btn")?.addEventListener("click", () => {
  switchView("tunnel");
  toast("Configure ZeroTier or playit.gg below for UDP public access");
});

$("srv-start-btn").addEventListener("click", () => quickAction(state.currentServerId, "start"));
$("srv-stop-btn").addEventListener("click", () => quickAction(state.currentServerId, "stop"));
$("srv-restart-btn").addEventListener("click", () => quickAction(state.currentServerId, "restart"));
$("srv-kill-btn").addEventListener("click", () => quickAction(state.currentServerId, "kill"));
$("srv-repair-btn").addEventListener("click", () => repairServer(state.currentServerId));
$("srv-delete-btn").addEventListener("click", async () => {
  if (!confirm("Permanently delete this server, its worlds, and backups?")) return;
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}`, { method: "DELETE" });
    toast("Server deleted");
    switchView("servers");
    await refreshAll();
  } catch (err) { toast(err.message, "err"); }
});

function selectTab(tab) {
  state.currentTab = tab;
  document.querySelectorAll("#view-server-detail .tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll("#view-server-detail .tab-panel").forEach((p) => p.classList.add("hidden"));
  $(`tab-${tab}`).classList.remove("hidden");
  if (tab === "console") { loadCrashReports(); loadArchivedLogsList(); }
  if (tab === "addons") initServerAddonsTab();
  if (tab === "worlds") loadWorldsTab();
  if (tab === "properties") { loadProperties(); loadQuickConfigs(); }
  if (tab === "players") loadPlayers();
  if (tab === "schedules") loadSchedulesTab();
  if (tab === "backups") loadBackups();
  if (tab === "files") loadFiles("");
  if (tab === "metrics") loadServerMetrics();
  if (tab === "ai") initAiTab();
  if (tab === "srvsettings") loadServerSettingsTab();
}
document.querySelectorAll("#view-server-detail .tab-btn").forEach((b) => b.addEventListener("click", () => selectTab(b.dataset.tab)));

// ---- Console + ANSI Rendering + Deduplicated SSE + Tab Autocomplete ----
async function loadShortcuts() {
  try {
    const [mcRes, palRes] = await Promise.all([
      api("/api/shortcuts"),
      api("/api/shortcuts?game=palworld").catch(() => ({ shortcuts: [] })),
    ]);
    state.shortcuts = mcRes.shortcuts || [];
    state.palShortcuts = palRes.shortcuts || [];
    renderShortcuts();
  } catch {}
}

function renderShortcuts(srv = null) {
  const row = $("console-shortcuts-row");
  if (!row) return;
  const curSrv = srv || state.servers.find((s) => s.id === state.currentServerId);
  const isPal = curSrv?.software === "palworld";
  const activeList = isPal ? state.palShortcuts : state.shortcuts;
  if (!activeList?.length) {
    row.innerHTML = "";
    return;
  }
  row.innerHTML = `<span class="chip-row-label">${isPal ? "Palworld REST:" : "Saved:"}</span>` + activeList.map((sc) => {
    const hint = String(sc.cmd || "").endsWith(" ") ? ' title="Click to prefill in console input"' : "";
    return `<button type="button" class="chip" data-action="run-shortcut" data-cmd="${esc(sc.cmd)}"${hint}>${esc(sc.label)}</button>`;
  }).join("");
}

function getRecentCommands(sid) {
  if (!sid) return [];
  try {
    const raw = JSON.parse(localStorage.getItem(`sanourah_recent_cmds:${sid}`) || "[]");
    return Array.isArray(raw) ? raw.filter((x) => typeof x === "string" && x.trim()) : [];
  } catch {
    return [];
  }
}

function recordRecentCommand(sid, cmd) {
  const clean = String(cmd || "").trim();
  if (!sid || !clean) return;
  const list = getRecentCommands(sid).filter((x) => x !== clean);
  list.unshift(clean);
  if (list.length > 12) list.length = 12;
  try { localStorage.setItem(`sanourah_recent_cmds:${sid}`, JSON.stringify(list)); } catch {}
  if (state.currentServerId === sid) renderRecentCommands(sid);
}

function clearRecentCommands(sid) {
  if (!sid) return;
  try { localStorage.removeItem(`sanourah_recent_cmds:${sid}`); } catch {}
  if (state.currentServerId === sid) renderRecentCommands(sid);
}

function renderRecentCommands(sid = state.currentServerId, canConsole = null) {
  const row = $("console-recent-row");
  if (!row) return;
  const allowed = canConsole !== null
    ? Boolean(canConsole)
    : Boolean(state.servers.find((s) => s.id === sid)?.my_permissions?.can_console);
  const list = allowed && sid ? getRecentCommands(sid) : [];
  if (!allowed || !list.length) {
    row.classList.add("hidden");
    row.innerHTML = "";
    return;
  }
  row.classList.remove("hidden");
  row.innerHTML =
    `<span class="chip-row-label">Recent:</span>` +
    list.map((cmd) => `<button type="button" class="chip" data-action="run-shortcut" data-cmd="${esc(cmd)}">${esc(cmd)}</button>`).join("") +
    `<button type="button" class="chip chip-clear" data-action="clear-recent" title="Clear recent commands">Clear</button>`;
}

function openShortcutsModal() {
  const box = $("sc-rows");
  const curSrv = state.servers.find((s) => s.id === state.currentServerId);
  const isPal = curSrv?.software === "palworld";
  if ($("sc-modal-title")) {
    $("sc-modal-title").textContent = isPal ? "Edit Palworld Console Shortcuts" : "Edit Console Shortcuts";
  }
  if ($("sc-modal-desc")) {
    $("sc-modal-desc").textContent = isPal
      ? "Customize quick Palworld REST buttons shown below the console (commands ending with a space prefill the input bar)."
      : "Customize the quick-action command buttons shown below the console.";
  }
  const drawRow = (lbl = "", cmd = "") => {
    const div = document.createElement("div");
    div.className = "search-row";
    div.innerHTML = `<input class="sc-lbl" type="text" placeholder="Label" value="${esc(lbl)}" />
      <input class="sc-cmd" type="text" placeholder="Command" value="${esc(cmd)}" />
      <button type="button" class="btn ghost xs danger-text">Remove</button>`;
    div.querySelector("button").onclick = () => div.remove();
    box.appendChild(div);
  };
  box.innerHTML = "";
  const activeList = isPal ? state.palShortcuts : state.shortcuts;
  (activeList || []).forEach((s) => drawRow(s.label, s.cmd));
  $("sc-add-row-btn").onclick = () => drawRow("", "");
  $("shortcuts-modal").classList.remove("hidden");
}
$("edit-shortcuts-btn").addEventListener("click", openShortcutsModal);
["close-sc-modal-btn", "cancel-sc-modal-btn"].forEach((id) => $(id).addEventListener("click", () => $("shortcuts-modal").classList.add("hidden")));
$("save-sc-modal-btn").addEventListener("click", async () => {
  const curSrv = state.servers.find((s) => s.id === state.currentServerId);
  const isPal = curSrv?.software === "palworld";
  const items = [];
  $("sc-rows").querySelectorAll(".search-row").forEach((row) => {
    const rawCmd = row.querySelector(".sc-cmd").value.replace(/^\s+/, "").replace(/[\r\n]+/g, "");
    const cmd = rawCmd.endsWith(" ") ? rawCmd.trimEnd() + " " : rawCmd.trim();
    const label = row.querySelector(".sc-lbl").value.trim() || cmd.trim();
    if (cmd.trim()) items.push({ label, cmd });
  });
  try {
    const res = await api("/api/shortcuts", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ game: isPal ? "palworld" : "minecraft", shortcuts: items }),
    });
    if (isPal) state.palShortcuts = res.shortcuts || [];
    else state.shortcuts = res.shortcuts || [];
    renderShortcuts(curSrv);
    $("shortcuts-modal").classList.add("hidden");
    toast(isPal ? "Saved Palworld console shortcuts" : "Saved console shortcuts");
  } catch (err) { toast(err.message, "err"); }
});

function lineMatchesConsoleLevel(plainLine, lvl) {
  if (lvl === "all") return true;
  if (lvl === "err") return /ERROR|FATAL|Exception|Caused by:/i.test(plainLine);
  if (lvl === "warn") return /WARN|Can't keep up!/i.test(plainLine);
  if (lvl === "chat") return /joined the game|left the game|<[^>]+>|\[Palworld Broadcast\]|\[Palworld\] Online/i.test(plainLine);
  return true;
}

function makeConsoleDiv(line) {
  const div = document.createElement("div");
  div.className = "console-line";
  const plain = stripAnsi(line);
  if (plain.startsWith("[bore.pub")) div.classList.add("src-bore");
  else if (plain.startsWith("[ZeroTier]")) div.classList.add("src-zt");
  else if (plain.startsWith("[playit.gg]")) div.classList.add("src-playit");
  else if (plain.startsWith("> ")) div.classList.add("cmd");
  else if (plain.includes("[Sanourah]") || plain.includes("[Crafty Neko]")) div.classList.add("cp");
  if (plain.includes("ERROR") || plain.includes("FATAL") || plain.includes("Exception")) div.classList.add("err");
  else if (plain.includes("WARN")) div.classList.add("warn");
  div.innerHTML = ansiToSafeHtml(line);
  return div;
}

function renderConsoleLines() {
  const box = $("srv-console-output");
  const filter = $("console-filter-input").value.trim().toLowerCase();
  const frag = document.createDocumentFragment();
  for (const line of state.consoleLines) {
    const plain = stripAnsi(line);
    if (!lineMatchesConsoleLevel(plain, state.consoleLevel)) continue;
    if (filter && !plain.toLowerCase().includes(filter)) continue;
    frag.appendChild(makeConsoleDiv(line));
  }
  box.innerHTML = "";
  box.appendChild(frag);
  if ($("console-autoscroll").checked) box.scrollTop = box.scrollHeight;
}

function appendConsoleLine(container, line, isServerConsole = false) {
  if (isServerConsole) {
    state.consoleLines.push(line);
    if (state.consoleLines.length > 800) state.consoleLines.shift();
    const plain = stripAnsi(line);
    if (!lineMatchesConsoleLevel(plain, state.consoleLevel)) return;
    const filter = $("console-filter-input").value.trim().toLowerCase();
    if (filter && !plain.toLowerCase().includes(filter)) return;
  }
  container.appendChild(makeConsoleDiv(line));
  while (container.childElementCount > 800) container.firstChild.remove();
  if (!isServerConsole || $("console-autoscroll").checked) container.scrollTop = container.scrollHeight;
}

["all", "err", "warn", "chat"].forEach((lvl) => {
  $(`console-lvl-${lvl}`).addEventListener("click", () => {
    state.consoleLevel = lvl;
    ["all", "err", "warn", "chat"].forEach((k) => $(`console-lvl-${k}`).classList.toggle("active", k === lvl));
    renderConsoleLines();
  });
});

$("console-filter-input").addEventListener("input", renderConsoleLines);
$("console-clear-btn").addEventListener("click", async () => {
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/console/clear`, { method: "POST" });
    state.consoleLines = [];
    $("srv-console-output").innerHTML = "";
    toast("Console cleared");
  } catch (err) { toast(err.message, "err"); }
});

async function shareLogToMclogs(crashReportName = "") {
  const sid = state.currentServerId;
  if (!sid) return;
  try {
    toast("Uploading to mclo.gs (IPs auto-redacted)...");
    const res = await api(`/api/servers/${encodeURIComponent(sid)}/logs/share`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ crash_report: crashReportName }),
    });
    if (res.url) {
      copyToClipboard(res.url, `Uploaded! Copied link: ${res.url}`);
      appendConsoleLine($("srv-console-output"), `[${state.panelName || "Sanourah"}] Shared log on mclo.gs: ${res.url}`, true);
    }
  } catch (err) { toast(err.message, "err"); }
}
$("console-share-btn").addEventListener("click", () => shareLogToMclogs(""));

async function loadCrashReports() {
  const sid = state.currentServerId;
  if (!sid) return;
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/crash-reports`);
    if (state.currentServerId !== sid) return;
    const reports = data.reports || [];
    $("crash-reports-count").textContent = String(reports.length);
    const srv = state.servers.find((s) => s.id === sid);
    const canViewFile = Boolean(srv?.my_permissions?.can_files);
    const list = $("crash-reports-list");
    if (!reports.length) {
      const crashDir = srv?.software === "palworld" ? "Pal/Saved/Crashes/" : "crash-reports/";
      list.innerHTML = `<span class="muted sm-text">No crash reports recorded in <code>${crashDir}</code>.</span>`;
      return;
    }
    list.innerHTML = reports.map((r) => `
      <div class="list-item">
        <div style="min-width:0">
          <div class="addon-title" style="word-break:break-all">${esc(r.name)}</div>
          <div class="muted sm-text">${formatBytes(r.size)} &bull; ${new Date(r.mtime * 1000).toLocaleString()}</div>
        </div>
        <div class="row-gap">
          ${canViewFile ? `<button type="button" class="btn ghost xs" data-action="open-file" data-path="${esc(r.path)}">View</button>` : ""}
          <button type="button" class="btn primary xs" data-action="diagnose-crash" data-name="${esc(r.name)}">AI Diagnose</button>
          <button type="button" class="btn ghost xs" data-action="share-crash" data-name="${esc(r.name)}">mclo.gs</button>
        </div>
      </div>`).join("");
  } catch {}
}
$("refresh-crashes-btn").addEventListener("click", loadCrashReports);

async function loadArchivedLogsList() {
  const sid = state.currentServerId;
  const sel = $("alog-file-select");
  const viewer = $("alog-viewer");
  const resBox = $("alog-search-results");
  if (!sid || !sel || !viewer) return;
  resBox.classList.add("hidden");
  resBox.innerHTML = "";
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/archived-logs`);
    if (state.currentServerId !== sid) return;
    const files = data.files || [];
    if (!files.length) {
      sel.innerHTML = `<option value="">No log files yet</option>`;
      $("alog-download-btn").href = "#";
      viewer.innerHTML = `<div class="muted sm-text">No logs generated yet.</div>`;
      return;
    }
    sel.innerHTML = files.map((f) => `<option value="${esc(f.filename)}">${esc(f.filename)} (${f.size_kb} KB)</option>`).join("");
    await loadArchivedLogFile(files[0].filename, $("alog-search-input").value.trim(), $("alog-level-select").value);
  } catch (err) {
    viewer.innerHTML = `<div class="muted sm-text">${esc(err.message)}</div>`;
  }
}

async function loadArchivedLogFile(filename, query = "", level = "") {
  const sid = state.currentServerId;
  const viewer = $("alog-viewer");
  if (!sid || !filename || !viewer) return;
  $("alog-download-btn").href = `/api/servers/${encodeURIComponent(sid)}/archived-logs/download?file=${encodeURIComponent(filename)}`;
  viewer.innerHTML = `<div class="muted sm-text">Loading ${esc(filename)}...</div>`;
  try {
    const qs = new URLSearchParams({ file: filename, q: query || "", level: level || "", limit: "500", tail: "true" });
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/archived-logs/view?${qs}`);
    if (state.currentServerId !== sid) return;
    viewer.innerHTML = "";
    const lines = data.lines || [];
    if (!lines.length) {
      viewer.innerHTML = `<div class="muted sm-text">No matching lines in ${esc(filename)} (total lines: ${data.total_lines || 0}).</div>`;
      return;
    }
    const frag = document.createDocumentFragment();
    for (const l of lines) frag.appendChild(makeConsoleDiv(`[${l.line_no}] ${l.text}`));
    viewer.appendChild(frag);
    viewer.scrollTop = viewer.scrollHeight;
  } catch (err) {
    viewer.innerHTML = `<div class="muted sm-text">${esc(err.message)}</div>`;
  }
}

$("alog-file-select").addEventListener("change", () => {
  const fn = $("alog-file-select").value;
  if (fn) loadArchivedLogFile(fn, $("alog-search-input").value.trim(), $("alog-level-select").value);
});
$("alog-refresh-btn").addEventListener("click", () => {
  const fn = $("alog-file-select").value;
  if (fn) loadArchivedLogFile(fn, $("alog-search-input").value.trim(), $("alog-level-select").value);
  else loadArchivedLogsList();
});
$("alog-search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const sid = state.currentServerId;
  const q = $("alog-search-input").value.trim();
  const level = $("alog-level-select").value;
  const box = $("alog-search-results");
  const btn = $("alog-search-btn");
  if (!sid) return;
  btn.disabled = true;
  btn.textContent = "Searching...";
  try {
    const qs = new URLSearchParams({ q, level, limit: "200" });
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/archived-logs/search?${qs}`);
    const matches = data.matches || [];
    const hdr = `<div class="muted sm-text">Searched ${data.searched_files} log file(s) &bull; ${matches.length} match(es)${data.truncated ? " (truncated at limit)" : ""}.</div>`;
    if (!matches.length) {
      box.innerHTML = hdr + `<div class="muted sm-text">No matches found.</div>`;
    } else {
      box.innerHTML = hdr + matches.map((m) => `
        <div class="list-item alog-match" data-action="open-alog" data-file="${esc(m.filename)}" style="cursor:pointer">
          <div style="min-width:0">
            <div><strong>${esc(m.filename)}</strong><span class="muted sm-text">:${m.line_no}</span></div>
            <div class="mono sm-text" style="word-break:break-all">${esc(m.text)}</div>
          </div>
        </div>`).join("");
    }
    box.classList.remove("hidden");
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Search All Logs";
  }
});

function setConsoleConnState(ok, label) {
  const dot = $("console-conn-dot");
  const txt = $("console-conn-label");
  if (!dot || !txt) return;
  dot.className = `conn-dot ${ok ? "live" : "warn"}`;
  txt.textContent = label;
}

function closeConsoleStream() {
  if (state.consoleES) { state.consoleES.close(); state.consoleES = null; }
}

function openConsoleStream(serverId) {
  closeConsoleStream();
  state.consoleLines = [];
  state.consoleLastSeq = 0;
  const box = $("srv-console-output");
  box.innerHTML = "";
  setConsoleConnState(false, "Connecting...");
  const es = new EventSource(`/api/servers/${encodeURIComponent(serverId)}/console/stream`);
  es.onopen = () => setConsoleConnState(true, "Live");
  es.onerror = () => setConsoleConnState(false, "Reconnecting...");
  es.onmessage = (e) => {
    try {
      const d = JSON.parse(e.data);
      if (d.seq !== undefined && d.seq <= state.consoleLastSeq) return;
      if (d.seq !== undefined) state.consoleLastSeq = d.seq;
      if (d.line !== undefined) appendConsoleLine(box, d.line, true);
    } catch {}
  };
  state.consoleES = es;
}

$("console-cmd-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("console-cmd-input");
  const cmd = input.value.trim();
  if (!cmd) return;
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/command`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ command: cmd }),
    });
    state.cmdHistory.unshift(cmd);
    if (state.cmdHistory.length > 40) state.cmdHistory.pop();
    state.cmdHistoryIdx = -1;
    recordRecentCommand(state.currentServerId, cmd);
    input.value = "";
  } catch (err) { toast(err.message, "err"); }
});

$("console-cmd-input").addEventListener("keydown", (e) => {
  if (e.key === "ArrowUp" && state.cmdHistoryIdx + 1 < state.cmdHistory.length) {
    e.preventDefault();
    e.target.value = state.cmdHistory[++state.cmdHistoryIdx];
  } else if (e.key === "ArrowDown") {
    e.preventDefault();
    e.target.value = state.cmdHistoryIdx > 0 ? state.cmdHistory[--state.cmdHistoryIdx] : ((state.cmdHistoryIdx = -1), "");
  } else if (e.key === "Tab") {
    e.preventDefault();
    const val = e.target.value;
    const low = val.toLowerCase();
    const curSrv = state.servers.find((s) => s.id === state.currentServerId);
    const players = curSrv?.online_players || [];
    if (val.includes(" ")) {
      // Autocomplete player name for last token
      const parts = val.split(" ");
      const tail = parts[parts.length - 1].toLowerCase();
      const matchPlayer = players.find((p) => p.toLowerCase().startsWith(tail));
      if (matchPlayer) {
        parts[parts.length - 1] = matchPlayer;
        e.target.value = parts.join(" ");
      }
    } else {
      const cmdList = curSrv?.software === "palworld" ? COMMON_PALWORLD_COMMANDS : COMMON_MC_COMMANDS;
      const matchCmd = cmdList.find((c) => c.startsWith(low));
      if (matchCmd) e.target.value = matchCmd;
    }
  }
});

// ---- Server Addons Tab ----
async function initServerAddonsTab() {
  const updBanner = $("addon-updates-banner");
  if (updBanner) {
    updBanner.classList.add("hidden");
    updBanner.innerHTML = "";
  }
  const srv = state.servers.find((s) => s.id === state.currentServerId);
  const isPal = srv?.software === "palworld";
  $("mc-addons-browser-card")?.classList.toggle("hidden", isPal);
  $("palworld-mods-card")?.classList.toggle("hidden", !isPal);
  $("check-addon-updates-btn")?.classList.toggle("hidden", isPal);
  if (isPal) {
    await loadInstalledAddons();
    return;
  }
  await Promise.all([ensureModrinthTags(), ensureCurseforgeTags()]);
  const isPluginSrv = srv?.software === "paper" || srv?.software === "purpur" || srv?.software === "velocity";
  const ptype = $("addon-ptype").value || (isPluginSrv ? "plugin" : "mod");
  populateModrinthFiltersForType(ptype, null, "addon-category");
  $("addon-cf-class").value = isPluginSrv ? "5" : "6";
  populateCurseforgeCategories(parseInt($("addon-cf-class").value, 10), $("addon-cf-category"));
  syncBrowseViewButtons();
  await loadInstalledAddons();
  searchServerAddons(0);
}

function setAddonSource(src) {
  state.addonSource = src;
  $("src-modrinth-btn").classList.toggle("active-source", src === "modrinth");
  $("src-curseforge-btn").classList.toggle("active-source", src === "curseforge");
  $("addon-modrinth-filters").classList.toggle("hidden", src !== "modrinth");
  $("addon-auto-deps-wrap").classList.toggle("hidden", src !== "modrinth");
  $("addon-curseforge-filters").classList.toggle("hidden", src !== "curseforge");
  searchServerAddons(0);
}
$("src-modrinth-btn").addEventListener("click", () => setAddonSource("modrinth"));
$("src-curseforge-btn").addEventListener("click", () => setAddonSource("curseforge"));
$("addon-ptype").addEventListener("change", () => {
  const srv = state.servers.find((s) => s.id === state.currentServerId);
  const isPluginSrv = srv?.software === "paper" || srv?.software === "purpur" || srv?.software === "velocity";
  const ptype = $("addon-ptype").value || (isPluginSrv ? "plugin" : "mod");
  populateModrinthFiltersForType(ptype, null, "addon-category");
  searchServerAddons(0);
});
$("addon-cf-class").addEventListener("change", () => {
  populateCurseforgeCategories(parseInt($("addon-cf-class").value, 10), $("addon-cf-category"));
  searchServerAddons(0);
});
["addon-sort", "addon-category", "addon-env", "addon-cf-sort", "addon-cf-category"].forEach((id) =>
  $(id).addEventListener("change", () => searchServerAddons(0))
);
$("addon-query").addEventListener("input", debounce(() => searchServerAddons(0), 300));
$("addon-search-form").addEventListener("submit", (e) => { e.preventDefault(); searchServerAddons(0); });
$("addon-load-more-btn").addEventListener("click", () => searchServerAddons(state.addonOffset + 20));

function renderServerAddonItems(items, replaceAll) {
  const box = $("addon-search-results");
  if (replaceAll) {
    renderCatalogCards(box, items, state.browseView, { emptyText: "No matching results found." });
    return;
  }
  if (!items.length) return;
  const tmp = document.createElement("div");
  renderCatalogCards(tmp, items, state.browseView);
  box.insertAdjacentHTML("beforeend", tmp.innerHTML);
}

async function searchServerAddons(offset) {
  state.addonOffset = offset;
  const reqId = ++state._addonReqSeq;
  const sid = state.currentServerId;
  const srv = state.servers.find((s) => s.id === sid);
  const q = $("addon-query").value.trim();
  const box = $("addon-search-results");
  const loadMoreBtn = $("addon-load-more-btn");
  if (loadMoreBtn) loadMoreBtn.disabled = true;
  if (offset === 0 && !box.children.length) {
    box.innerHTML = `<p class="muted sm-text" style="grid-column:1/-1">Loading ${esc(state.addonSource)}...</p>`;
  } else if (offset === 0) {
    box.classList.add("is-loading");
  }
  try {
    let items = [];
    const isPluginSrv = srv?.software === "paper" || srv?.software === "purpur" || srv?.software === "velocity";
    if (state.addonSource === "modrinth") {
      const overrideType = $("addon-ptype").value;
      const ptype = overrideType || (isPluginSrv ? "plugin" : "mod");
      const loaders = overrideType === "datapack"
        ? "datapack"
        : overrideType === "resourcepack" || overrideType === "shader"
        ? ""
        : srv?.software === "velocity"
        ? "velocity"
        : srv?.software === "purpur"
        ? "purpur,paper,spigot,bukkit"
        : srv?.software === "paper"
        ? "paper,spigot,bukkit"
        : srv?.software in { fabric: 1, neoforge: 1, forge: 1 }
        ? srv.software
        : "neoforge,fabric,forge";
      const qs = new URLSearchParams({
        q,
        project_type: ptype,
        sort: $("addon-sort").value,
        categories: $("addon-category").value,
        environment: $("addon-env").value,
        loaders,
        mc_version: overrideType || srv?.software === "velocity" ? "" : (srv?.mc_version === "custom" ? "" : srv?.mc_version || ""),
        limit: "20",
        offset: String(offset),
      });
      const data = await api(`/api/modrinth/search?${qs.toString()}`);
      if (reqId !== state._addonReqSeq) return;
      items = (data.hits || []).map((r) => {
        const key = `mr:${r.project_id}`;
        state._catalogCache[key] = r;
        const cover = r.featured_gallery || (r.gallery && r.gallery[0]) || "";
        return {
          key,
          title: r.title, author: r.author, desc: r.description, icon: r.icon_url,
          cover, url: r.url, downloads: r.downloads, badge: r.project_type,
          subMeta: `${r.server_side || "?"}`,
          cardAction: "open-mr-ver",
          actionHtml: `<button class="btn primary xs" data-action="install-mr" data-pid="${esc(r.project_id)}" data-ptype="${esc(r.project_type)}">Install</button>`,
        };
      });
    } else {
      const clsId = parseInt($("addon-cf-class").value || "6", 10);
      const cfQs = new URLSearchParams({
        q,
        class_id: String(clsId),
        sort: $("addon-cf-sort").value || "2",
        category_id: $("addon-cf-category").value || "0",
        offset: String(offset),
      });
      const data = await api(`/api/servers/${encodeURIComponent(sid)}/addons/curseforge/search?${cfQs.toString()}`);
      if (reqId !== state._addonReqSeq) return;
      items = (data.results || []).map((r) => {
        const key = `cf:${r.id}`;
        const shots = normalizeScreenshots(r.screenshots);
        const enriched = { ...r, screenshots: shots, url: r.url || r.website_url || "", class_id: clsId };
        state._catalogCache[key] = enriched;
        const cover = r.banner_url || shots[0] || "";
        return {
          key,
          title: r.name, author: r.author, desc: r.summary, icon: r.icon_url,
          cover, url: enriched.url, downloads: r.downloads, badge: "CurseForge",
          subMeta: (r.categories || []).slice(0, 2).join(", "),
          cardAction: "open-cf-ver",
          actionHtml: `<button class="btn primary xs" data-action="install-cf" data-mid="${Number(r.id)}" data-clsid="${clsId}">Install</button>`,
        };
      });
    }

    if (offset === 0) state._lastAddonItems = items;
    else state._lastAddonItems = state._lastAddonItems.concat(items);

    renderServerAddonItems(offset === 0 ? state._lastAddonItems : items, offset === 0);
    $("addon-load-more-btn").classList.toggle("hidden", items.length < 20);
  } catch (err) {
    if (reqId !== state._addonReqSeq) return;
    if (offset > 0) {
      toast(err.message, "err");
      state.addonOffset = Math.max(0, offset - 20);
    } else {
      box.innerHTML = `<div class="alert error" style="grid-column:1/-1">${esc(err.message)}</div>`;
      if (loadMoreBtn) loadMoreBtn.classList.add("hidden");
    }
  } finally {
    if (reqId === state._addonReqSeq) {
      box.classList.remove("is-loading");
      if (loadMoreBtn) loadMoreBtn.disabled = false;
    }
  }
}

async function loadInstalledAddons() {
  const sid = state.currentServerId;
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/addons`);
    state.installedAddons = data.items || [];
    const hTitle = data.kind === "palworld_mods"
      ? "Installed Palworld Mods"
      : data.kind === "mods"
      ? "Installed Mods"
      : "Installed Plugins";
    $("installed-addons-heading").textContent = `${hTitle} (${state.installedAddons.length})`;
    const hasEnabled = state.installedAddons.some((i) => i.enabled);
    const dlAll = $("download-all-addons-btn");
    dlAll.href = `/api/servers/${encodeURIComponent(sid)}/addons/download-all`;
    dlAll.classList.toggle("hidden", !hasEnabled);
    renderInstalledAddons();
  } catch (err) { toast(err.message, "err"); }
}

function renderInstalledAddons() {
  const sid = state.currentServerId;
  const filter = $("installed-addons-filter").value.trim().toLowerCase();
  const list = $("installed-addons-list");
  const items = state.installedAddons.filter((i) => !filter || i.filename.toLowerCase().includes(filter));
  if (!items.length) {
    list.innerHTML = `<p class="muted sm-text">${state.installedAddons.length ? "No matches." : "Nothing installed yet."}</p>`;
    return;
  }
  list.innerHTML = items.map((item) => `
    <div class="list-item">
      <div style="min-width:0">
        <div class="addon-title" style="word-break:break-all">${esc(item.filename)}</div>
        <div class="muted sm-text">${item.size_kb} KB &bull; <span class="${item.enabled ? "" : "muted"}">${item.enabled ? "Enabled" : "Disabled"}</span></div>
      </div>
      <div class="row-gap">
        <a class="btn ghost xs" href="/api/servers/${encodeURIComponent(sid)}/addons/download?filename=${encodeURIComponent(item.filename)}">DL</a>
        <button class="btn ghost xs" data-action="toggle-addon" data-fn="${esc(item.filename)}">${item.enabled ? "Disable" : "Enable"}</button>
        <button class="btn ghost xs danger-text" data-action="delete-addon" data-fn="${esc(item.filename)}">Delete</button>
      </div>
    </div>`).join("");
}

$("installed-addons-filter").addEventListener("input", renderInstalledAddons);
$("refresh-addons-btn").addEventListener("click", () => {
  $("addon-updates-banner").classList.add("hidden");
  loadInstalledAddons();
});
$("check-addon-updates-btn").addEventListener("click", async () => {
  const btn = $("check-addon-updates-btn");
  const banner = $("addon-updates-banner");
  btn.disabled = true;
  btn.textContent = "Checking...";
  try {
    const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/addons/check-updates`, {
      method: "POST",
    });
    const ups = res.updates || [];
    if (!ups.length) {
      banner.classList.add("hidden");
      toast(`Checked ${res.checked || 0} Modrinth file(s) — everything is up to date!`);
    } else {
      banner.innerHTML =
        `<strong>${ups.length} update(s) available on Modrinth:</strong>` +
        ups.map((u) => `
          <div class="addon-update-row">
            <span class="sm-text"><code>${esc(u.old_filename)}</code> &rarr; <strong>${esc(u.new_version)}</strong> (${u.size_kb} KB)</span>
            <button type="button" class="btn primary xs" data-action="apply-addon-update" data-old="${esc(u.old_filename)}" data-pid="${esc(u.project_id)}" data-vid="${esc(u.version_id)}">Update</button>
          </div>`).join("");
      banner.classList.remove("hidden");
    }
  } catch (err) { toast(err.message, "err"); }
  finally {
    btn.disabled = false;
    btn.textContent = "Check Updates";
  }
});

// ---- Worlds Manager Tab (Apex Hosting & Aternos Style) ----
async function loadWorldsTab() {
  const sid = state.currentServerId;
  if (!sid) return;
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/worlds`);
    const cur = state.servers.find((s) => s.id === sid);
    const isPal = cur?.software === "palworld" || data.software === "palworld";
    if ($("worlds-card-title")) $("worlds-card-title").textContent = isPal ? "Palworld World Saves" : "World Manager & Dimensions";
    if ($("worlds-reset-label")) $("worlds-reset-label").textContent = isPal ? "Reset Save (stop server first):" : "Selective Reset (stop server first):";
    document.querySelectorAll(".mc-dim-btn").forEach((b) => b.classList.toggle("hidden", isPal));
    if ($("worlds-reset-all-btn")) $("worlds-reset-all-btn").textContent = isPal ? "Reset World Save" : "Reset All Dimensions";
    if ($("world-upload-title")) $("world-upload-title").textContent = isPal ? "Upload Palworld Save (.zip)" : "Upload Custom World (.zip)";
    if ($("world-upload-desc")) {
      $("world-upload-desc").innerHTML = isPal
        ? "Upload a zipped Palworld save containing <code>Level.sav</code> and <code>Players/</code>. Stop the server before uploading."
        : "Upload a zipped singleplayer save or downloaded Minecraft world (auto-detects nested <code>level.dat</code> folders). Stop the server before uploading.";
    }
    if ($("world-upload-name-label")) $("world-upload-name-label").textContent = isPal ? "Save Slot Name" : "World Folder Name";
    if ($("world-upload-name")) $("world-upload-name").placeholder = isPal ? "my_palworld_save" : "my_survival_world";
    if ($("world-upload-active-label")) {
      $("world-upload-active-label").innerHTML = isPal
        ? "Activate in <code>Pal/Saved/SaveGames/0</code>"
        : "Set as active world (<code>level-name</code>)";
    }
    if ($("world-upload-btn")) $("world-upload-btn").textContent = isPal ? "Upload & Extract Save" : "Upload & Extract World";

    $("worlds-active-name").textContent = data.active_world || "world";
    $("worlds-seed-label").textContent = data.seed ? `• Seed: ${data.seed}` : "";
    const worlds = data.worlds || [];
    const list = $("worlds-list");
    if (!worlds.length) {
      list.innerHTML = isPal
        ? `<p class="muted sm-text">No Palworld save found yet in <code>Pal/Saved/SaveGames/0</code>. Start the server once or upload a zipped save below.</p>`
        : `<p class="muted sm-text">No world folders generated yet. Start the server once or upload a zipped world below.</p>`;
      return;
    }
    const isAdmin = state.role === "admin";
    const fileMarker = isPal ? "Level.sav" : "level.dat";
    list.innerHTML = worlds.map((w) => `
      <div class="list-item">
        <div>
          <div class="addon-title">
            ${esc(w.name)}
            ${w.active ? `<span class="badge online">Active</span>` : ""}
            <span class="badge neutral">${esc(w.dimension)}</span>
          </div>
          <div class="muted sm-text">
            ${w.size_mb} MB
            ${w.has_level_dat ? ` &bull; ${fileMarker}` : ""}
            ${w.has_dim_nether ? " &bull; Nether" : ""}
            ${w.has_dim_end ? " &bull; End" : ""}
          </div>
        </div>
        <div class="row-gap">
          ${isAdmin && !w.active && w.dimension !== "nether" && w.dimension !== "end"
            ? `<button type="button" class="btn primary xs" data-action="switch-world" data-name="${esc(w.name)}">Set Active</button>`
            : ""}
          <a class="btn ghost xs" href="/api/servers/${encodeURIComponent(sid)}/worlds/download?name=${encodeURIComponent(w.name)}">Download .zip</a>
        </div>
      </div>`).join("");
  } catch (err) { toast(err.message, "err"); }
}
$("refresh-worlds-btn").addEventListener("click", loadWorldsTab);

const wDz = $("world-dropzone");
wDz.addEventListener("click", () => $("world-upload-input").click());
wDz.addEventListener("dragover", (e) => { e.preventDefault(); wDz.classList.add("dragover"); });
wDz.addEventListener("dragleave", () => wDz.classList.remove("dragover"));
wDz.addEventListener("drop", (e) => {
  e.preventDefault();
  wDz.classList.remove("dragover");
  if (e.dataTransfer.files?.length) setPendingWorldFile(e.dataTransfer.files[0]);
});
$("world-upload-input").addEventListener("change", (e) => {
  if (e.target.files?.length) setPendingWorldFile(e.target.files[0]);
});
function setPendingWorldFile(file) {
  state.pendingWorldFile = file;
  $("world-file-label").textContent = `Selected: ${file.name} (${formatBytes(file.size)})`;
  if (!$("world-upload-name").value.trim()) {
    $("world-upload-name").value = file.name.replace(/\.zip$/i, "").replace(/[^a-zA-Z0-9_-]+/g, "_").slice(0, 40);
  }
}

$("world-upload-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const file = state.pendingWorldFile;
  if (!file) return toast("Select a world .zip archive first", "err");
  const wname = $("world-upload-name").value.trim();
  const makeActive = $("world-upload-active").checked;
  const btn = $("world-upload-btn");
  btn.disabled = true;
  $("world-upload-progress-wrap").classList.remove("hidden");
  try {
    const qs = new URLSearchParams({ name: wname, active: String(makeActive) });
    const res = await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/servers/${encodeURIComponent(state.currentServerId)}/worlds/upload?${qs.toString()}`);
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable) {
          const pct = Math.round((ev.loaded / ev.total) * 100);
          $("world-upload-progress-pct").textContent = `${pct}%`;
          $("world-upload-progress-bar").style.width = `${pct}%`;
        }
      };
      xhr.onload = () => {
        try {
          const d = JSON.parse(xhr.responseText);
          if (xhr.status >= 200 && xhr.status < 300) resolve(d);
          else reject(new Error(d.error || `Upload failed (${xhr.status})`));
        } catch { reject(new Error(`Upload failed (${xhr.status})`)); }
      };
      xhr.onerror = () => reject(new Error("Network error during world upload."));
      xhr.send(file);
    });
    state.pendingWorldFile = null;
    $("world-upload-form").reset();
    $("world-upload-active").checked = true;
    $("world-file-label").textContent = "Drag & drop a world .zip here — or click to browse";
    toast(`Extracted world '${res.world}' (${res.extracted} files)`);
    await loadWorldsTab();
  } catch (err) {
    toast(err.message, "err");
  } finally {
    $("world-upload-progress-wrap").classList.add("hidden");
    btn.disabled = false;
  }
});
$("addon-upload-input").addEventListener("change", async (e) => {
  const files = Array.from(e.target.files || []);
  e.target.value = "";
  for (const file of files) {
    try {
      const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/addons/upload?filename=${encodeURIComponent(file.name)}`, { method: "POST", body: file });
      toast(`Uploaded ${res.filename}`);
    } catch (err) { toast(`${file.name}: ${err.message}`, "err"); }
  }
  await loadInstalledAddons();
});

async function uploadPalworldModFiles(fileList) {
  const sid = state.currentServerId;
  if (!sid) return;
  const target = $("palmod-target")?.value || "~mods";
  for (const file of Array.from(fileList || [])) {
    try {
      const res = await api(
        `/api/servers/${encodeURIComponent(sid)}/addons/upload?filename=${encodeURIComponent(file.name)}&target=${encodeURIComponent(target)}`,
        { method: "POST", body: file }
      );
      const list = (res.installed && res.installed.length) ? res.installed.join(", ") : res.filename;
      toast(`Installed Palworld mod: ${list}`);
    } catch (err) { toast(`${file.name}: ${err.message}`, "err"); }
  }
  await loadInstalledAddons();
}
const palDz = $("palmod-dropzone");
palDz?.addEventListener("click", () => $("palmod-upload-input")?.click());
palDz?.addEventListener("dragover", (e) => { e.preventDefault(); palDz.classList.add("dragover"); });
palDz?.addEventListener("dragleave", () => palDz.classList.remove("dragover"));
palDz?.addEventListener("drop", (e) => {
  e.preventDefault();
  palDz.classList.remove("dragover");
  if (e.dataTransfer.files?.length) uploadPalworldModFiles(e.dataTransfer.files);
});
$("palmod-upload-input")?.addEventListener("change", (e) => {
  const files = e.target.files;
  uploadPalworldModFiles(files);
  e.target.value = "";
});
$("palmod-url-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const sid = state.currentServerId;
  const url = $("palmod-url-input")?.value.trim();
  const target = $("palmod-target")?.value || "~mods";
  const btn = $("palmod-url-btn");
  if (!sid || !url) return;
  if (btn) btn.disabled = true;
  try {
    const res = await api(`/api/servers/${encodeURIComponent(sid)}/addons/url`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, target }),
    });
    const list = (res.installed && res.installed.length) ? res.installed.join(", ") : res.filename;
    toast(`Installed Palworld mod: ${list}`);
    $("palmod-url-input").value = "";
    await loadInstalledAddons();
  } catch (err) { toast(err.message, "err"); }
  finally { if (btn) btn.disabled = false; }
});

// ---- Properties (Expanded + Searchable) ----
const PROP_FIELDS = [
  ["motd", "MOTD (Server Description)", "text"],
  ["max-players", "Max Players", "number"],
  ["gamemode", "Default Gamemode", "select", ["survival", "creative", "adventure", "spectator"]],
  ["force-gamemode", "Force Gamemode on Join", "select", ["false", "true"]],
  ["difficulty", "Difficulty", "select", ["peaceful", "easy", "normal", "hard"]],
  ["hardcore", "Hardcore Mode", "select", ["false", "true"]],
  ["online-mode", "Online Mode (Mojang Auth)", "select", ["true", "false"]],
  ["white-list", "Whitelist Enabled", "select", ["false", "true"]],
  ["enforce-whitelist", "Enforce Whitelist", "select", ["false", "true"]],
  ["pvp", "PvP Enabled", "select", ["true", "false"]],
  ["view-distance", "View Distance (Chunks)", "number"],
  ["simulation-distance", "Simulation Distance", "number"],
  ["spawn-protection", "Spawn Protection Radius", "number"],
  ["allow-flight", "Allow Flight (Mods/Elytra)", "select", ["false", "true"]],
  ["allow-nether", "Allow Nether", "select", ["true", "false"]],
  ["enable-command-block", "Command Blocks", "select", ["false", "true"]],
  ["spawn-monsters", "Spawn Monsters", "select", ["true", "false"]],
  ["spawn-animals", "Spawn Animals", "select", ["true", "false"]],
  ["level-name", "World Folder Name", "text"],
  ["level-seed", "World Seed", "text"],
  ["max-tick-time", "Watchdog Max Tick (ms)", "number"],
  ["resource-pack", "Resource Pack URL", "text"],
];

const PALWORLD_PROP_CATS = [
  ["all", "All Settings"],
  ["breeding", "Egg & Breeding"],
  ["rates", "Rates & Drops"],
  ["player", "Player"],
  ["pals", "Pals & Randomizer"],
  ["bases", "Bases & Guilds"],
  ["world", "PvP & World"],
  ["server", "Server, Auth & REST"],
];

const PALWORLD_GAMEPLAY_PRESETS = {
  casual: {
    Difficulty: "Casual",
    DeathPenalty: "None",
    ExpRate: "1.5",
    PalCaptureRate: "1.5",
    WorkSpeedRate: "1.5",
    PalEggDefaultHatchingTime: "2",
    CollectionDropRate: "1.5",
    PlayerStaminaDecreaceRate: "0.7",
    bIsPvP: "False",
    bEnablePlayerToPlayerDamage: "False",
    bEnableInvaderEnemy: "False",
  },
  normal: {
    Difficulty: "Normal",
    DeathPenalty: "All",
    ExpRate: "1",
    PalCaptureRate: "1",
    WorkSpeedRate: "1",
    PalEggDefaultHatchingTime: "72",
    CollectionDropRate: "1",
    PlayerStaminaDecreaceRate: "1",
    bIsPvP: "False",
    bEnablePlayerToPlayerDamage: "False",
    bEnableInvaderEnemy: "True",
  },
  hard: {
    Difficulty: "Hard",
    DeathPenalty: "ItemAndEquipmentAndPal",
    ExpRate: "0.8",
    PalCaptureRate: "0.8",
    WorkSpeedRate: "1",
    PalEggDefaultHatchingTime: "72",
    CollectionDropRate: "0.8",
    PlayerStaminaDecreaceRate: "1",
    bIsPvP: "False",
    bEnablePlayerToPlayerDamage: "False",
    bEnableInvaderEnemy: "True",
  },
  coop: {
    Difficulty: "Normal",
    DeathPenalty: "Item",
    ExpRate: "2",
    PalCaptureRate: "1.5",
    WorkSpeedRate: "2",
    PalEggDefaultHatchingTime: "1",
    CollectionDropRate: "2",
    PlayerStaminaDecreaceRate: "0.8",
    bIsPvP: "False",
    bEnablePlayerToPlayerDamage: "False",
    bEnableInvaderEnemy: "True",
  },
  instant_boost: {
    Difficulty: "None",
    DeathPenalty: "None",
    ExpRate: "2",
    PalCaptureRate: "1.5",
    WorkSpeedRate: "2",
    PalEggDefaultHatchingTime: "0",
    CollectionDropRate: "2",
    CollectionObjectHpRate: "0.5",
    PlayerStaminaDecreaceRate: "0.5",
    PlayerStomachDecreaceRate: "0.5",
    BuildObjectDeteriorationDamageRate: "0",
    bIsPvP: "False",
    bEnablePlayerToPlayerDamage: "False",
  },
  pvp: {
    Difficulty: "Normal",
    DeathPenalty: "ItemAndEquipmentAndPal",
    ExpRate: "2",
    PalCaptureRate: "1.2",
    WorkSpeedRate: "1.5",
    PalEggDefaultHatchingTime: "4",
    CollectionDropRate: "1.5",
    PlayerStaminaDecreaceRate: "1",
    bIsPvP: "True",
    bEnablePlayerToPlayerDamage: "True",
    bEnableInvaderEnemy: "True",
  },
};

// [key, label, type, optionsOrStep, category, hint]
const PALWORLD_PROP_FIELDS = [
  // Egg & Breeding
  ["PalEggDefaultHatchingTime", "Egg Hatching Time (Hours)", "number", "any", "breeding", "0 = Instant hatch, 2 = Casual, 72 = Official default"],
  ["WorkSpeedRate", "Base & Breeding Work Speed", "number", "any", "breeding", "Multiplier for base Pals, crafting & breeding timers"],
  ["bAllowGlobalPalboxExport", "Global Palbox Export", "select", ["True", "False"], "breeding", "Allow exporting Pals to Global Palbox"],
  ["bAllowGlobalPalboxImport", "Global Palbox Import", "select", ["False", "True"], "breeding", "Allow importing Pals from Global Palbox"],
  // Rates & Drops
  ["Difficulty", "Difficulty Preset", "select", ["None", "Casual", "Normal", "Hard"], "rates", "Base preset; individual rates below override"],
  ["ExpRate", "XP Gain Multiplier", "number", "any", "rates", "1 = Normal, 2 = 2x XP, 5 = Fast leveling"],
  ["PalCaptureRate", "Pal Capture Rate", "number", "any", "rates", "1 = Normal, 2 = 2x easier capture chance"],
  ["PalSpawnNumRate", "Wild Pal Spawn Multiplier", "number", "any", "rates", "Spawn density multiplier (keep <= 3 for stable CPU)"],
  ["CollectionDropRate", "Gather & Harvest Drop Rate", "number", "any", "rates", "Resources gained from trees, ore, berries & drops"],
  ["CollectionObjectHpRate", "Resource Node HP Rate", "number", "any", "rates", "0.5 = Harvest trees & rocks 2x faster"],
  ["CollectionObjectRespawnSpeedRate", "Resource Respawn Interval", "number", "any", "rates", "Lower = faster node respawn (0.5 = 2x faster)"],
  ["EnemyDropItemRate", "Enemy Loot Drop Rate", "number", "any", "rates", "Drops from defeated wild & boss Pals"],
  ["DayTimeSpeedRate", "Daytime Speed Rate", "number", "any", "rates", "1 = Normal, 0.5 = Days last 2x longer"],
  ["NightTimeSpeedRate", "Nighttime Speed Rate", "number", "any", "rates", "1 = Normal, 2 = Nights pass 2x faster"],
  ["SupplyDropSpan", "Supply / Meteor Drop Span (Min)", "number", "1", "rates", "Minutes between meteor & supply drops (default 180)"],
  ["ItemWeightMultiplier", "Inventory Weight Multiplier", "number", "any", "rates", "0.5 = Half carry weight, 0 = No encumbrance"],
  // Player
  ["DeathPenalty", "Death Penalty", "select", ["All", "None", "Item", "ItemAndEquipment", "ItemAndEquipmentAndPal"], "player", "None = Keep everything on death"],
  ["PlayerStaminaDecreaceRate", "Player Stamina Drain Rate", "number", "any", "player", "0.5 = Half stamina drain, 0.1 = Nearly endless"],
  ["PlayerStomachDecreaceRate", "Player Hunger Drain Rate", "number", "any", "player", "0.5 = Get hungry half as fast"],
  ["PlayerAutoHPRegeneRate", "Player Natural HP Regen", "number", "any", "player", "Passive health regeneration speed"],
  ["PlayerAutoHpRegeneRateInSleep", "Player Bed HP Regen", "number", "any", "player", "Health regeneration while sleeping"],
  ["PlayerDamageRateAttack", "Player Attack Damage", "number", "any", "player", "Outgoing damage multiplier for players"],
  ["PlayerDamageRateDefense", "Player Damage Taken", "number", "any", "player", "0.5 = Players take half damage"],
  ["EquipmentDurabilityDamageRate", "Gear Durability Loss Rate", "number", "any", "player", "0.5 = 2x durability, 0 = Unbreakable weapons/armor"],
  ["bEnableNonLoginPenalty", "Idle / No-Login Penalty", "select", ["True", "False"], "player", "Apply inactivity decay rules"],
  ["bExistPlayerAfterLogout", "Keep Character After Logout", "select", ["False", "True"], "player", "Keep sleeping body in world when offline"],
  // Pals & Randomizer
  ["PalStaminaDecreaceRate", "Pal Stamina Drain Rate", "number", "any", "pals", "Mount & combat Pal stamina drain (0.5 = 2x stamina)"],
  ["PalStomachDecreaceRate", "Pal Hunger Drain Rate", "number", "any", "pals", "How quickly working/party Pals lose sanity & food"],
  ["PalAutoHPRegeneRate", "Pal Natural HP Regen", "number", "any", "pals", "Passive HP regeneration for Pals"],
  ["PalAutoHpRegeneRateInSleep", "Palbox / Bed HP Regen", "number", "any", "pals", "HP recovery rate in Palbox or Pal beds"],
  ["PalDamageRateAttack", "Pal Attack Damage", "number", "any", "pals", "Damage dealt by all Pals"],
  ["PalDamageRateDefense", "Pal Damage Taken", "number", "any", "pals", "Incoming damage taken by Pals"],
  ["EnablePredatorBossPal", "Rampaging / Predator Pals", "select", ["True", "False"], "pals", "Enable Predator boss spawns in the wild"],
  ["bActiveUNKO", "Pal Dung Drops (UNKO)", "select", ["False", "True"], "pals", "Allow wild Pals to leave dung drops"],
  ["RandomizerType", "Pal Randomizer Mode", "select", ["None", "Region", "All"], "pals", "Shuffle wild Pal spawns by region or world-wide"],
  ["RandomizerSeed", "Randomizer Seed", "text", null, "pals", "Seed string used when Randomizer Mode != None"],
  ["bIsRandomizerPalLevelRandom", "Randomize Pal Levels", "select", ["False", "True"], "pals", "Also randomize Pal levels in randomizer mode"],
  // Bases & Guilds
  ["BaseCampMaxNum", "Max Bases (Entire World)", "number", "1", "bases", "Server-wide cap on total bases (default 128)"],
  ["BaseCampMaxNumInGuild", "Max Bases Per Guild", "number", "1", "bases", "How many bases each guild can place (default 4)"],
  ["BaseCampWorkerMaxNum", "Max Worker Pals Per Base", "number", "1", "bases", "Workers active at one Palbox (15–20 typical)"],
  ["GuildPlayerMaxNum", "Max Players Per Guild", "number", "1", "bases", "Maximum members per guild (default 20)"],
  ["BuildObjectHpRate", "Structure HP Multiplier", "number", "any", "bases", "Health multiplier for walls & structures"],
  ["BuildObjectDamageRate", "Structure Damage Rate", "number", "any", "bases", "Damage multiplier against buildings (0 = immune)"],
  ["BuildObjectDeteriorationDamageRate", "Structure Decay Rate", "number", "any", "bases", "0 = Disable decay outside base radius"],
  ["MaxBuildingLimitNum", "Max Buildings Per Base", "number", "1", "bases", "0 = Unlimited build pieces per base"],
  ["bEnableInvaderEnemy", "Base Raids / Invaders", "select", ["True", "False"], "bases", "Toggle random raids attacking bases"],
  ["bAutoResetGuildNoOnlinePlayers", "Auto-Disband Inactive Guilds", "select", ["False", "True"], "bases", "Remove deserted guilds automatically"],
  ["AutoResetGuildTimeNoOnlinePlayers", "Inactive Guild Timeout (Hours)", "number", "any", "bases", "Hours offline before auto-disband (default 72)"],
  ["bBuildAreaLimit", "No-Build Zone Restrictions", "select", ["False", "True"], "bases", "Restrict building near fast travel & boss towers"],
  ["bInvisibleOtherGuildBaseCampAreaFX", "Hide Other Guild Circles", "select", ["False", "True"], "bases", "Hide visual perimeter rings of rival bases"],
  // PvP & World
  ["bIsPvP", "PvP Mode", "select", ["False", "True"], "world", "Enable PvP combat & raiding"],
  ["bEnablePlayerToPlayerDamage", "Player vs Player Damage", "select", ["False", "True"], "world", "Allow players to damage each other"],
  ["bEnableFriendlyFire", "Guild Friendly Fire", "select", ["False", "True"], "world", "Allow hitting guildmates"],
  ["bEnableDefenseOtherGuildPlayer", "Raid Other Guild Buildings", "select", ["False", "True"], "world", "Allow attacking other guilds' structures"],
  ["bCanPickupOtherGuildDeathPenaltyDrop", "Loot Other Guild Death Bags", "select", ["False", "True"], "world", "Allow picking up others' dropped death bags"],
  ["bEnableFastTravel", "Fast Travel Towers", "select", ["True", "False"], "world", "Enable Great Eagle Statue teleportation"],
  ["bIsStartLocationSelectByMap", "Pick Starting Region", "select", ["True", "False"], "world", "Let players pick starting zone on first join"],
  ["DropItemMaxNum", "Max Ground Dropped Items", "number", "1", "world", "World cap on ground items (default 3000)"],
  ["DropItemAliveMaxHours", "Dropped Item Despawn (Hours)", "number", "any", "world", "Hours before ground items despawn"],
  ["autoSaveSpan", "Autosave Span (Sec)", "number", "any", "world", "Autosave interval in seconds (default 30)"],
  ["bIsUseBackupSaveData", "Keep Internal Save Backups", "select", ["True", "False"], "world", "Maintain rotating local backup saves"],
  // Server, Auth & REST
  ["ServerName", "Server Name", "text", null, "server", "Displayed in browser & join banner"],
  ["ServerDescription", "Server Description", "text", null, "server", "Displayed on server info screen"],
  ["ServerPassword", "Join Password", "text", null, "server", "Optional password required to join server"],
  ["AdminPassword", "Admin / REST Password", "text", null, "server", "Used by /AdminPassword and Sanourah REST"],
  ["ServerPlayerMaxNum", "Max Players", "number", "1", "server", "Max concurrent players (up to 32)"],
  ["bIsMultiplay", "Public Server Listing", "select", ["False", "True"], "server", "Broadcast to community server list"],
  ["bUseAuth", "Steam / EOS Auth", "select", ["True", "False"], "server", "Verify player accounts on join"],
  ["AllowConnectPlatform", "Primary Platform", "select", ["Steam", "Xbox"], "server", "Default connection platform"],
  ["CrossplayPlatforms", "Crossplay Platforms", "text", null, "server", "Format: (Steam,Xbox,PS5,Mac)"],
  ["PublicIP", "Override Public IP", "text", null, "server", "Optional explicit IP advertised to lobby"],
  ["Region", "Region Tag", "text", null, "server", "Optional region label (blank = auto)"],
  ["bShowPlayerList", "Show Player List in Browser", "select", ["False", "True"], "server", "Expose player list in lobby query"],
  ["ChatPostLimitPerMinute", "Chat Rate Limit (/min)", "number", "1", "server", "Messages per player per minute"],
  ["RESTAPIEnabled", "Built-in REST API", "select", ["True", "False"], "server", "Required for Sanourah live stats, players & console"],
  ["RESTAPIPort", "REST API Local Port", "number", "1", "server", "Loopback port (managed automatically)"],
  ["RCONEnabled", "Source RCON Enabled", "select", ["False", "True"], "server", "Optional legacy RCON"],
  ["RCONPort", "Source RCON Port", "number", "1", "server", "Port when RCONEnabled=True"],
  ["BanListURL", "Global Banlist URL", "text", null, "server", "Banlist feed URL"],
];

let _loadedProps = {};

function countPendingPropChanges() {
  const keys = new Set([...Object.keys(_loadedProps || {}), ...Object.keys(state._origLoadedProps || {})]);
  let n = 0;
  for (const k of keys) {
    if (String(_loadedProps[k] ?? "") !== String(state._origLoadedProps?.[k] ?? "")) n++;
  }
  return n;
}

function updatePropsPendingIndicator() {
  const n = countPendingPropChanges();
  const badge = $("props-changes-badge");
  const saveBtn = $("save-props-btn");
  if (badge) {
    badge.classList.toggle("hidden", n === 0);
    badge.textContent = `${n} pending`;
  }
  if (saveBtn) {
    saveBtn.textContent = n > 0 ? `Save Properties (${n})` : "Save Properties";
  }
}

function renderPropsCatBar(isPal) {
  const bar = $("props-cat-bar");
  if (!bar) return;
  if (!isPal || state.rawPropsMode) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    return;
  }
  bar.classList.remove("hidden");
  const countByCat = {};
  for (const item of PALWORLD_PROP_FIELDS) {
    const cat = item[4] || "all";
    countByCat[cat] = (countByCat[cat] || 0) + 1;
  }
  bar.innerHTML =
    `<span class="chip-row-label">Sections:</span>` +
    PALWORLD_PROP_CATS.map(([id, lbl]) => {
      const cnt = id === "all" ? PALWORLD_PROP_FIELDS.length : (countByCat[id] || 0);
      const act = state.propsCat === id ? " active" : "";
      return `<button type="button" class="chip${act}" data-action="props-cat" data-cat="${esc(id)}">${esc(lbl)} (${cnt})</button>`;
    }).join("");
}

function renderPropertiesForm() {
  const srv = state.servers.find((s) => s.id === state.currentServerId);
  const isPal = srv?.software === "palworld";
  const schema = isPal ? PALWORLD_PROP_FIELDS : PROP_FIELDS;
  const q = ($("props-search-input")?.value || "").trim().toLowerCase();
  const cat = isPal && !q ? (state.propsCat || "all") : "all";
  renderPropsCatBar(isPal);

  const fields = schema.filter((item) => {
    const [key, label, , , itemCat, hint] = item;
    if (cat !== "all" && itemCat !== cat) return false;
    if (!q) return true;
    return (
      key.toLowerCase().includes(q) ||
      label.toLowerCase().includes(q) ||
      (hint && hint.toLowerCase().includes(q)) ||
      (itemCat && itemCat.toLowerCase().includes(q))
    );
  });

  if (!fields.length) {
    $("props-form-grid").innerHTML = `<p class="muted sm-text" style="grid-column:1/-1;margin:8px 0">No matching settings found.</p>`;
    updatePropsPendingIndicator();
    return;
  }

  $("props-form-grid").innerHTML = fields.map(([key, label, type, optionsOrStep, , hint]) => {
    const val = _loadedProps[key] ?? "";
    const orig = state._origLoadedProps?.[key] ?? "";
    const modCls = String(val) !== String(orig) ? " prop-modified" : "";
    const hintHtml = hint ? `<div class="prop-hint">${esc(hint)}</div>` : "";
    if (type === "select") {
      return `<label class="prop-field${modCls}" data-prop-wrap="${esc(key)}"><span>${esc(label)} <code class="sm-text">${esc(key)}</code></span><select data-prop="${esc(key)}">${optionsOrStep.map((o) => `<option value="${esc(o)}" ${val === o ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>${hintHtml}</label>`;
    }
    const stepAttr = type === "number" ? ` step="${esc(optionsOrStep || "any")}" min="0"` : "";
    return `<label class="prop-field${modCls}" data-prop-wrap="${esc(key)}"><span>${esc(label)} <code class="sm-text">${esc(key)}</code></span><input data-prop="${esc(key)}" type="${type}"${stepAttr} value="${esc(val)}" />${hintHtml}</label>`;
  }).join("");
  updatePropsPendingIndicator();
}

// ---- Quick Config Files & Visual Minecraft MOTD Designer ----
const MC_COLORS = {
  "0": "#000000", "1": "#0000aa", "2": "#00aa00", "3": "#00aaaa",
  "4": "#aa0000", "5": "#aa00aa", "6": "#ffaa00", "7": "#aaaaaa",
  "8": "#555555", "9": "#5555ff", a: "#55ff55", b: "#55ffff",
  c: "#ff5555", d: "#ff55ff", e: "#ffff55", f: "#ffffff",
};

function renderMinecraftMotdHtml(rawText) {
  const normalized = String(rawText || "").replace(/\\u00[aA]7/g, "§").replace(/&([0-9a-fk-orA-FK-OR])/g, "§$1");
  const lines = normalized.split(/\\n|\n/).slice(0, 2);
  return lines.map((line) => {
    let color = "#aaaaaa";
    let bold = false, italic = false, under = false, strike = false;
    let out = "";
    let buf = "";
    const flush = () => {
      if (!buf) return;
      const styles = [`color:${color}`];
      if (bold) styles.push("font-weight:700");
      if (italic) styles.push("font-style:italic");
      const decs = [];
      if (under) decs.push("underline");
      if (strike) decs.push("line-through");
      if (decs.length) styles.push(`text-decoration:${decs.join(" ")}`);
      out += `<span style="${styles.join(";")}">${esc(buf)}</span>`;
      buf = "";
    };
    for (let i = 0; i < line.length; i++) {
      if (line[i] === "§" && i + 1 < line.length) {
        const c = line[i + 1].toLowerCase();
        if (MC_COLORS[c]) {
          flush();
          color = MC_COLORS[c];
          bold = italic = under = strike = false;
          i++;
          continue;
        } else if (c === "l") { flush(); bold = true; i++; continue; }
        else if (c === "o") { flush(); italic = true; i++; continue; }
        else if (c === "n") { flush(); under = true; i++; continue; }
        else if (c === "m") { flush(); strike = true; i++; continue; }
        else if (c === "r") { flush(); color = "#aaaaaa"; bold = italic = under = strike = false; i++; continue; }
      }
      buf += line[i];
    }
    flush();
    return out || "&nbsp;";
  }).join("<br/>");
}

function encodeMotdForProperties(line1, line2) {
  const conv = (s) => String(s || "").replace(/[&§]([0-9a-fk-orA-FK-OR])/g, (_, c) => `\\u00A7${c.toLowerCase()}`);
  const l1 = conv(line1);
  const l2 = conv(line2);
  return l2 ? `${l1}\\n${l2}` : l1;
}

function syncMotdDesignerFromProps() {
  const srv = state.servers.find((s) => s.id === state.currentServerId);
  $("motd-preview-name").textContent = srv?.name || "Minecraft Server";
  const iconEl = $("motd-preview-icon");
  if (srv?.has_icon) {
    iconEl.innerHTML = `<img src="/api/servers/${encodeURIComponent(srv.id)}/icon?t=${srv.icon_mtime || 0}" alt="" />`;
  } else {
    iconEl.textContent = (srv?.name || "MC").slice(0, 2).toUpperCase();
  }
  const raw = (_loadedProps.motd || "A Minecraft Server").replace(/\\u00[aA]7/g, "&").replace(/§/g, "&");
  const parts = raw.split(/\\n|\n/);
  $("motd-line-1").value = parts[0] || "";
  $("motd-line-2").value = parts[1] || "";
  $("motd-preview-lines").innerHTML = renderMinecraftMotdHtml(raw);
}

function updateMotdPreviewAndProp() {
  const l1 = $("motd-line-1").value;
  const l2 = $("motd-line-2").value;
  const combined = l2 ? `${l1}\n${l2}` : l1;
  $("motd-preview-lines").innerHTML = renderMinecraftMotdHtml(combined);
  const encoded = encodeMotdForProperties(l1, l2);
  _loadedProps.motd = encoded;
  const propInput = document.querySelector('[data-prop="motd"]');
  if (propInput) propInput.value = encoded;
}

["motd-line-1", "motd-line-2"].forEach((id) => {
  $(id).addEventListener("focus", () => { state.activeMotdInput = id; });
  $(id).addEventListener("input", updateMotdPreviewAndProp);
});
$("motd-clear-btn").addEventListener("click", () => {
  $("motd-line-1").value = $("motd-line-1").value.replace(/[&§][0-9a-fk-orA-FK-OR]/g, "");
  $("motd-line-2").value = $("motd-line-2").value.replace(/[&§][0-9a-fk-orA-FK-OR]/g, "");
  updateMotdPreviewAndProp();
});

async function loadQuickConfigs() {
  const sid = state.currentServerId;
  if (!sid) return;
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/configs`);
    const cfgs = data.configs || [];
    const bar = $("quick-configs-bar");
    if (!cfgs.length) {
      bar.innerHTML = `<span class="muted sm-text">Config files will appear here after the server runs once.</span>`;
      return;
    }
    bar.innerHTML = cfgs.map((c) =>
      `<button type="button" class="chip" data-action="open-file" data-path="${esc(c.path)}">${esc(c.label)}</button>`
    ).join("");
  } catch {}
}

async function loadProperties() {
  const sid = state.currentServerId;
  if (!sid) return;
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/properties`);
    if (state.currentServerId !== sid) return;
    const srv = state.servers.find((s) => s.id === sid);
    const caps = gameCaps(srv);
    const isPal = srv?.software === "palworld" || data.software === "palworld";
    if ($("props-card-title")) $("props-card-title").textContent = data.file || (isPal ? "PalWorldSettings.ini" : "server.properties");
    if ($("props-card-subtitle")) {
      $("props-card-subtitle").textContent = isPal
        ? "Edit any combination of gameplay, egg hatching, stamina, player, base & server settings below, then click Save Properties once (restart server to apply)."
        : "Changes apply after restarting the server.";
    }
    if ($("quick-configs-desc")) {
      $("quick-configs-desc").textContent = isPal
        ? "One-click editor for PalWorldSettings.ini & DefaultPalWorldSettings.ini on disk."
        : "One-click editor for server configs on disk.";
    }
    $("motd-designer-card")?.classList.toggle("hidden", !caps.supports_motd || state.rawPropsMode);
    $("palworld-presets-card")?.classList.toggle("hidden", !isPal || state.rawPropsMode);
    _loadedProps = data.properties || {};
    state._origLoadedProps = { ..._loadedProps };
    $("props-raw-editor").value = data.raw || "";
    if (isPal && $("pal-rest-info")) {
      const restEnabled = _loadedProps.RESTAPIEnabled || "True";
      const restPort = _loadedProps.RESTAPIPort || srv?.palworld_rest_port || "auto";
      const pwState = (_loadedProps.AdminPassword || "").trim() ? "configured" : "missing";
      $("pal-rest-info").innerHTML = `Loopback REST: <code>http://127.0.0.1:${esc(restPort)}/v1/api</code> (${esc(restEnabled)}) &bull; Game UDP: <code>${esc(srv?.port || _loadedProps.PublicPort || 8211)}</code> &bull; AdminPassword: <code>${pwState}</code>`;
    }
    renderPropertiesForm();
    if (caps.supports_motd) syncMotdDesignerFromProps();
  } catch (err) { toast(err.message, "err"); }
}
$("props-search-input").addEventListener("input", renderPropertiesForm);
function handlePropFieldEdit(e) {
  const prop = e.target?.dataset?.prop;
  if (!prop) return;
  const val = e.target.type === "checkbox" ? String(e.target.checked) : e.target.value;
  _loadedProps[prop] = val;
  const wrap = e.target.closest("[data-prop-wrap]");
  if (wrap) {
    wrap.classList.toggle("prop-modified", String(val) !== String(state._origLoadedProps?.[prop] ?? ""));
  }
  updatePropsPendingIndicator();
  if (prop === "motd") syncMotdDesignerFromProps();
}
$("props-form-grid").addEventListener("input", handlePropFieldEdit);
$("props-form-grid").addEventListener("change", handlePropFieldEdit);
$("pal-copy-admin-pw-btn")?.addEventListener("click", () => {
  const pw = String(_loadedProps.AdminPassword || "").trim();
  if (!pw) return toast("AdminPassword is not set in PalWorldSettings.ini", "err");
  copyToClipboard(pw, "Copied Palworld AdminPassword");
});
window.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "s") return;
  if ($("view-server-detail")?.classList.contains("hidden")) return;
  if ($("tab-properties")?.classList.contains("hidden")) return;
  if (!$("file-modal")?.classList.contains("hidden")) return;
  e.preventDefault();
  $("save-props-btn")?.click();
});
$("toggle-raw-props-btn").addEventListener("click", () => {
  state.rawPropsMode = !state.rawPropsMode;
  const srv = state.servers.find((s) => s.id === state.currentServerId);
  const isPal = srv?.software === "palworld";
  $("props-form-grid").classList.toggle("hidden", state.rawPropsMode);
  $("props-raw-editor").classList.toggle("hidden", !state.rawPropsMode);
  $("props-search-input").classList.toggle("hidden", state.rawPropsMode);
  $("motd-designer-card")?.classList.toggle("hidden", isPal || state.rawPropsMode);
  $("palworld-presets-card")?.classList.toggle("hidden", !isPal || state.rawPropsMode);
  renderPropsCatBar(isPal);
  $("toggle-raw-props-btn").textContent = state.rawPropsMode ? "Form Mode" : "Raw Mode";
});
$("save-props-btn").addEventListener("click", async () => {
  try {
    let payload;
    if (state.rawPropsMode) {
      payload = { raw: $("props-raw-editor").value };
    } else {
      const merged = { ..._loadedProps };
      document.querySelectorAll("[data-prop]").forEach((el) => {
        merged[el.dataset.prop] = el.value;
      });
      payload = { properties: merged };
    }
    const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/properties`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    });
    const cfgName = res.file || "server.properties";
    toast(`Saved ${cfgName} (restart server to apply)`);
    await loadProperties();
  } catch (err) { toast(err.message, "err"); }
});

// ---- Players (with Avatars & 1-Click List Actions) ----
function playerAvatarHtml(name, isPal = false) {
  const safe = esc(name);
  if (isPal) return `<strong>${safe}</strong>`;
  return `<img class="player-avatar" src="https://mc-heads.net/avatar/${encodeURIComponent(name)}/28" alt="" loading="lazy" /><strong>${safe}</strong>`;
}
document.addEventListener("error", (e) => {
  if (e.target && e.target.classList && e.target.classList.contains("player-avatar")) {
    e.target.style.display = "none";
  }
}, true);

function renderOnlinePlayers(srv, onlineDetail = null) {
  const isPal = srv?.software === "palworld";
  const players = (isPal && Array.isArray(onlineDetail) && onlineDetail.length)
    ? onlineDetail
    : (srv?.online_players || []).map((name) => ({ name }));
  $("players-online-count").textContent = String(players.length);
  $("players-online-list").innerHTML = players.length
    ? players.map((p) => {
        const pname = typeof p === "string" ? p : (p.name || p.userId || "");
        const target = (typeof p === "object" && p.userId) ? p.userId : pname;
        const meta = (isPal && typeof p === "object" && (p.level != null || p.userId))
          ? `<span class="muted sm-text">${p.level != null ? `Lv.${p.level} ` : ""}${p.userId ? `(${esc(p.userId)})` : ""}</span>`
          : "";
        const btns = isPal
          ? `<button type="button" class="btn warn xs" data-action="player-act" data-player="${esc(target)}" data-op="kick">Kick</button>
             <button type="button" class="btn danger xs" data-action="player-act" data-player="${esc(target)}" data-op="ban">Ban</button>`
          : `<button type="button" class="btn ghost xs" data-action="player-act" data-player="${esc(pname)}" data-op="op">OP</button>
             <button type="button" class="btn ghost xs" data-action="player-act" data-player="${esc(pname)}" data-op="gamemode_creative">Creative</button>
             <button type="button" class="btn ghost xs" data-action="player-act" data-player="${esc(pname)}" data-op="gamemode_survival">Survival</button>
             <button type="button" class="btn warn xs" data-action="player-act" data-player="${esc(pname)}" data-op="kick">Kick</button>
             <button type="button" class="btn danger xs" data-action="player-act" data-player="${esc(pname)}" data-op="ban">Ban</button>`;
        return `<div class="list-item"><div class="row-gap">${playerAvatarHtml(pname, isPal)}${meta}</div><div class="row-gap">${btns}</div></div>`;
      }).join("")
    : `<span class="muted sm-text">No players currently online.</span>`;
}

async function runPlayerAction(player, action, reason = "") {
  try {
    const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/players/action`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ player, action, reason }),
    });
    toast(`Sent: ${res.command}`);
    setTimeout(() => { refreshAll(); loadPlayers(); }, 750);
  } catch (err) { toast(err.message, "err"); }
}

async function loadPlayers() {
  const cur = state.servers.find((s) => s.id === state.currentServerId);
  const isPal = cur?.software === "palworld";
  $("players-ops-list")?.closest(".card")?.classList.toggle("hidden", isPal);
  $("players-whitelist-list")?.closest(".card")?.classList.toggle("hidden", isPal);
  const pInp = $("player-name-input");
  if (pInp) {
    pInp.placeholder = isPal ? "Player name or steam_... userId" : "Minecraft username";
    pInp.pattern = isPal ? ".{1,64}" : "[A-Za-z0-9_.]{1,32}";
  }
  const pSel = $("player-action-select");
  if (pSel) {
    const palAllowed = new Set(["kick", "ban", "pardon"]);
    Array.from(pSel.options).forEach((opt) => {
      const hide = isPal && !palAllowed.has(opt.value);
      opt.hidden = hide;
      opt.disabled = hide;
    });
    if (isPal && !palAllowed.has(pSel.value)) pSel.value = "kick";
  }
  if (cur) renderOnlinePlayers(cur);
  try {
    const data = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/players`);
    if (cur && isPal) renderOnlinePlayers(cur, data.online_detail || []);
    const renderList = (id, items, btnLabel, opName, btnCls) => {
      $(id).innerHTML = items.length
        ? items.map((p) => {
            const name = p.name || p.uuid || "";
            return `<div class="list-item">
              <div class="row-gap">${playerAvatarHtml(name, isPal)}</div>
              ${p.name ? `<button type="button" class="btn ${btnCls} xs" data-action="player-act" data-player="${esc(p.name)}" data-op="${esc(opName)}">${esc(btnLabel)}</button>` : ""}
            </div>`;
          }).join("")
        : `<span class="muted sm-text">Empty</span>`;
    };
    renderList("players-ops-list", data.ops || [], "De-OP", "deop", "ghost danger-text");
    renderList("players-whitelist-list", data.whitelist || [], "Remove", "whitelist_remove", "ghost danger-text");
    renderList("players-banned-list", data.banned || [], "Unban", "pardon", "warn");
  } catch (err) { toast(err.message, "err"); }
}

$("player-action-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await runPlayerAction(
    $("player-name-input").value.trim(),
    $("player-action-select").value,
    $("player-reason-input").value.trim()
  );
  $("player-reason-input").value = "";
});

// ---- Custom Scheduled Tasks Tab (Crafty / Apex / Pterodactyl Style) ----
function syncScheduleFormVisibility() {
  const act = $("sched-action").value;
  const stype = $("sched-type").value;
  const setWrap = (id, hidden) => {
    const wrap = $(id);
    if (!wrap) return;
    wrap.classList.toggle("hidden", hidden);
    wrap.querySelectorAll("input, select, textarea").forEach((el) => { el.disabled = hidden; });
  };
  setWrap("sched-payload-wrap", act !== "command");
  $("sched-payload").required = act === "command";
  setWrap("sched-interval-wrap", stype !== "interval");
  setWrap("sched-time-wrap", stype !== "daily");
}
$("sched-action").addEventListener("change", syncScheduleFormVisibility);
$("sched-type").addEventListener("change", syncScheduleFormVisibility);
syncScheduleFormVisibility();

async function loadSchedulesTab() {
  const sid = state.currentServerId;
  if (!sid) return;
  const srv = state.servers.find((s) => s.id === sid);
  const isPal = srv?.software === "palworld";
  if ($("sched-payload")) {
    $("sched-payload").placeholder = isPal
      ? "broadcast Server backup running soon!"
      : "say Server backup running soon!";
  }
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/schedules`);
    if (state.currentServerId !== sid) return;
    const items = data.schedules || [];
    const list = $("schedules-list");
    if (!items.length) {
      list.innerHTML = `<p class="muted sm-text">No scheduled tasks yet. Create one above for automated announcements, restarts, or backups.</p>`;
      return;
    }
    const isAdmin = state.role === "admin";
    list.innerHTML = items.map((s) => {
      const cadence = s.schedule_type === "daily" ? `Daily at ${esc(s.run_time)}` : `Every ${s.interval_minutes} min`;
      const actLabel = s.action === "command" ? `Command: <code>${esc(s.payload)}</code>` : s.action.toUpperCase();
      return `<div class="list-item">
        <div style="min-width:0">
          <div class="addon-title">
            ${esc(s.name)}
            <span class="badge ${s.enabled ? "online" : "offline"}">${s.enabled ? "Active" : "Paused"}</span>
            <span class="badge neutral">${cadence}</span>
          </div>
          <div class="muted sm-text">${actLabel}${s.last_run_at ? ` &bull; Last: ${esc(s.last_run_at)} (${esc(s.last_status || "OK")})` : " &bull; Never run yet"}</div>
        </div>
        ${isAdmin ? `<div class="row-gap">
          <button type="button" class="btn primary xs" data-action="run-schedule" data-id="${s.id}">Run Now</button>
          <button type="button" class="btn ghost xs" data-action="toggle-schedule" data-id="${s.id}" data-enabled="${s.enabled ? "0" : "1"}">${s.enabled ? "Pause" : "Enable"}</button>
          <button type="button" class="btn ghost xs danger-text" data-action="delete-schedule" data-id="${s.id}">Delete</button>
        </div>` : ""}
      </div>`;
    }).join("");
  } catch (err) { toast(err.message, "err"); }
}
$("refresh-schedules-btn").addEventListener("click", loadSchedulesTab);
$("schedule-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/schedules`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("sched-name").value.trim(),
        action: $("sched-action").value,
        payload: $("sched-payload").value.trim(),
        schedule_type: $("sched-type").value,
        interval_minutes: parseInt($("sched-interval").value || "60", 10),
        run_time: $("sched-time").value.trim() || "04:00",
        enabled: true,
      }),
    });
    $("schedule-create-form").reset();
    $("sched-interval").value = "60";
    $("sched-time").value = "04:00";
    syncScheduleFormVisibility();
    toast("Scheduled task added");
    await loadSchedulesTab();
  } catch (err) { toast(err.message, "err"); }
});

// ---- Per-Server Live Metrics Chart ----
function renderServerMetricsChart(data) {
  if (!data) return;
  const hist = data.history || [];
  const memLimit = Math.max(1, Number(data.memory_mb || 4096));
  const svg = $("srv-metrics-svg");
  const { W, H } = measureChartSvg(svg, 230);
  const padL = 42, padR = 14, padT = 14, padB = 14;
  const plotW = Math.max(10, W - padL - padR);
  const plotH = Math.max(10, H - padT - padB);

  if (hist.length < 2) {
    svg.innerHTML = `<text x="${(W / 2).toFixed(1)}" y="${(H / 2).toFixed(1)}" text-anchor="middle" dominant-baseline="middle" fill="#8ca0c2" font-size="13" font-family="inherit">${
      data.state === "online" || data.state === "starting"
        ? "Collecting 10-second telemetry samples... Check back in a moment."
        : "Start this server to collect live CPU, RAM, and player history."
    }</text>`;
    $("srv-metrics-legend").textContent = `State: ${data.state} • Allocated RAM: ${memLimit} MB • ${hist.length} sample(s)`;
    return;
  }

  const maxPlayers = Math.max(4, ...hist.map((p) => Number(p.players || 0)));
  const grid = [0, 25, 50, 75, 100].map((y) => {
    const py = padT + plotH * (1 - y / 100);
    return `<line x1="${padL}" y1="${py.toFixed(1)}" x2="${W - padR}" y2="${py.toFixed(1)}" stroke="rgba(148,163,184,0.16)" stroke-dasharray="${y === 0 || y === 100 ? "none" : "4 4"}"/>` +
           `<text x="${padL - 8}" y="${py.toFixed(1)}" text-anchor="end" dominant-baseline="middle" fill="#8ca0c2" font-size="11" font-family="inherit">${y}%</text>`;
  }).join("");

  const seriesSvg = (vals, color, fill) => {
    const coords = vals.map((v, idx) => {
      const x = padL + (idx / Math.max(1, vals.length - 1)) * plotW;
      const clamped = Math.max(0, Math.min(100, v));
      const y = padT + plotH * (1 - clamped / 100);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const baseY = (padT + plotH).toFixed(1);
    const area = `${padL},${baseY} ${coords.join(" ")} ${W - padR},${baseY}`;
    return `<polygon points="${area}" fill="${fill}"/><polyline fill="none" stroke="${color}" stroke-width="2.2" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" points="${coords.join(" ")}"/>`;
  };

  const cpuVals = hist.map((p) => Number(p.cpu || 0));
  const ramVals = hist.map((p) => (Number(p.ram_mb || 0) / memLimit) * 100);
  const plyVals = hist.map((p) => (Number(p.players || 0) / maxPlayers) * 100);

  svg.innerHTML =
    grid +
    seriesSvg(ramVals, "#38bdf8", "rgba(56,189,248,0.12)") +
    seriesSvg(cpuVals, "#10b981", "rgba(16,185,129,0.14)") +
    seriesSvg(plyVals, "#f59e0b", "rgba(245,158,11,0.08)");

  const last = hist[hist.length - 1];
  $("srv-metrics-legend").innerHTML =
    `<span style="color:#10b981">&#9632; CPU: ${Number(last.cpu || 0).toFixed(1)}%</span> &nbsp;&bull;&nbsp; ` +
    `<span style="color:#38bdf8">&#9632; RAM: ${Number(last.ram_mb || 0).toFixed(0)} / ${memLimit} MB</span> &nbsp;&bull;&nbsp; ` +
    `<span style="color:#f59e0b">&#9632; Players: ${last.players || 0} (peak ${Math.max(...hist.map((p) => Number(p.players || 0)))})</span> &nbsp;&bull;&nbsp; ` +
    `${hist.length} samples (${Math.round((hist.length * 10) / 60)}m window)`;
}

async function loadServerMetrics() {
  const sid = state.currentServerId;
  if (!sid) return;
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/metrics`);
    state._lastSrvMetrics = data;
    requestAnimationFrame(() => renderServerMetricsChart(data));
  } catch (err) { toast(err.message, "err"); }
}
$("refresh-srv-metrics-btn").addEventListener("click", loadServerMetrics);
window.addEventListener("resize", debounce(() => {
  if (state.perfChartOpen) renderPerfChart();
  if (state.currentView === "server-detail" && !$("tab-metrics").classList.contains("hidden") && state._lastSrvMetrics) {
    renderServerMetricsChart(state._lastSrvMetrics);
  }
}, 120));

// ---- Backups + Schedule ----
function formatBackupProviderLabel(prov) {
  const map = {
    local_dir: "Mounted NAS Folder",
    sftp: "NAS (SFTP/SSH)",
    webdav: "WebDAV NAS/Cloud",
    s3: "S3 / MinIO",
    rclone: "rclone",
    none: "Local Only",
  };
  return map[String(prov || "none").toLowerCase()] || String(prov || "Local Only");
}

async function loadBackups() {
  const sid = state.currentServerId;
  const srv = state.servers.find((s) => s.id === sid);
  const isPal = srv?.software === "palworld";
  if ($("backups-live-desc")) {
    $("backups-live-desc").innerHTML = isPal
      ? "Live backups flush via Palworld REST (<code>save</code>) and archive <code>Pal/Saved/</code> (excluding logs &amp; crashes)."
      : "Live backups automatically flush world chunks (<code>save-off</code> &rarr; <code>save-all</code> &rarr; <code>save-on</code>) and exclude logs &amp; locks.";
  }
  if (srv) {
    $("bkp-enabled").checked = Boolean(srv.backup_enabled);
    $("bkp-interval").value = srv.backup_interval_hours || 24;
    $("bkp-keep").value = srv.backup_keep_count || 3;
    if ($("bkp-nas-mode")) $("bkp-nas-mode").value = srv.backup_nas_mode || "default";

    const prov = state.stats?.cloud_backup_provider || "none";
    const nasConfigured = Boolean(state.stats?.cloud_backup_enabled) && prov !== "none";
    const nasMode = srv.backup_nas_mode || "default";
    const willSync = nasConfigured && (nasMode === "always" || (nasMode === "default" && Boolean(state.stats?.cloud_backup_auto_sync)));
    if ($("bkp-nas-status-pill")) {
      const pill = $("bkp-nas-status-pill");
      if (!nasConfigured) {
        pill.className = "badge neutral";
        pill.textContent = "NAS: Not Configured";
      } else if (nasMode === "local_only") {
        pill.className = "badge neutral";
        pill.textContent = `NAS: ${formatBackupProviderLabel(prov)} (Local Only)`;
      } else if (willSync) {
        pill.className = "badge online";
        pill.textContent = `NAS: ${formatBackupProviderLabel(prov)} (Auto-Sync ON)`;
      } else {
        pill.className = "badge neutral";
        pill.textContent = `NAS: ${formatBackupProviderLabel(prov)} (Manual Sync)`;
      }
    }
    if ($("bkp-open-nas-settings-btn")) {
      $("bkp-open-nas-settings-btn").classList.toggle("hidden", state.role !== "admin");
    }

    const lastPart = srv.last_backup_at ? `Last backup: ${srv.last_backup_at}` : "No backup created yet.";
    const globalPart = (!srv.backup_enabled && state.stats?.global_backup_enabled)
      ? ` • Covered by Whole-App Schedule (every ${state.stats.global_backup_interval_hours || 24}h)`
      : "";
    $("bkp-last-label").textContent = `${lastPart}${globalPart}`;
  }
  const list = $("backups-list");
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/backups`);
    if (state.currentServerId !== sid) return;
    const bkps = data.backups || [];
    const totalMb = bkps.reduce((a, b) => a + (b.size_mb || 0), 0);
    $("backups-total-meta").textContent = bkps.length ? `(${bkps.length} snapshots • ${totalMb.toFixed(1)} MB)` : "";
    if (!bkps.length) {
      list.innerHTML = `<p class="muted sm-text">No backups yet.</p>`;
      return;
    }
    list.innerHTML = bkps.map((b) => `
      <div class="list-item">
        <div>
          <div class="addon-title">${esc(b.filename)}</div>
          <div class="muted sm-text">${b.size_mb} MB &bull; ${new Date(b.mtime * 1000).toLocaleString()}</div>
        </div>
        <div class="row-gap">
          <a class="btn ghost xs" href="/api/servers/${encodeURIComponent(sid)}/backups/${encodeURIComponent(b.filename)}/download">Download</a>
          ${state.role === "admin" && state.stats?.cloud_backup_enabled ? `<button class="btn ghost xs" data-action="sync-backup" data-fn="${esc(b.filename)}">Sync to NAS</button>` : ""}
          <button class="btn warn xs" data-action="restore-backup" data-fn="${esc(b.filename)}">Restore</button>
          <button class="btn ghost xs danger-text" data-action="delete-backup" data-fn="${esc(b.filename)}">Delete</button>
        </div>
      </div>`).join("");
  } catch (err) { toast(err.message, "err"); }
}

$("bkp-open-nas-settings-btn")?.addEventListener("click", () => {
  switchView("settings");
  setTimeout(() => {
    $("settings-cloud-backup-card")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, 80);
});

$("backup-schedule-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/backup-schedule`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        backup_enabled: $("bkp-enabled").checked,
        backup_interval_hours: parseInt($("bkp-interval").value, 10),
        backup_keep_count: parseInt($("bkp-keep").value, 10),
        backup_nas_mode: $("bkp-nas-mode") ? $("bkp-nas-mode").value : "default",
      }),
    });
    toast("Backup schedule saved");
    await refreshAll();
    await loadBackups();
  } catch (err) { toast(err.message, "err"); }
});

$("create-backup-btn").addEventListener("click", async () => {
  const btn = $("create-backup-btn"); btn.disabled = true; btn.textContent = "Backing up...";
  try {
    const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/backups`, { method: "POST" });
    toast(`Backup created: ${res.backup.filename}`);
    await loadBackups();
  } catch (err) { toast(err.message, "err"); }
  finally { btn.disabled = false; btn.textContent = "+ Create Backup"; }
});

$("backup-upload-input").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  const sid = state.currentServerId;
  if (!file || !sid) return;
  try {
    const res = await api(`/api/servers/${encodeURIComponent(sid)}/backups/upload?filename=${encodeURIComponent(file.name)}`, {
      method: "POST",
      body: file,
    });
    toast(`Uploaded backup: ${res.backup.filename}`);
    await loadBackups();
  } catch (err) {
    toast(err.message, "err");
  } finally {
    e.target.value = "";
  }
});

// ---- Files (Breadcrumbs, Filter, New File, Drag & Drop, Ctrl+S Editor) ----
function renderFileBreadcrumbs(relPath) {
  const bc = $("files-breadcrumbs");
  const parts = (relPath || "").split("/").filter(Boolean);
  let html = `<button type="button" class="crumb-btn" data-action="nav-dir" data-path="">/</button>`;
  let acc = "";
  for (const part of parts) {
    acc = acc ? `${acc}/${part}` : part;
    html += `<span class="crumb-sep">/</span><button type="button" class="crumb-btn" data-action="nav-dir" data-path="${esc(acc)}">${esc(part)}</button>`;
  }
  bc.innerHTML = html;
}

function inferLaunchModeForFile(relPath) {
  const clean = String(relPath || "").trim().replace(/^\/+/, "");
  const low = clean.toLowerCase();
  const base = low.split("/").pop() || "";
  if (!base) return "";
  if ((base === "unix_args.txt" || base === "win_args.txt" || base.endsWith("_args.txt")) && base !== "user_jvm_args.txt") return "args_file";
  if (base.endsWith(".jar")) {
    if (base.includes("installer") || low.startsWith("libraries/")) return "";
    return "jar";
  }
  if (base.endsWith(".sh") || base.endsWith(".bat") || base.endsWith(".cmd")) return "script";
  if (base === "bedrock_server" || base === "bedrock_server.exe" || base === "palserver-linux-shipping" || base === "palserver-cmd.exe") {
    return state.channel === "beta" ? "binary" : "custom";
  }
  return "";
}

function renderFilesTable() {
  const sid = state.currentServerId;
  const q = ($("files-filter-input")?.value || "").trim().toLowerCase();
  const box = $("files-table");
  const curSrv = state.servers.find((s) => s.id === sid);
  const canSetExec = state.role === "admin";
  const entries = (state.filesEntries || []).filter((e) => !q || e.name.toLowerCase().includes(q));
  if (!entries.length) {
    box.innerHTML = `<p class="muted sm-text">${state.filesEntries.length ? "No matching files." : "Empty directory."}</p>`;
    return;
  }
  box.innerHTML = entries.map((entry) => {
    const isZip = !entry.is_dir && entry.name.toLowerCase().endsWith(".zip");
    const execMode = !entry.is_dir && canSetExec ? inferLaunchModeForFile(entry.path) : "";
    const isCurrentExec = Boolean(execMode && curSrv && curSrv.launch_target === entry.path && curSrv.launch_mode === execMode);
    const execBtn = execMode
      ? `<button type="button" class="btn ghost xs" data-action="set-launch-file" data-mode="${esc(execMode)}" data-path="${esc(entry.path)}"${isCurrentExec ? " disabled" : ""}>${isCurrentExec ? "Active Exec" : "Set Executable"}</button>`
      : "";
    return `<div class="file-row">
      <button type="button" class="file-name ${entry.is_dir ? "dir" : ""}" data-action="${entry.is_dir ? "nav-dir" : "open-file"}" data-path="${esc(entry.path)}">${entry.is_dir ? "&#128193; " : "&#128196; "}${esc(entry.name)}</button>
      <div class="row-gap">
        <span class="muted sm-text">${entry.is_dir ? "Folder" : formatBytes(entry.size)}</span>
        ${execBtn}
        ${isZip ? `<button class="btn ghost xs" data-action="unzip-file" data-path="${esc(entry.path)}">Unzip</button>` : `<button class="btn ghost xs" data-action="zip-file" data-path="${esc(entry.path)}">Zip</button>`}
        ${!entry.is_dir ? `<a class="btn ghost xs" href="/api/servers/${encodeURIComponent(sid)}/files/download?path=${encodeURIComponent(entry.path)}">Download</a>` : ""}
        <button class="btn ghost xs" data-action="rename-file" data-path="${esc(entry.path)}" data-name="${esc(entry.name)}">Rename</button>
        <button class="btn ghost xs danger-text" data-action="delete-file" data-path="${esc(entry.path)}">Delete</button>
      </div>
    </div>`;
  }).join("");
}

async function loadFiles(relPath) {
  state.filesCwd = relPath || "";
  renderFileBreadcrumbs(state.filesCwd);
  const sid = state.currentServerId;
  try {
    const data = await api(`/api/servers/${encodeURIComponent(sid)}/files?path=${encodeURIComponent(state.filesCwd)}`);
    if (state.currentServerId !== sid) return;
    state.filesEntries = data.entries || [];
    renderFilesTable();
  } catch (err) { toast(err.message, "err"); }
}

async function openFileEditor(relPath) {
  try {
    const r = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/files/content?path=${encodeURIComponent(relPath)}`);
    state.editingFilePath = relPath;
    $("file-modal-title").textContent = relPath;
    $("file-modal-editor").value = r.content;
    $("file-modal").classList.remove("hidden");
    $("file-modal-editor").focus();
  } catch (e) { toast(e.message, "err"); }
}

async function saveEditingFile() {
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/files/content`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: state.editingFilePath, content: $("file-modal-editor").value }),
    });
    toast(`Saved ${state.editingFilePath}`);
    loadFiles(state.filesCwd);
  } catch (e) { toast(e.message, "err"); }
}

async function uploadFilesToCurrentDir(fileList) {
  const fs = Array.from(fileList || []);
  for (const f of fs) {
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/files/upload?dir=${encodeURIComponent(state.filesCwd)}&filename=${encodeURIComponent(f.name)}`, {
        method: "POST", body: f,
      });
      toast(`Uploaded ${f.name}`);
    } catch (err) { toast(`${f.name}: ${err.message}`, "err"); }
  }
  loadFiles(state.filesCwd);
}

$("files-filter-input").addEventListener("input", renderFilesTable);
$("files-up-btn").addEventListener("click", () => {
  if (!state.filesCwd) return;
  const p = state.filesCwd.split("/").filter(Boolean);
  p.pop();
  loadFiles(p.join("/"));
});
$("files-newfile-btn").addEventListener("click", async () => {
  const n = prompt("New file name (e.g. config.yml or ops.json):");
  if (!n?.trim()) return;
  try {
    const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/files/create`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dir: state.filesCwd, name: n.trim(), content: "" }),
    });
    toast(`Created ${res.name}`);
    await loadFiles(state.filesCwd);
    openFileEditor(res.path);
  } catch (e) { toast(e.message, "err"); }
});
$("files-mkdir-btn").addEventListener("click", async () => {
  const n = prompt("Folder name:");
  if (!n?.trim()) return;
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/files/mkdir`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dir: state.filesCwd, name: n.trim() }),
    });
    loadFiles(state.filesCwd);
  } catch (e) { toast(e.message, "err"); }
});
["close-file-modal-btn", "cancel-file-modal-btn"].forEach((id) =>
  $(id).addEventListener("click", () => $("file-modal").classList.add("hidden"))
);
$("save-file-modal-btn").addEventListener("click", async () => {
  await saveEditingFile();
  $("file-modal").classList.add("hidden");
});
$("file-modal-editor").addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();
    saveEditingFile();
  } else if (e.key === "Tab") {
    e.preventDefault();
    const el = e.target;
    const s = el.selectionStart;
    el.value = el.value.slice(0, s) + "  " + el.value.slice(el.selectionEnd);
    el.selectionStart = el.selectionEnd = s + 2;
  }
});
$("file-upload-input").addEventListener("change", (e) => {
  uploadFilesToCurrentDir(e.target.files);
  e.target.value = "";
});
$("clean-logs-btn").addEventListener("click", async () => {
  try {
    const r = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/clean-logs`, { method: "POST" });
    toast(`Removed ${r.removed_files} files (${r.freed_mb} MB freed)`);
    loadFiles(state.filesCwd);
  } catch (e) { toast(e.message, "err"); }
});

const filesDropArea = $("files-drop-area");
filesDropArea.addEventListener("dragover", (e) => { e.preventDefault(); filesDropArea.classList.add("drop-active"); });
filesDropArea.addEventListener("dragleave", () => filesDropArea.classList.remove("drop-active"));
filesDropArea.addEventListener("drop", (e) => {
  e.preventDefault();
  filesDropArea.classList.remove("drop-active");
  if (e.dataTransfer.files?.length) uploadFilesToCurrentDir(e.dataTransfer.files);
});

// ---- AI Helper Tab (Per-Server History + Safe Markdown + Multi-Turn) ----
function getServerAiMessages(sid) {
  if (!state.aiChats[sid]) state.aiChats[sid] = [];
  return state.aiChats[sid];
}

function renderAiChatLog() {
  const sid = state.currentServerId;
  const curSrv = state.servers.find((s) => s.id === sid);
  const isPal = curSrv?.software === "palworld";
  const box = $("ai-chat-log");
  const msgs = getServerAiMessages(sid);
  box.innerHTML = "";
  if (!msgs.length) {
    box.innerHTML = `<p class="muted sm-text" style="margin:auto">Click <strong>Diagnose Logs &amp; Crashes</strong> or ask a question below. Suggestions with ${isPal ? "Palworld REST commands" : "server commands"} include 1-click Run buttons.</p>`;
    return;
  }
  for (const m of msgs) {
    const div = document.createElement("div");
    div.className = `ai-msg ${m.who}`;
    if (m.who === "user") {
      div.textContent = m.text;
    } else {
      const provHtml = m.provider ? `<div class="ai-provider-tag">${esc(m.provider)}</div>` : "";
      div.innerHTML = provHtml + renderSafeMarkdown(m.text);
      if (m.cmds && m.cmds.length) {
        const row = document.createElement("div");
        row.className = "row-gap";
        row.style.marginTop = "10px";
        m.cmds.forEach((c) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "btn primary xs";
          b.dataset.action = "run-shortcut";
          b.dataset.cmd = c;
          b.textContent = isPal ? `Run: ${c}` : `Run: /${c}`;
          row.appendChild(b);
        });
        div.appendChild(row);
      }
    }
    box.appendChild(div);
  }
  box.scrollTop = box.scrollHeight;
}

function renderAiQuickChips(isPal) {
  const row = $("ai-quick-chips-row");
  if (!row) return;
  const chips = isPal
    ? [
        ["Why did my server crash or show errors?", "Diagnose errors"],
        ["How can I optimize FPS and RAM on Palworld?", "Optimize FPS / RAM"],
        ["How do I adjust egg hatching, XP, and PalWorldSettings?", "Egg hatching & rates"],
        ["Show useful Palworld REST console commands", "Palworld REST commands"],
      ]
    : [
        ["Why did my server crash or show errors?", "Diagnose errors"],
        ["How can I optimize TPS and reduce lag on this server?", "Optimize TPS / lag"],
        ["What Java version and JVM flags should I use for this server?", "JVM & Java advice"],
        ["Show useful admin gamerule and whitelist commands", "Useful commands"],
      ];
  row.innerHTML = chips
    .map(([prompt, lbl]) => `<button type="button" class="chip ai-quick-chip" data-prompt="${esc(prompt)}">${esc(lbl)}</button>`)
    .join("");
}

function initAiTab() {
  const curSrv = state.servers.find((s) => s.id === state.currentServerId);
  const isPal = curSrv?.software === "palworld";
  const prov = state.stats?.ai_provider || "builtin";
  $("ai-provider-label").textContent = prov === "builtin"
    ? isPal
      ? "Provider: Built-in Offline Diagnostics (scans Pal/Saved logs & PalWorldSettings.ini — or connect Gemini / OpenAI / OpenRouter / Ollama in Settings)"
      : "Provider: Built-in Offline Diagnostics (scans console & crash reports — or connect Gemini / OpenAI / OpenRouter / Ollama in Settings)"
    : `Provider: ${prov}`;
  if ($("ai-prompt-input")) {
    $("ai-prompt-input").placeholder = isPal
      ? "Ask about Palworld crashes, egg hatching, PalWorldSettings.ini, FPS/RAM, UDP 8211, or REST commands..."
      : "Ask about errors, lag, commands, Java, or mod issues...";
  }
  renderAiQuickChips(isPal);
  renderAiChatLog();
}

function pushAiMessage(sid, who, text, cmds = [], provider = "") {
  if (!sid) return;
  const msgs = getServerAiMessages(sid);
  msgs.push({ who, text, cmds, provider });
  if (msgs.length > 30) msgs.shift();
  if (state.currentServerId === sid) renderAiChatLog();
}

async function sendAiPrompt(promptText) {
  const clean = promptText.trim();
  if (!clean) return;
  const sid = state.currentServerId;
  const histPayload = getServerAiMessages(sid)
    .slice(-6)
    .map((m) => ({ role: m.who === "user" ? "user" : "assistant", content: m.text }));
  pushAiMessage(sid, "user", clean);
  const btn = $("ai-send-btn");
  btn.disabled = true;
  try {
    const res = await api(`/api/servers/${encodeURIComponent(sid)}/ai/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt: clean, history: histPayload }),
    });
    pushAiMessage(sid, "bot", res.reply, res.suggested_commands || [], res.provider || "");
  } catch (err) {
    pushAiMessage(sid, "bot", `Error: ${err.message}`, [], "error");
  } finally {
    btn.disabled = false;
  }
}

$("ai-diagnose-btn").addEventListener("click", async () => {
  const sid = state.currentServerId;
  if (!sid) return;
  try {
    const res = await api(`/api/servers/${encodeURIComponent(sid)}/ai/diagnose`, { method: "POST" });
    pushAiMessage(sid, "bot", res.reply, res.suggested_commands || [], "Offline Crash & Log Diagnostics");
  } catch (err) { toast(err.message, "err"); }
});
$("ai-clear-btn").addEventListener("click", () => {
  state.aiChats[state.currentServerId] = [];
  renderAiChatLog();
});
$("ai-quick-chips-row")?.addEventListener("click", (e) => {
  const chip = e.target.closest(".ai-quick-chip");
  if (chip) sendAiPrompt(chip.dataset.prompt || "");
});
$("ai-chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("ai-prompt-input");
  const txt = input.value.trim();
  if (!txt) return;
  input.value = "";
  await sendAiPrompt(txt);
});

// ---- Server Settings Tab (with Executable Switcher, JVM Presets & In-Place Software Upgrade) ----
async function scanServerExecutables(sid) {
  const picker = $("cfg-exec-picker");
  if (!picker || !sid) return;
  const srv = state.servers.find((s) => s.id === sid);
  const curMode = srv?.launch_mode || $("cfg-launch-mode")?.value || "jar";
  const curTarget = srv?.launch_target || $("cfg-launch-target")?.value || "";
  picker.innerHTML = `<option value="">Scanning server folder...</option>`;
  try {
    const found = [];
    const seen = new Set();
    const pushItem = (mode, target) => {
      const k = `${mode}|${target}`;
      if (!target || seen.has(k)) return;
      seen.add(k);
      found.push({ mode, target });
    };

    const rootData = await api(`/api/servers/${encodeURIComponent(sid)}/files?path=`);
    const rootEntries = rootData.entries || [];
    for (const e of rootEntries) {
      if (e.is_dir) continue;
      const lm = inferLaunchModeForFile(e.path);
      if (lm) pushItem(lm, e.path);
    }

    if (rootEntries.some((e) => e.is_dir && e.name === "libraries")) {
      for (const baseDir of ["libraries/net/neoforged/neoforge", "libraries/net/minecraftforge/forge"]) {
        try {
          const versionsDir = await api(`/api/servers/${encodeURIComponent(sid)}/files?path=${encodeURIComponent(baseDir)}`);
          for (const vd of (versionsDir.entries || []).filter((x) => x.is_dir).slice(0, 8)) {
            const sub = await api(`/api/servers/${encodeURIComponent(sid)}/files?path=${encodeURIComponent(vd.path)}`).catch(() => null);
            for (const f of (sub?.entries || [])) {
              if (!f.is_dir && (f.name === "unix_args.txt" || f.name === "win_args.txt")) {
                pushItem("args_file", f.path);
              }
            }
          }
        } catch {}
      }
    }

    if (curTarget) pushItem(curMode, curTarget);

    if (!found.length) {
      picker.innerHTML = `<option value="">No launchables found — enter path manually below</option>`;
      return;
    }
    picker.innerHTML = `<option value="">— Pick detected executable to populate target —</option>` +
      found.map((it) => {
        const sel = it.mode === curMode && it.target === curTarget ? " selected" : "";
        const lbl = `[${it.mode}] ${it.target}${it.target === curTarget && it.mode === curMode ? " (Current)" : ""}`;
        return `<option value="${esc(`${it.mode}:::${it.target}`)}"${sel}>${esc(lbl)}</option>`;
      }).join("");
  } catch (err) {
    picker.innerHTML = `<option value="">Scan unavailable (${esc(err.message)})</option>`;
  }
}

function loadServerSettingsTab() {
  const srv = state.servers.find((s) => s.id === state.currentServerId);
  if (!srv) return;
  const isPal = srv.software === "palworld";
  $("cfg-name").value = srv.name;
  $("cfg-port").value = srv.port;
  $("cfg-ram").value = srv.memory_mb;
  $("cfg-ram-label").textContent = `${srv.memory_mb} MB (${(srv.memory_mb / 1024).toFixed(1)} GB)`;
  $("cfg-java").value = String(srv.java_major);
  $("cfg-launch-mode").value = srv.launch_mode || "jar";
  $("cfg-launch-target").value = srv.launch_target || "server.jar";
  const caps = gameCaps(srv);
  const meta = gameMeta(srv);
  if ($("srv-settings-title")) $("srv-settings-title").textContent = isPal ? "Startup, RAM & Launch Settings" : "Startup, RAM & Java Settings";
  if ($("cfg-port-label")) $("cfg-port-label").textContent = `${meta?.port_protocol || (isPal ? "UDP" : "TCP")} Game Port`;
  $("cfg-java-wrap")?.classList.toggle("hidden", isPal || (meta && meta.runtime_type !== "java"));
  $("palworld-update-card")?.classList.toggle("hidden", !caps.supports_updates);
  if ($("game-update-title")) $("game-update-title").textContent = `${meta?.name || srv.software} Updates`;
  if ($("game-update-desc")) {
    $("game-update-desc").textContent = `Check for new ${meta?.name || srv.software} server releases and manually install updates when stopped.`;
  }
  $("srv-reinstall-card")?.classList.toggle("hidden", isPal);
  $("srv-modpack-card")?.classList.toggle("hidden", !caps.supports_modpack_updater);
  $("srv-icon-card")?.classList.toggle("hidden", !caps.supports_motd);
  if ($("cfg-cpu-quota")) $("cfg-cpu-quota").value = String(srv.cpu_quota_pct || 0);
  if ($("cfg-mem-limit")) $("cfg-mem-limit").value = String(srv.mem_limit_mb || 0);
  if ($("cfg-cgroups-badge")) {
    $("cfg-cgroups-badge").textContent = state.cgroupsAvailable ? "Active (systemd cgroups v2)" : "Unavailable on host";
    $("cfg-cgroups-badge").className = `badge ${state.cgroupsAvailable ? "online" : "neutral"}`;
  }
  if (isPal && $("pal-upd-status-box")) {
    $("pal-upd-status-box").innerHTML = `<div class="muted sm-text">Click <strong>Check for Updates</strong> to compare your installed build/manifest with Steam (Auto-update is OFF).</div>`;
    if ($("pal-request-upd-btn")) $("pal-request-upd-btn").className = "btn warn";
  }
  if ($("cfg-jvm-preset-label")) $("cfg-jvm-preset-label").textContent = isPal ? "Launch Flags Preset" : "JVM Flag Preset";
  if ($("cfg-jvm-args-label")) $("cfg-jvm-args-label").textContent = isPal ? "Extra Launch Arguments" : "Extra JVM Arguments";
  if ($("cfg-jvm-args")) {
    $("cfg-jvm-args").placeholder = isPal
      ? "-useperfthreads -NoAsyncLoadingThread -UseMultithreadForDS"
      : "-XX:+UseZGC -XX:+ZGenerational";
  }
  const presetSel = $("cfg-jvm-preset");
  if (presetSel) {
    presetSel.innerHTML = isPal
      ? `<option value="">— Apply a preset —</option>
         <option value="multithread">Multi-Thread UE5 (Recommended)</option>
         <option value="publiclobby">Public Community Lobby + Multi-Thread</option>
         <option value="basic">Minimal (-NoAsyncLoadingThread)</option>
         <option value="standard">Clean Default (No Extra Flags)</option>`
      : `<option value="">— Apply a preset —</option>
         <option value="standard">Default G1GC (Clean)</option>
         <option value="aikar">Aikar's Flags (Paper / Purpur / Modpacks)</option>
         <option value="zgc">Generational ZGC (Java 21+ Low Pause)</option>`;
    presetSel.value = "";
  }
  if ($("reinst-title")) {
    $("reinst-title").textContent = isPal
      ? "Update Palworld Build / Repair Steam Files"
      : "Change Software / Upgrade Version / Repair Install";
  }
  if ($("reinst-desc")) {
    $("reinst-desc").textContent = isPal
      ? "Syncs the latest Palworld Dedicated Server build via DepotDownloader while keeping Pal/Saved worlds and PalWorldSettings.ini intact. Stop the server first."
      : "Updates the server JAR or loader in-place while keeping your world, configs, and mods/plugins intact. Stop the server first.";
  }
  if ($("reinst-version-label")) $("reinst-version-label").textContent = isPal ? "Build Channel" : "Minecraft Version";
  if ($("reset-world-btn")) $("reset-world-btn").textContent = isPal ? "Reset World Save" : "Reset World Folder";
  $("cfg-jvm-args").value = srv.jvm_args || "";
  $("cfg-idle-stop").value = String(srv.idle_stop_minutes || 0);
  $("cfg-restart-hours").value = String(srv.restart_interval_hours || 0);
  $("cfg-auto-restart").checked = Boolean(srv.auto_restart);
  $("cfg-auto-start").checked = Boolean(srv.auto_start);
  scanServerExecutables(srv.id);

  const validSw = ["paper", "purpur", "velocity", "fabric", "neoforge", "forge", "vanilla", "bedrock", "palworld"];
  const initSw = validSw.includes(srv.software) ? srv.software : "paper";
  $("reinst-software").value = initSw;
  loadMcVersions(initSw, "reinst-version", "reinst-java-hint", srv.mc_version);

  const img = $("srv-icon-preview");
  if (srv.has_icon) {
    img.src = `/api/servers/${encodeURIComponent(srv.id)}/icon?t=${Date.now()}`;
    img.classList.remove("hidden");
  } else {
    img.classList.add("hidden");
  }

  $("clone-name").value = `${srv.name} Copy`.slice(0, 48);
  prefillNextPort("clone-port", srv.software);
  const cliBin = state.channel === "beta" ? "sanourah-beta" : "sanourah";
  $("srv-cli-cmd").textContent = `${cliBin} restart "${srv.id}"`;

  const tok = srv.action_token || "";
  const origin = location.origin;
  $("srv-hook-urls").innerHTML = ["start", "stop", "restart", "backup", "status"].map((act) => {
    const hookUrl = `${origin}/api/hooks/${encodeURIComponent(srv.id)}/${act}?token=${encodeURIComponent(tok)}`;
    return `<div class="list-item">
      <div style="min-width:0;overflow:hidden"><strong style="text-transform:uppercase">${act}</strong> &nbsp;<code style="word-break:break-all">${esc(hookUrl)}</code></div>
      <button type="button" class="btn ghost xs" data-action="copy-text" data-text="${esc(hookUrl)}" data-msg="Copied ${act} webhook">Copy</button>
    </div>`;
  }).join("");
  loadModpackUpdater(srv);
}

$("scan-exec-btn")?.addEventListener("click", () => {
  if (state.currentServerId) scanServerExecutables(state.currentServerId);
});

$("cfg-exec-picker")?.addEventListener("change", (e) => {
  const raw = e.target.value;
  if (!raw || !raw.includes(":::")) return;
  const idx = raw.indexOf(":::");
  const mode = raw.slice(0, idx);
  const target = raw.slice(idx + 3);
  if (mode) $("cfg-launch-mode").value = mode;
  if (target) $("cfg-launch-target").value = target;
  toast(`Selected [${mode}] ${target} — click Save Configuration to apply`);
});

function loadModpackUpdater(srv) {
  if (!srv || !$("mp-link-source")) return;
  $("mp-link-source").value = srv.pack_source || "modrinth";
  $("mp-link-id").value = srv.pack_id || "";
  $("mp-upd-controls").classList.add("hidden");
  $("mp-upd-version").innerHTML = "";
  if (srv.pack_source && srv.pack_id) {
    const inst = srv.pack_version_name ? ` (installed: ${srv.pack_version_name})` : "";
    $("mp-upd-status").textContent = `Linked to ${srv.pack_source}:${srv.pack_id}${inst}. Click Check Updates to view versions.`;
  } else {
    $("mp-upd-status").textContent = "Update an imported Modrinth or CurseForge modpack safely without losing your worlds or player data.";
  }
}

async function checkModpackUpdatesForCurrent() {
  const sid = state.currentServerId;
  const btn = $("mp-upd-check-btn");
  if (!sid || !btn) return;
  btn.disabled = true;
  btn.textContent = "Checking...";
  try {
    const res = await api(`/api/servers/${encodeURIComponent(sid)}/modpack/updates`);
    const vers = res.versions || [];
    $("mp-upd-version").innerHTML = vers.map((v) =>
      `<option value="${esc(v.id)}">${esc(v.name)}${v.id === res.current_version_id ? " (Installed)" : ""}</option>`
    ).join("");
    $("mp-upd-controls").classList.toggle("hidden", !(res.linked && vers.length));
    if (!res.linked) {
      $("mp-upd-status").textContent = "Not linked yet. Enter a Modrinth or CurseForge project ID below first.";
    } else if (res.update_available) {
      $("mp-upd-status").textContent = `Update available: ${res.latest_version_name} (current: ${res.current_version_name || "unknown"})`;
    } else {
      $("mp-upd-status").textContent = `Up to date (${res.current_version_name || res.latest_version_name || "latest"})`;
    }
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Check Updates";
  }
}

$("mp-upd-check-btn").addEventListener("click", checkModpackUpdatesForCurrent);
$("mp-link-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const sid = state.currentServerId;
  if (!sid) return;
  const btn = $("mp-link-btn");
  btn.disabled = true;
  try {
    const res = await api(`/api/servers/${encodeURIComponent(sid)}/modpack/link`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        pack_source: $("mp-link-source").value,
        pack_id: $("mp-link-id").value.trim(),
      }),
    });
    toast("Modpack linked to server");
    await refreshAll();
    if (res.server) loadModpackUpdater(res.server);
    await checkModpackUpdatesForCurrent();
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
});
$("mp-upd-run-btn").addEventListener("click", async () => {
  const sid = state.currentServerId;
  const verSel = $("mp-upd-version");
  if (!sid || !verSel?.value) return;
  const label = verSel.options[verSel.selectedIndex]?.textContent || verSel.value;
  if (!confirm(`Update modpack to ${label}? Stop the server first. Your worlds, player files, and server.properties are preserved and a pre-update snapshot is saved automatically.`)) return;
  const btn = $("mp-upd-run-btn");
  btn.disabled = true;
  btn.textContent = "Updating...";
  try {
    await api(`/api/servers/${encodeURIComponent(sid)}/modpack/update`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        version_id: verSel.value,
        preserve_configs: $("mp-upd-preserve-cfg").checked,
      }),
    });
    toast("Modpack update started — check Console for progress");
    await refreshAll();
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Update Modpack";
  }
});

$("cfg-jvm-preset").addEventListener("change", (e) => {
  const val = e.target.value;
  const srv = state.servers.find((s) => s.id === state.currentServerId);
  const isPal = srv?.software === "palworld";
  const presets = isPal ? PALWORLD_LAUNCH_PRESETS : JVM_PRESETS;
  if (val in presets) {
    $("cfg-jvm-args").value = presets[val];
    toast(`Applied ${val} ${isPal ? "Palworld launch" : "JVM"} preset — click Save Configuration to keep`);
  }
});

$("pal-check-upd-btn")?.addEventListener("click", async () => {
  const sid = state.currentServerId;
  const btn = $("pal-check-upd-btn");
  const box = $("pal-upd-status-box");
  if (!sid || !btn || !box) return;
  btn.disabled = true;
  btn.textContent = "Checking Updates...";
  try {
    const res = await api(`/api/servers/${encodeURIComponent(sid)}/game-update/check`);
    const badgeCls = res.update_available === true ? "starting" : (res.update_available === false ? "online" : "neutral");
    const statusLbl = res.update_available === true
      ? "Update Available"
      : (res.update_available === false ? "Up to Date" : "Status Unknown");
    const instTxt = res.installed_version || res.installed_buildid || res.installed_manifest || "unknown";
    const latTxt = res.latest_version || res.latest_buildid || res.latest_manifest || "?";
    box.innerHTML = `
      <div style="min-width:0">
        <div class="row-gap" style="margin-bottom:4px">
          <span class="badge ${badgeCls}">${esc(statusLbl)}</span>
          ${res.message ? `<span class="muted sm-text">${esc(res.message)}</span>` : ""}
        </div>
        <div class="muted sm-text">
          Installed: <code>${esc(instTxt)}</code> &nbsp;&rarr;&nbsp; Latest: <code>${esc(latTxt)}</code>
        </div>
      </div>`;
    if ($("pal-request-upd-btn")) {
      $("pal-request-upd-btn").className = res.update_available === true ? "btn primary" : "btn warn";
    }
    toast(res.update_available === true ? "Server update available!" : (res.update_available === false ? "Server is up to date" : "Update check complete"));
  } catch (err) { toast(err.message, "err"); }
  finally { btn.disabled = false; btn.textContent = "Check for Updates"; }
});

$("pal-request-upd-btn")?.addEventListener("click", async () => {
  const sid = state.currentServerId;
  const btn = $("pal-request-upd-btn");
  if (!sid || !btn) return;
  if (!confirm("Install latest server update? Stop the server first. World saves and configs are preserved.")) return;
  btn.disabled = true;
  try {
    await api(`/api/servers/${encodeURIComponent(sid)}/game-update/apply`, { method: "POST" });
    toast("Update requested — watch Console for live progress");
    await refreshAll();
    selectTab("console");
  } catch (err) { toast(err.message, "err"); }
  finally { btn.disabled = false; }
});

$("hytale-auth-btn")?.addEventListener("click", async () => {
  const sid = state.currentServerId;
  if (!sid) return;
  try {
    await api(`/api/servers/${encodeURIComponent(sid)}/command`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ command: "/auth login device" }),
    });
    toast("Sent /auth login device — check Console for OAuth2 URL & code");
  } catch (err) { toast(err.message, "err"); }
});

$("srv-save-template-btn")?.addEventListener("click", async () => {
  const sid = state.currentServerId;
  if (!sid) return;
  const srv = state.servers.find((s) => s.id === sid);
  const name = prompt("Template name:", srv ? `${srv.name} Template` : "My Template");
  if (!name || !name.trim()) return;
  try {
    await api(`/api/servers/${encodeURIComponent(sid)}/save-template`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: name.trim() }),
    });
    await loadTemplates();
    toast(`Saved template '${name.trim()}'`);
  } catch (err) { toast(err.message, "err"); }
});

$("reinst-software").addEventListener("change", () => {
  loadMcVersions($("reinst-software").value, "reinst-version", "reinst-java-hint");
});
$("reinst-version").addEventListener("change", () => {
  updateJavaHint($("reinst-version").value, "reinst-java-hint", $("reinst-software").value);
});
$("srv-reinstall-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const sw = $("reinst-software").value;
  const ver = $("reinst-version").value;
  if (!confirm(`Install/switch server build to ${sw.toUpperCase()} ${ver}? Your world and configs are preserved.`)) return;
  const btn = $("reinst-submit-btn");
  btn.disabled = true;
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/reinstall`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ software: sw, mc_version: ver }),
    });
    toast(`Updating to ${sw} ${ver}...`);
    await refreshAll();
    selectTab("console");
  } catch (err) { toast(err.message, "err"); }
  finally { btn.disabled = false; }
});

$("detect-launch-btn").addEventListener("click", async () => {
  try {
    const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/detect-launch`, { method: "POST" });
    toast(`Detected: ${res.server.launch_mode} -> ${res.server.launch_target}`);
    await refreshAll();
    loadServerSettingsTab();
  } catch (err) { toast(err.message, "err"); }
});

$("srv-config-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/config`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("cfg-name").value.trim(), port: parseInt($("cfg-port").value, 10),
        memory_mb: parseInt($("cfg-ram").value, 10), java_major: parseInt($("cfg-java").value, 10),
        launch_mode: $("cfg-launch-mode").value, launch_target: $("cfg-launch-target").value.trim(),
        jvm_args: $("cfg-jvm-args").value.trim(),
        idle_stop_minutes: parseInt($("cfg-idle-stop").value || "0", 10),
        restart_interval_hours: parseInt($("cfg-restart-hours").value || "0", 10),
        cpu_quota_pct: parseInt($("cfg-cpu-quota")?.value || "0", 10),
        mem_limit_mb: parseInt($("cfg-mem-limit")?.value || "0", 10),
        auto_restart: $("cfg-auto-restart").checked,
        auto_start: $("cfg-auto-start").checked,
      }),
    });
    toast("Configuration saved");
    await refreshAll();
    loadServerSettingsTab();
  } catch (err) { toast(err.message, "err"); }
});

$("srv-icon-input").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  try {
    const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/icon`, { method: "POST", body: file });
    toast(res.warning ? `Updated icon (${res.warning})` : "Updated server-icon.png");
    await refreshAll();
    loadServerSettingsTab();
  } catch (err) { toast(err.message, "err"); }
});

$("clone-server-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("clone-srv-btn");
  btn.disabled = true; btn.textContent = "Cloning...";
  try {
    const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/clone`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: $("clone-name").value.trim(), port: parseInt($("clone-port").value, 10) }),
    });
    toast(`Cloned -> ${res.server.name}`);
    await refreshAll();
    openServer(res.server.id);
  } catch (err) { toast(err.message, "err"); }
  finally { btn.disabled = false; btn.textContent = "Clone Stopped Server"; }
});

$("reset-world-btn").addEventListener("click", async () => {
  const srv = state.servers.find((s) => s.id === state.currentServerId);
  const isPal = srv?.software === "palworld";
  const msg = isPal
    ? "Reset Palworld world save (Pal/Saved/SaveGames/0)? Stop server and create a backup first if needed!"
    : "Reset world folder (world, nether, end)? Stop server and create a backup first if needed!";
  if (!confirm(msg)) return;
  try {
    const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/worlds/reset`, { method: "POST" });
    toast(`Reset save folders: ${(res.removed || []).join(", ") || "clean"}`);
    await refreshAll();
  } catch (err) { toast(err.message, "err"); }
});

$("regen-token-btn").addEventListener("click", async () => {
  if (!confirm("Regenerate external webhook token? Old webhook URLs will stop working.")) return;
  try {
    await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/regenerate-token`, { method: "POST" });
    toast("Regenerated secret token");
    await refreshAll();
    loadServerSettingsTab();
  } catch (err) { toast(err.message, "err"); }
});

// ---- Public Access (Multi-Port bore.pub + Auto-Installer + ZeroTier + playit.gg) ----
function renderTunnelStatus(tun, bore, net) {
  const picker = $("bore-server-pick");
  if (picker) {
    const curVal = picker.value;
    picker.innerHTML = `<option value="">Pick server port...</option>` +
      state.servers.map((s) => `<option value="${s.port}">${esc(s.name)} (:${s.port})</option>`).join("");
    if (curVal) picker.value = curVal;
  }

  if (bore) {
    const tunnels = bore.tunnels || [];
    $("bore-install-btn").classList.toggle("hidden", Boolean(bore.binary_ready));
    $("bore-state").textContent = tunnels.length ? `${tunnels.length} Active` : (bore.binary_ready ? "Stopped" : "Binary Not Installed");
    $("bore-addr").textContent = tunnels.length ? tunnels.map((t) => t.address || `:${t.port}`).join(", ") : "--";
    $("bore-stop-btn").disabled = !tunnels.length;
    $("bore-tunnels-list").innerHTML = tunnels.map((t) => `
      <div class="list-item">
        <div>
          <code>127.0.0.1:${t.port}</code> &rarr; <strong>${esc(t.address || "connecting...")}</strong>
          <span class="muted sm-text">&bull; uptime ${formatDuration(t.uptime_sec)}</span>
        </div>
        <div class="row-gap">
          ${t.address ? `<button type="button" class="btn ghost xs" data-action="copy-text" data-text="${esc(t.address)}" data-msg="Copied bore.pub address">Copy</button>` : ""}
          <button type="button" class="btn danger xs" data-action="stop-bore" data-port="${t.port}">Stop :${t.port}</button>
        </div>
      </div>`).join("");
  }
  if (net?.zerotier) {
    const zt = net.zerotier;
    const zb = $("zt-status-badge");
    zb.textContent = zt.active ? "Active" : (zt.installed ? "Inactive" : "Not Installed");
    zb.className = `badge ${zt.active ? "online" : "offline"}`;
    $("zt-ips-list").innerHTML = zt.ips?.length
      ? "Joined ZeroTier IPs: " + zt.ips.map((x) => `<code>${esc(x.ip)}</code> (${esc(x.iface)})`).join(", ")
      : "No ZeroTier network joined yet.";
  }
  if (!tun) return;
  if ($("tun-auto-restore-chk") && typeof tun.auto_restore === "boolean") {
    $("tun-auto-restore-chk").checked = tun.auto_restore;
  }
  $("tun-state").textContent = tun.running ? "Running" : "Stopped";
  $("tun-phase").textContent = tun.phase || "stopped";
  $("tun-linked").textContent = tun.secret_configured ? "Yes" : "No";
  $("tun-uptime").textContent = formatDuration(tun.uptime_sec);
  $("tunnel-start-btn").disabled = tun.running;
  $("tunnel-stop-btn").disabled = !tun.running;
  const safeClaim = safeHttpUrl(tun.claim_url);
  if (safeClaim) { $("tun-claim-link").href = safeClaim; $("tun-claim-card").classList.remove("hidden"); }
  else { $("tun-claim-card").classList.add("hidden"); }
  if (document.activeElement !== $("tun-address-input")) $("tun-address-input").value = tun.public_address || "";
}

$("tun-auto-restore-chk").addEventListener("change", async (e) => {
  const chk = e.target;
  try {
    const res = await api("/api/tunnel/autostart", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: chk.checked }),
    });
    toast(`Tunnel auto-restore ${res.auto_restore ? "enabled" : "disabled"}`);
  } catch (err) {
    chk.checked = !chk.checked;
    toast(err.message, "err");
  }
});

$("bore-server-pick").addEventListener("change", (e) => {
  if (e.target.value) $("bore-port-input").value = e.target.value;
});
$("bore-install-btn").addEventListener("click", async () => {
  const btn = $("bore-install-btn");
  btn.disabled = true; btn.textContent = "Downloading bore...";
  try {
    const res = await api("/api/tunnel/bore/install", { method: "POST" });
    renderTunnelStatus(null, res.bore, null);
    toast("bore binary installed and ready!");
    await refreshAll();
  } catch (err) { toast(err.message, "err"); }
  finally { btn.disabled = false; btn.textContent = "Install bore Binary"; }
});

async function loadTunnelLogs() {
  const box = $("tun-console");
  if (!box) return;
  try {
    const data = await api(`/api/tunnel/logs?source=${encodeURIComponent(state.tunLogSource)}`);
    box.innerHTML = "";
    const frag = document.createDocumentFragment();
    for (const line of (data.logs || [])) frag.appendChild(makeConsoleDiv(line));
    box.appendChild(frag);
    box.scrollTop = box.scrollHeight;
  } catch {}
}

function setTunnelLogSource(src) {
  state.tunLogSource = src;
  ["all", "bore", "zerotier", "playit"].forEach((s) => $(`tun-src-${s}`).classList.toggle("active", s === src));
  loadTunnelLogs();
}
["all", "bore", "zerotier", "playit"].forEach((s) =>
  $(`tun-src-${s}`).addEventListener("click", () => setTunnelLogSource(s))
);
$("tun-refresh-logs-btn").addEventListener("click", loadTunnelLogs);

async function loadTunnelView() {
  try {
    const data = await api(`/api/tunnel/status?source=${encodeURIComponent(state.tunLogSource)}`);
    renderTunnelStatus(data.tunnel, data.bore, data.network);
    const box = $("tun-console");
    box.innerHTML = "";
    const frag = document.createDocumentFragment();
    for (const line of (data.logs || [])) frag.appendChild(makeConsoleDiv(line));
    box.appendChild(frag);
    box.scrollTop = box.scrollHeight;
    if (!state.tunnelES) {
      const es = new EventSource("/api/tunnel/stream");
      es.onopen = () => {
        box.innerHTML = "";
      };
      es.onmessage = (e) => {
        try {
          const p = JSON.parse(e.data);
          if (p.line === undefined) return;
          const line = p.line;
          if (
            state.tunLogSource === "all" ||
            (state.tunLogSource === "bore" && line.startsWith("[bore.pub")) ||
            (state.tunLogSource === "playit" && line.startsWith("[playit.gg]"))
          ) {
            appendConsoleLine(box, line, false);
          }
        } catch {}
      };
      state.tunnelES = es;
    }
  } catch (err) { toast(err.message, "err"); }
}

$("bore-start-btn").addEventListener("click", async () => {
  try {
    const res = await api("/api/tunnel/bore/start", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ port: parseInt($("bore-port-input").value, 10) }),
    });
    renderTunnelStatus(null, res.bore, null);
    toast("bore.pub tunnel started");
    await refreshAll();
    if (state.tunLogSource === "bore" || state.tunLogSource === "all") loadTunnelLogs();
  } catch (err) { toast(err.message, "err"); }
});
$("bore-stop-btn").addEventListener("click", async () => {
  try {
    const res = await api("/api/tunnel/bore/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    renderTunnelStatus(null, res.bore, null);
    toast("All bore.pub tunnels stopped");
    await refreshAll();
  } catch (err) { toast(err.message, "err"); }
});

$("zt-netid-input").addEventListener("input", () => {
  const id = $("zt-netid-input").value.trim() || "YOUR_NETWORK_ID";
  $("zt-cmd-preview").textContent = `sudo zerotier-cli join ${id}`;
});
$("zt-copy-cmd-btn").addEventListener("click", () => copyToClipboard($("zt-cmd-preview").textContent, "Copied ZeroTier join command"));

$("tunnel-start-btn").addEventListener("click", async () => { try { const r = await api("/api/tunnel/start", { method: "POST" }); renderTunnelStatus(r.tunnel); toast("playit.gg started"); setTimeout(refreshAll, 1500); } catch (e) { toast(e.message, "err"); } });
$("tunnel-stop-btn").addEventListener("click", async () => { try { const r = await api("/api/tunnel/stop", { method: "POST" }); renderTunnelStatus(r.tunnel); toast("playit.gg stopped"); } catch (e) { toast(e.message, "err"); } });
$("tunnel-reset-btn").addEventListener("click", async () => { if (confirm("Reset playit.gg claim?")) try { const r = await api("/api/tunnel/reset", { method: "POST" }); renderTunnelStatus(r.tunnel); toast("Reset claim"); } catch (e) { toast(e.message, "err"); } });
$("tun-copy-claim-btn").addEventListener("click", () => copyToClipboard($("tun-claim-link").href, "Copied claim link"));
$("tun-address-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/tunnel/address", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ address: $("tun-address-input").value.trim() }) });
    toast("Saved public address");
    await refreshAll();
  } catch (err) { toast(err.message, "err"); }
});

// ---- Storage & Java ----
const JAVA_MC_LABELS = {
  8: "MC 1.7.10 – 1.16.5",
  17: "MC 1.18 – 1.20.4",
  21: "MC 1.20.5 – 1.21.x / Velocity",
  25: "ATM 11 / MC 26.x+",
};

function renderStorageView() {
  const s = state.stats; if (!s) return;
  const st = s.storage;
  $("st-disk-summary").textContent = `${st.disk.used_gb} GB used of ${st.disk.total_gb} GB (${st.disk.free_gb} GB free)`;
  $("st-disk-percent").textContent = `${st.disk.percent}%`;
  const bar = $("st-disk-bar"); bar.style.width = `${Math.min(100, st.disk.percent)}%`;
  bar.className = "progress-fill" + (st.disk.critical ? " danger" : st.disk.low_warning ? " warn" : "");
  const rows = [
    [`${state.panelName || "Sanourah"} + Tunnels`, `${(st.panel_code_mb + st.bin_mb + st.data_mb).toFixed(1)} MB`],
    ["Portable Java Runtimes", `${st.java_mb} MB`],
    ["Server Backups", `${st.backups_mb || 0} MB`],
    ...st.servers.map((srv) => [`Server: ${srv.name}`, `${srv.size_mb} MB`]),
  ];
  $("storage-breakdown-list").innerHTML = rows.map(([k, v]) => `<div class="list-item"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join("");
  $("java-cards-grid").innerHTML = (s.javas || []).map((j) => `
    <div class="java-card">
      <div class="card-head" style="margin-bottom:0"><strong>Java ${j.major}</strong><span class="badge ${j.installed ? "online" : "offline"}">${j.installed ? "Installed" : "Not Installed"}</span></div>
      <div class="muted sm-text" style="font-weight:600">${esc(JAVA_MC_LABELS[j.major] || `Java ${j.major}`)}</div>
      <div class="muted sm-text">${j.installed ? `${j.size_mb} MB &bull; ${esc(j.version_str)}` : "Downloads on demand"}</div>
      <div>${j.installed ? `<button class="btn ghost sm danger-text" data-action="remove-java" data-major="${j.major}">Remove</button>` : `<button class="btn primary sm" data-action="install-java" data-major="${j.major}">Install JRE ${j.major}</button>`}</div>
    </div>`).join("");
}
$("refresh-storage-btn").addEventListener("click", refreshAll);

// ---- Users & Roles (RBAC — Safe Map Lookup + Password Reset + Role Toggle) ----
async function loadUsersView() {
  try {
    const data = await api("/api/users");
    const users = data.users || [];
    const roles = data.roles || [];
    state._usersMap = Object.fromEntries(users.map((u) => [u.username, u]));
    state._rolesMap = Object.fromEntries(roles.map((r) => [String(r.id), r]));
    state._allRoles = roles;

    $("users-list").innerHTML = users.map((u) => {
      const roleBadges = (u.custom_roles || []).map((r) => `<span class="badge neutral">${esc(r.name)}</span>`).join(" ");
      const isSelf = u.username === state.user;
      return `<div class="list-item">
        <div>
          <div class="addon-title">${esc(u.username)} <span class="badge ${u.role === "admin" ? "online" : "offline"}">${esc(u.role)}</span> ${u.totp_enabled ? `<span class="badge online">2FA</span>` : ""} ${roleBadges}</div>
          <div class="muted sm-text">${u.role === "admin" ? "Full access to all servers" : `Direct server grants: ${Object.keys(u.permissions || {}).length}`}</div>
        </div>
        <div class="row-gap">
          ${u.role !== "admin" ? `<button class="btn ghost xs" data-action="edit-user-perms" data-user="${esc(u.username)}">Access / Roles</button>` : ""}
          ${!isSelf ? `<button class="btn ghost xs" data-action="toggle-user-role" data-user="${esc(u.username)}" data-next-role="${u.role === "admin" ? "user" : "admin"}">${u.role === "admin" ? "Demote" : "Make Admin"}</button>` : ""}
          <button class="btn ghost xs" data-action="reset-user-pw" data-user="${esc(u.username)}">Reset PW</button>
          ${!isSelf ? `<button class="btn ghost xs danger-text" data-action="delete-user" data-user="${esc(u.username)}">Delete</button>` : ""}
        </div>
      </div>`;
    }).join("");

    $("roles-list").innerHTML = roles.length ? roles.map((r) => `
      <div class="list-item">
        <div>
          <div class="addon-title">${esc(r.name)}</div>
          <div class="muted sm-text">${esc(r.description || "Custom server role")} &bull; Servers: ${Object.keys(r.permissions || {}).length}</div>
        </div>
        <div class="row-gap">
          <button class="btn ghost xs" data-action="edit-role-perms" data-rid="${r.id}">Edit / Perms</button>
          <button class="btn ghost xs danger-text" data-action="delete-role" data-rid="${r.id}">Delete</button>
        </div>
      </div>`).join("") : `<p class="muted sm-text">No custom roles yet. Create one like "Friend Starter" to reuse across friends.</p>`;
  } catch (err) { toast(err.message, "err"); }
}

$("create-user-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/users", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: $("nu-username").value.trim(), password: $("nu-password").value, role: $("nu-role").value }),
    });
    $("create-user-form").reset();
    toast("User created");
    await loadUsersView();
  } catch (err) { toast(err.message, "err"); }
});

$("create-role-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/roles", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: $("nr-name").value.trim(), description: $("nr-desc").value.trim() }),
    });
    $("create-role-form").reset();
    toast("Role created");
    await loadUsersView();
  } catch (err) { toast(err.message, "err"); }
});

["close-admin-pw-btn", "cancel-admin-pw-btn"].forEach((id) =>
  $(id).addEventListener("click", () => $("admin-pw-modal").classList.add("hidden"))
);
$("admin-pw-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const uname = $("admin-pw-user").value;
  const newPw = $("admin-pw-new").value;
  try {
    await api(`/api/users/${encodeURIComponent(uname)}`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: newPw }),
    });
    $("admin-pw-modal").classList.add("hidden");
    $("admin-pw-form").reset();
    toast(`Password reset for '${uname}'`);
  } catch (err) { toast(err.message, "err"); }
});

function renderServerPermMatrix(currentPerms) {
  if (!state.servers.length) return `<p class="muted sm-text">Create a server first to assign per-server permissions.</p>`;
  return state.servers.map((srv) => {
    const p = (currentPerms || {})[srv.id] || {};
    return `<div class="perm-grid-row" data-sid="${esc(srv.id)}">
      <strong>${esc(srv.name)}</strong>
      <label class="check-row" style="margin:0"><input type="checkbox" class="pm-start" ${p.can_start_stop ? "checked" : ""}/>Start/Stop</label>
      <label class="check-row" style="margin:0"><input type="checkbox" class="pm-console" ${p.can_console ? "checked" : ""}/>Console</label>
      <label class="check-row" style="margin:0"><input type="checkbox" class="pm-mods" ${p.can_mods ? "checked" : ""}/>Mods</label>
      <label class="check-row" style="margin:0"><input type="checkbox" class="pm-files" ${p.can_files ? "checked" : ""}/>Files</label>
      <label class="check-row" style="margin:0"><input type="checkbox" class="pm-backups" ${p.can_backups ? "checked" : ""}/>Backups</label>
    </div>`;
  }).join("");
}

function openUserPermModal(u) {
  const allRoles = state._allRoles || [];
  state.permEditTarget = { type: "user", key: u.username };
  $("perm-modal-title").textContent = `Access & Roles for ${u.username}`;
  const assignedIds = new Set((u.custom_roles || []).map((r) => r.id));
  const rolesHtml = allRoles.length
    ? `<div style="margin-bottom:14px"><span class="field-label">Assign Roles</span><div class="row-gap">${allRoles.map((r) => `<label class="check-row" style="margin:0"><input type="checkbox" class="ur-chk" value="${r.id}" ${assignedIds.has(r.id) ? "checked" : ""}/>${esc(r.name)}</label>`).join("")}</div></div>`
    : "";
  $("perm-modal-body").innerHTML = `${rolesHtml}<span class="field-label">Direct Per-Server Permissions</span><div class="list-stack">${renderServerPermMatrix(u.permissions)}</div>`;
  $("perm-modal").classList.remove("hidden");
}

function openRolePermModal(r) {
  state.permEditTarget = { type: "role", key: r.id };
  $("perm-modal-title").textContent = `Edit Role: ${r.name}`;
  $("perm-modal-body").innerHTML = `
    <div class="two-col" style="margin-bottom:12px">
      <label style="margin:0"><span>Role Name</span><input id="edit-role-name" type="text" maxlength="40" value="${esc(r.name)}" /></label>
      <label style="margin:0"><span>Description</span><input id="edit-role-desc" type="text" maxlength="160" value="${esc(r.description || "")}" /></label>
    </div>
    <span class="field-label">Servers &amp; Actions Granted by Role</span>
    <div class="list-stack">${renderServerPermMatrix(r.permissions)}</div>`;
  $("perm-modal").classList.remove("hidden");
}

["close-perm-modal-btn", "cancel-perm-modal-btn"].forEach((id) => $(id).addEventListener("click", () => $("perm-modal").classList.add("hidden")));
$("save-perm-modal-btn").addEventListener("click", async () => {
  const perms = {};
  $("perm-modal-body").querySelectorAll(".perm-grid-row").forEach((row) => {
    perms[row.dataset.sid] = {
      can_start_stop: row.querySelector(".pm-start").checked,
      can_console: row.querySelector(".pm-console").checked,
      can_mods: row.querySelector(".pm-mods").checked,
      can_files: row.querySelector(".pm-files").checked,
      can_backups: row.querySelector(".pm-backups").checked,
    };
  });
  try {
    if (state.permEditTarget.type === "user") {
      const roleIds = Array.from($("perm-modal-body").querySelectorAll(".ur-chk:checked")).map((c) => parseInt(c.value, 10));
      await api(`/api/users/${encodeURIComponent(state.permEditTarget.key)}`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role_ids: roleIds, permissions: perms }),
      });
    } else {
      const rname = $("edit-role-name")?.value.trim();
      const rdesc = $("edit-role-desc")?.value.trim() || "";
      await api(`/api/roles/${state.permEditTarget.key}`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: rname, description: rdesc, permissions: perms }),
      });
    }
    $("perm-modal").classList.add("hidden");
    toast("Permissions saved");
    await loadUsersView();
  } catch (err) { toast(err.message, "err"); }
});

// ---- Activity Logs View ----
async function loadLogsView() {
  try {
    const cat = $("logs-cat-filter").value;
    const q = ($("logs-search-input")?.value || "").trim();
    const qs = new URLSearchParams({ category: cat, q, limit: "300" });
    const data = await api(`/api/logs?${qs.toString()}`);
    const days = data.retention_days || 60;
    $("logs-retention-note").textContent = `Automatically removes audit & compressed server logs older than ${days} days (configurable in Settings).`;
    const tbody = $("logs-tbody");
    const rows = data.logs || [];
    tbody.innerHTML = rows.length
      ? rows.map((l) => `
        <tr>
          <td class="muted sm-text" style="white-space:nowrap">${esc(l.ts)}</td>
          <td><strong>${esc(l.actor)}</strong></td>
          <td><span class="badge neutral">${esc(l.category)}</span></td>
          <td>${esc(l.message)}</td>
        </tr>`).join("")
      : `<tr><td colspan="4" class="muted" style="text-align:center;padding:24px">No matching activity log entries.</td></tr>`;
  } catch (err) { toast(err.message, "err"); }
}
$("logs-cat-filter").addEventListener("change", loadLogsView);
$("logs-search-input").addEventListener("input", debounce(loadLogsView, 250));
$("logs-refresh-btn").addEventListener("click", loadLogsView);
$("logs-prune-btn").addEventListener("click", async () => {
  try {
    const res = await api("/api/logs/prune", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}) });
    toast(`Pruned ${res.removed_audit} audit entries & ${res.removed_files} old log files (${res.freed_mb} MB freed)`);
    await loadLogsView();
  } catch (err) { toast(err.message, "err"); }
});
$("logs-clear-btn").addEventListener("click", async () => {
  if (!confirm("Clear ALL activity log history and old server log archives?")) return;
  try {
    const res = await api("/api/logs/prune", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ clear_all: true }) });
    toast(`Cleared ${res.removed_audit} entries & ${res.removed_files} log files`);
    await loadLogsView();
  } catch (err) { toast(err.message, "err"); }
});

// ---- Global Settings ----
async function loadSettingsView() {
  try {
    const data = await api("/api/settings");
    const loadedTheme = data.default_theme || state.theme || "dark";
    $("set-default-theme").value = loadedTheme;
    if (data.default_theme && data.default_theme !== state.theme && _themeSaveInFlight === 0) applyTheme(data.default_theme);
    if ($("set-cat-aesthetics")) $("set-cat-aesthetics").value = data.cat_aesthetics || state.catAesthetics || "off";
    $("set-default-browse-view").value = data.default_browse_view || "grid";
    $("set-panel-port").value = String(data.panel_port || 8081);
    if ($("set-active-port-badge")) {
      $("set-active-port-badge").textContent = String(data.active_port || data.panel_port || 8081);
    }
    $("set-public-address").value = data.public_address || "";
    $("set-log-retention-days").value = String(data.log_retention_days || 60);
    $("set-backup-interval").value = String(data.default_backup_interval_hours || 24);
    $("set-backup-keep").value = String(data.default_backup_keep_count || 3);

    $("cf-key-status").textContent = data.curseforge_configured ? `Current key configured: ${data.curseforge_masked}` : "No CurseForge API key saved yet.";
    $("settings-ai-provider").value = data.ai_provider || "builtin";
    $("settings-ai-model").value = data.ai_model || "";
    $("settings-ai-url").value = data.ai_base_url || "";
    $("ai-key-status").textContent = data.ai_configured
      ? `External AI key saved (${data.ai_masked}).`
      : "Using Built-in Offline Diagnostics (or enter a free Gemini / OpenRouter key or Ollama URL below).";

    state.metricsToken = data.metrics_token || "";
    renderMetricsScrapeUrl();

    const whSel = $("wh-server");
    const curWhSrv = whSel.value;
    whSel.innerHTML = `<option value="">All Servers (Global)</option>` +
      state.servers.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("");
    if (curWhSrv) whSel.value = curWhSrv;
    await Promise.all([loadWebhooks(), loadCloudBackupConfig()]);
  } catch (err) { toast(err.message, "err"); }
}

function renderMetricsScrapeUrl() {
  const url = `${location.origin}/api/metrics?token=${encodeURIComponent(state.metricsToken || "")}`;
  $("metrics-scrape-url").textContent = url;
}

$("copy-metrics-url-btn").addEventListener("click", () =>
  copyToClipboard($("metrics-scrape-url").textContent, "Copied Prometheus /api/metrics URL")
);
$("regen-metrics-token-btn").addEventListener("click", async () => {
  if (!confirm("Regenerate Prometheus metrics token? Existing scrapers will need the new URL.")) return;
  try {
    const res = await api("/api/settings/regenerate-metrics-token", { method: "POST" });
    state.metricsToken = res.metrics_token || "";
    renderMetricsScrapeUrl();
    toast("Regenerated Prometheus metrics token");
  } catch (err) { toast(err.message, "err"); }
});

async function loadWebhooks() {
  try {
    const data = await api("/api/webhooks");
    const hooks = data.webhooks || [];
    const list = $("webhooks-list");
    if (!hooks.length) {
      list.innerHTML = `<p class="muted sm-text">No outgoing alert webhooks configured yet.</p>`;
      return;
    }
    const srvMap = Object.fromEntries(state.servers.map((s) => [s.id, s.name]));
    list.innerHTML = hooks.map((h) => `
      <div class="list-item">
        <div style="min-width:0">
          <div class="addon-title">
            ${esc(h.name)}
            <span class="badge neutral">${esc(h.webhook_type)}</span>
            <span class="badge ${h.enabled ? "online" : "offline"}">${h.enabled ? "Active" : "Paused"}</span>
          </div>
          <div class="muted sm-text">
            Scope: ${h.server_id ? esc(srvMap[h.server_id] || h.server_id) : "All Servers"} &bull;
            Events: ${esc((h.events || []).join(", "))}
          </div>
        </div>
        <div class="row-gap">
          <button type="button" class="btn primary xs" data-action="test-webhook" data-id="${h.id}">Test</button>
          <button type="button" class="btn ghost xs" data-action="toggle-webhook" data-id="${h.id}" data-enabled="${h.enabled ? "0" : "1"}">${h.enabled ? "Pause" : "Enable"}</button>
          <button type="button" class="btn ghost xs danger-text" data-action="delete-webhook" data-id="${h.id}">Delete</button>
        </div>
      </div>`).join("");
  } catch (err) { toast(err.message, "err"); }
}

$("webhook-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const events = Array.from(document.querySelectorAll(".wh-ev:checked")).map((c) => c.value);
  try {
    await api("/api/webhooks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("wh-name").value.trim(),
        webhook_type: $("wh-type").value,
        server_id: $("wh-server").value,
        url: $("wh-url").value.trim(),
        events,
      }),
    });
    $("webhook-create-form").reset();
    document.querySelectorAll(".wh-ev").forEach((c) => {
      c.checked = ["start", "stop", "crash", "backup"].includes(c.value);
    });
    toast("Alert webhook added");
    await loadWebhooks();
  } catch (err) { toast(err.message, "err"); }
});

$("settings-edit-shortcuts-btn").addEventListener("click", openShortcutsModal);
$("set-default-theme")?.addEventListener("change", (e) => saveThemePreference(e.target.value, true));
$("set-cat-aesthetics")?.addEventListener("change", (e) => saveCatPreference(e.target.value, true));
$("settings-general-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const theme = $("set-default-theme").value;
    const catMode = $("set-cat-aesthetics")?.value || state.catAesthetics || "off";
    const bview = $("set-default-browse-view").value;
    const res = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        default_theme: theme,
        cat_aesthetics: catMode,
        default_browse_view: bview,
        panel_port: parseInt($("set-panel-port").value, 10),
        apply_now: true,
        public_address: $("set-public-address").value.trim(),
        log_retention_days: parseInt($("set-log-retention-days").value, 10),
        default_backup_interval_hours: parseInt($("set-backup-interval").value, 10),
        default_backup_keep_count: parseInt($("set-backup-keep").value, 10),
      }),
    });
    applyTheme(theme);
    applyCatAesthetics(catMode);
    try {
      localStorage.setItem("sanourah_last_server_theme", theme);
      if (res?.theme_updated_at) localStorage.setItem("sanourah_server_theme_ts", String(res.theme_updated_at));
      localStorage.setItem("sanourah_last_server_cat", catMode);
      if (res?.cat_updated_at) localStorage.setItem("sanourah_server_cat_ts", String(res.cat_updated_at));
    } catch {}
    setBrowseView(bview, true);
    if (res.port_changed && res.new_port) {
      stopPolling();
      closeStreams();
      if ($("set-active-port-badge")) $("set-active-port-badge").textContent = String(res.new_port);
      if ($("beta-host-sub")) $("beta-host-sub").textContent = `v${state.panelVersion || "1.19"} Beta • Port ${res.new_port}`;
      toast(`Switching ${state.panelName || "Sanourah"} live to port ${res.new_port}... Redirecting...`);
      const nextUrl = new URL(window.location.href);
      nextUrl.port = String(res.new_port);
      setTimeout(() => { window.location.href = nextUrl.toString(); }, 1200);
      return;
    }
    toast("Saved global settings");
    await refreshAll();
  } catch (err) { toast(err.message, "err"); }
});

function toggleCloudProviderFields(prov) {
  const setCloudWrap = (id, hidden) => {
    const wrap = $(id);
    if (!wrap) return;
    wrap.classList.toggle("hidden", hidden);
    wrap.querySelectorAll("input, select, textarea").forEach((el) => { el.disabled = hidden; });
  };
  setCloudWrap("cb-local-fields", prov !== "local_dir");
  setCloudWrap("cb-sftp-fields", prov !== "sftp");
  setCloudWrap("cb-s3-fields", prov !== "s3");
  setCloudWrap("cb-webdav-fields", prov !== "webdav");
  setCloudWrap("cb-rclone-fields", prov !== "rclone");
}

function collectCloudBackupPayload() {
  return {
    provider: $("cb-provider").value,
    auto_sync: $("cb-auto-sync").checked,
    keep_count: parseInt($("cb-keep-remote").value || "0", 10) || 0,
    global_backup_enabled: $("cb-global-enabled").checked,
    global_backup_interval_hours: parseInt($("cb-global-interval").value || "24", 10) || 24,
    global_backup_keep_count: parseInt($("cb-global-keep").value || "3", 10) || 3,
    global_backup_only_online: $("cb-global-only-online").checked,
    local_path: $("cb-local-path").value.trim(),
    sftp_host: $("cb-sftp-host").value.trim(),
    sftp_port: parseInt($("cb-sftp-port").value || "22", 10) || 22,
    sftp_user: $("cb-sftp-user").value.trim(),
    sftp_pass: $("cb-sftp-pass").value.trim(),
    sftp_remote_dir: $("cb-sftp-remote-dir").value.trim(),
    sftp_key_path: $("cb-sftp-key-path").value.trim(),
    s3_endpoint: $("cb-s3-endpoint").value.trim(),
    s3_bucket: $("cb-s3-bucket").value.trim(),
    s3_region: $("cb-s3-region").value.trim() || "auto",
    s3_prefix: $("cb-s3-prefix").value.trim(),
    s3_access_key: $("cb-s3-access").value.trim(),
    s3_secret_key: $("cb-s3-secret").value.trim(),
    webdav_url: $("cb-webdav-url").value.trim(),
    webdav_user: $("cb-webdav-user").value.trim(),
    webdav_pass: $("cb-webdav-pass").value.trim(),
    rclone_remote: $("cb-rclone-remote").value.trim(),
  };
}

async function loadCloudBackupConfig() {
  if (!$("cb-provider")) return;
  try {
    const cfg = await api("/api/cloud-backup/config");
    $("cb-provider").value = cfg.provider || "none";
    $("cb-auto-sync").checked = Boolean(cfg.auto_sync);
    $("cb-keep-remote").value = String(cfg.keep_count ?? 0);
    $("cb-global-enabled").checked = Boolean(cfg.global_backup_enabled);
    $("cb-global-interval").value = String(cfg.global_backup_interval_hours || 24);
    $("cb-global-keep").value = String(cfg.global_backup_keep_count || 3);
    $("cb-global-only-online").checked = Boolean(cfg.global_backup_only_online);
    $("cb-global-last-label").textContent = cfg.global_last_backup_at
      ? `Last whole-app backup: ${cfg.global_last_backup_at} (covers ready servers without a custom per-server schedule).`
      : "Covers all ready servers that do not have a custom per-server schedule enabled.";
    $("cb-local-path").value = cfg.local_path || "";
    $("cb-sftp-host").value = cfg.sftp_host || "";
    $("cb-sftp-port").value = String(cfg.sftp_port || 22);
    $("cb-sftp-user").value = cfg.sftp_user || "";
    $("cb-sftp-pass").value = "";
    $("cb-sftp-pass").placeholder = cfg.sftp_pass_configured ? `Saved (${cfg.sftp_pass_masked}) — leave blank to keep` : "NAS Password (optional if using SSH key)";
    $("cb-sftp-remote-dir").value = cfg.sftp_remote_dir || "sanourah-backups";
    $("cb-sftp-key-path").value = cfg.sftp_key_path || "";
    $("cb-sftp-status").textContent = cfg.sftp_installed
      ? "OpenSSH SFTP client detected on host — supports password or SSH key auth over LAN."
      : "sftp CLI not found on host — install openssh-client first.";
    $("cb-s3-endpoint").value = cfg.s3_endpoint || "";
    $("cb-s3-bucket").value = cfg.s3_bucket || "";
    $("cb-s3-region").value = cfg.s3_region || "auto";
    $("cb-s3-prefix").value = cfg.s3_prefix ?? "sanourah-backups";
    $("cb-s3-access").value = cfg.s3_access_key || "";
    $("cb-s3-secret").value = "";
    $("cb-s3-secret").placeholder = cfg.s3_secret_configured ? `Saved (${cfg.s3_secret_masked}) — leave blank to keep` : "Secret Access Key";
    $("cb-webdav-url").value = cfg.webdav_url || "";
    $("cb-webdav-user").value = cfg.webdav_user || "";
    $("cb-webdav-pass").value = "";
    $("cb-webdav-pass").placeholder = cfg.webdav_pass_configured ? `Saved (${cfg.webdav_pass_masked}) — leave blank to keep` : "Password / App Token";
    $("cb-rclone-remote").value = cfg.rclone_remote || "";
    $("cb-rclone-status").textContent = cfg.rclone_installed
      ? "rclone CLI detected on host."
      : "rclone CLI not found on host — install rclone and run `rclone config` first.";
    toggleCloudProviderFields(cfg.provider || "none");
  } catch (err) {
    toast(err.message, "err");
  }
}

$("cb-provider").addEventListener("change", (e) => toggleCloudProviderFields(e.target.value));
$("cb-test-btn").addEventListener("click", async () => {
  const btn = $("cb-test-btn");
  btn.disabled = true;
  btn.textContent = "Testing...";
  try {
    const res = await api("/api/cloud-backup/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectCloudBackupPayload()),
    });
    toast(res.message || "NAS / Cloud connection succeeded!");
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Test NAS / Cloud Connection";
  }
});
$("cb-backup-all-btn")?.addEventListener("click", async () => {
  const btn = $("cb-backup-all-btn");
  btn.disabled = true;
  btn.textContent = "Backing up all...";
  try {
    const res = await api("/api/cloud-backup/backup-all", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ only_online: Boolean($("cb-global-only-online")?.checked) }),
    });
    const okN = (res.completed || []).length;
    const failN = (res.failed || []).length;
    toast(`Whole-app backup finished: ${okN} succeeded${failN ? `, ${failN} failed` : ""}`, failN && !okN ? "err" : "ok");
    await Promise.all([loadCloudBackupConfig(), refreshAll()]);
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Back Up All Servers Now";
  }
});
$("cb-sync-all-btn")?.addEventListener("click", async () => {
  const btn = $("cb-sync-all-btn");
  btn.disabled = true;
  btn.textContent = "Syncing all...";
  try {
    const res = await api("/api/cloud-backup/sync-all", { method: "POST" });
    const okN = (res.synced || []).length;
    const failN = (res.failed || []).length;
    toast(`NAS sync finished: ${okN} synced${failN ? `, ${failN} failed` : ""}`, failN && !okN ? "err" : "ok");
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Sync All Latest to NAS";
  }
});
$("cloud-backup-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("cb-save-btn");
  btn.disabled = true;
  try {
    await api("/api/cloud-backup/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectCloudBackupPayload()),
    });
    toast("Saved NAS & whole-app backup settings");
    await Promise.all([loadCloudBackupConfig(), refreshAll()]);
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
});

$("test-cf-key-btn").addEventListener("click", async () => {
  try {
    const res = await api("/api/settings/test-curseforge", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: $("settings-cf-key").value.trim() }) });
    toast(res.message || "Key is valid!");
  } catch (err) { toast(err.message, "err"); }
});

$("settings-cf-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ curseforge_api_key: $("settings-cf-key").value.trim() }) });
    $("settings-cf-key").value = "";
    toast("Saved CurseForge API key");
    await loadSettingsView();
    await refreshAll();
  } catch (err) { toast(err.message, "err"); }
});

$("settings-ai-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/settings", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ai_provider: $("settings-ai-provider").value,
        ai_model: $("settings-ai-model").value.trim(),
        ai_api_key: $("settings-ai-key").value.trim(),
        ai_base_url: $("settings-ai-url").value.trim(),
      }),
    });
    $("settings-ai-key").value = "";
    toast("Saved AI settings");
    await loadSettingsView();
    await refreshAll();
  } catch (err) { toast(err.message, "err"); }
});

$("clear-ai-key-btn").addEventListener("click", async () => {
  if (!confirm("Clear the saved AI API key?")) return;
  try {
    await api("/api/settings", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ai_clear_key: true }),
    });
    toast("Cleared saved AI key");
    await loadSettingsView();
  } catch (err) { toast(err.message, "err"); }
});

// ---- Documentation & Guides View ----
function buildDocsSectionsData(docs) {
  const cli = docs?.cli_bin || (state.channel === "beta" ? "sanourah-beta" : "sanourah");
  const alias = docs?.cli_alias || (state.channel === "beta" ? "mc-beta" : "mc");
  const port = docs?.port || state.activePort || 8080;
  const engines = (docs?.allowed_software || ["paper", "purpur", "fabric", "neoforge", "forge", "vanilla"])
    .map((s) => s.charAt(0).toUpperCase() + s.slice(1))
    .join(", ");
  const isBeta = (docs?.channel || state.channel) === "beta";

  return {
    start: [
      {
        title: "Welcome to Sanourah",
        badge: isBeta ? "Beta Channel" : "Stable Channel",
        summary: `Lightweight, zero-dependency Python + SQLite game server host panel running on port ${port}.`,
        bullets: [
          `Supported server engines (${(docs?.allowed_software || []).length || 6}): ${engines}.`,
          "Automatic Adoptium JRE provisioning for Java 8, 17, 21, and 25, plus native Palworld (Steam) & Bedrock runtimes.",
          `Control every panel feature from the browser or Linux terminal via '${cli}' (alias '${alias}').`,
        ],
        callout: isBeta
          ? "Beta (:8081) includes full Palworld Dedicated Server support, Velocity proxy, Bedrock Dedicated Server, in-place Modpack Updater, S3/R2/WebDAV Cloud Backups, and Rotated Log Search."
          : "Stable (:8080) focuses on proven Java Edition servers, Palworld, modpack imports, world/addon management, tunnels, schedules, and RBAC.",
      },
      {
        title: "4-Step Quick Start",
        badge: "Setup",
        summary: "Create and share your first game server in under two minutes.",
        bullets: [
          "1. Open Servers → + Create Server (pick Minecraft or Palworld), or Upload / Discover to import packs & saves.",
          "2. Pick Palworld or a Minecraft engine (Paper/Purpur for plugins, Fabric/NeoForge/Forge for mods).",
          "3. Click Start and monitor live progress in the Console tab.",
          "4. Share your LAN address, or open Public Access to expose your port via bore.pub, playit.gg, or ZeroTier.",
        ],
      },
      {
        title: "Java Version Compatibility",
        badge: "Runtime",
        summary: "Sanourah downloads isolated Adoptium JRE runtimes into java/ without touching your system Java.",
        bullets: [
          "Java 8: Legacy modded servers (MC 1.7.10 – 1.16.5).",
          "Java 17: MC 1.18 – 1.20.4 Paper, Fabric, and Forge packs.",
          "Java 21: Modern MC 1.20.5 – 1.21.x & Velocity proxy servers (recommended default).",
          "Java 25: Bleeding-edge packs (MC 26.x+ / ATM 11) and native Bedrock/Palworld uses 'Native (No Java)'.",
        ],
      },
      {
        title: "Stable vs Beta Channels",
        badge: "Channels",
        summary: "Run Stable and Beta side-by-side cleanly with isolated databases and systemd units.",
        bullets: [
          "Stable: port 8080, CLI 'sanourah' / 'mc', unit 'sanourah.service'.",
          "Beta: port 8081, CLI 'sanourah-beta' / 'mc-beta', unit 'sanourah-beta.service'.",
          "Themes changed via Web Settings or CLI automatically sync to open browser tabs.",
        ],
      },
    ],
    features: [
      {
        title: "Server Creation & Modpack Importers",
        badge: "Servers",
        summary: "Build vanilla/modded servers from scratch, host Palworld Dedicated Server, or import complete modpacks with 1 click.",
        bullets: [
          "Auto-installs Paper, Purpur, Fabric, NeoForge, Forge, Vanilla, and Palworld (Steam AppID 2394010 via DepotDownloader), plus Velocity/Bedrock on Beta.",
          "Palworld runs natively without Java on UDP 8211, with PalWorldSettings.ini editing, save-only backups, and localhost REST console controls.",
          "Import directly from Modrinth .mrpack, CurseForge zip packs, HTTP/HTTPS archive URLs, or local files.",
          "Clone servers, switch/reinstall loaders safely, and swap startup executables (.jar, @unix_args.txt, scripts).",
        ],
      },
      {
        title: "Live Console, Log Search & AI Helper",
        badge: "Diagnostics",
        summary: "Real-time ANSI console streaming with command shortcuts and intelligent troubleshooting.",
        bullets: [
          "Live SSE console stream with level filters (All/Warn/Error/Chat) and Tab command/player autocomplete.",
          "1-click mclo.gs upload automatically redacts IPs from logs and crash reports.",
          "Built-in zero-key AI Helper inspects crash-reports/, latest.log, JVM flags, and client-only mod mistakes (or connect Gemini, OpenAI, OpenRouter, or Ollama).",
        ],
      },
      {
        title: "Mods, Plugins, Worlds & Properties",
        badge: "Gameplay",
        summary: "Full gameplay management without needing SFTP.",
        bullets: [
          "Search & install Modrinth and CurseForge mods, plugins, datapacks, shaders, and resource packs with auto-dependencies.",
          "SHA-1 Modrinth update checker updates installed jars and toggles .jar <-> .jar.disabled cleanly.",
          "Worlds Manager uploads zipped singleplayer worlds, switches active level-name, and resets Overworld/Nether/End.",
          "Visual 2-line MOTD Designer with § color/format swatches + Raw & Form server.properties editor + bukkit/spigot/paper quick configs.",
        ],
      },
      {
        title: "Backups, Schedules, Webhooks & Tunnels",
        badge: "Automation",
        summary: "Automated snapshots, offsite sync, alerts, and zero-port-forward public hosting.",
        bullets: [
          "Scheduled tar.gz backups (flush-safe while online) with retention pruning and 1-click restore.",
          "Interval or daily HH:MM tasks for announcements/commands, restarts, starts, stops, and backups.",
          "Discord, Slack, and custom HTTP alert webhooks + bore.pub, playit.gg, and ZeroTier networking.",
        ],
      },
      {
        title: "Security, RBAC, 2FA & Prometheus",
        badge: "Security",
        summary: "Hardened multi-user access control and observability.",
        bullets: [
          "PBKDF2-SHA256 passwords, HttpOnly/SameSite session cookies, token versioning, and immediate logout revocation.",
          "RFC 6238 TOTP Two-Factor Authentication with replay protection and Origin CSRF enforcement.",
          "Custom RBAC roles & per-server permissions (Start/Stop, Console, Mods, Files, Backups) + /api/metrics Prometheus exporter.",
        ],
      },
    ],
    shortcuts: [
      {
        title: "Keyboard & Console Shortcuts",
        badge: "UX",
        summary: "Navigate the panel and run commands faster without reaching for menus.",
        bullets: [
          "Ctrl+K / Cmd+K — Open Quick Command Palette anywhere (jump views, servers, tabs, start/stop).",
          "Ctrl+S / Cmd+S — Save currently open Properties, Quick Config, or File Manager editor.",
          "Console Tab — Autocomplete game commands (Minecraft or Palworld REST) or online player names.",
          "Console Up / Down Arrows — Cycle through recently sent commands.",
          "Customize quick console buttons from the Console tab's Edit Shortcuts button or CLI.",
        ],
      },
      {
        title: "CLI Quick Tips & Everyday Flow",
        badge: "Terminal",
        summary: "New simplified commands in v1.19 let you control every part of Sanourah.",
        bullets: [
          `Run '${cli} shell' for an interactive terminal REPL with tab-completion and numbered menu.`,
          `If you have 1 server, omit the name: '${cli} start', '${cli} console -f', '${cli} attach'.`,
          `Check host & DB health anytime with '${cli} stats' or '${cli} doctor'.`,
          `Switch web theme instantly from SSH with '${cli} theme cyber' (or dark, light, sunset, aurora).`,
          `Enable bash tab-completion with '${cli} completion install'.`,
        ],
      },
      {
        title: "Troubleshooting Common Issues",
        badge: "Fixes",
        summary: "Quick resolutions for the most frequent server and panel hiccups.",
        bullets: [
          "UnsupportedClassVersionError: Switch the server's Java version to 21 or 25 in Server Settings (or via CLI 'config set --java 21').",
          `Port already in use / bind failed: Check another game server or panel port isn't using the same port ('${cli} doctor').`,
          `Forgot web login or 2FA locked out: Use SSH/Linux console '${cli} reset-password <user> --disable-2fa'.`,
          "Forge/NeoForge modpack failing to start: Ensure Launch Mode is 'args_file' pointing at libraries/.../unix_args.txt ('exec detect').",
        ],
      },
      {
        title: "Portable Migration Between VMs",
        badge: "Deploy",
        summary: "Move or clone your Sanourah installation to any Ubuntu/Debian/Fedora VM in seconds.",
        bullets: [
          "Run './package.sh' (or './package.sh --include-data' to snapshot panel.db safely).",
          "Extract on the new VM and run './install.sh' (--port 8090, --system, --with-java 21,25).",
          "Use './uninstall.sh' (--purge to remove data/) to cleanly remove systemd services and CLI symlinks.",
        ],
      },
    ],
  };
}

const DOCS_QUICK_CLI = (cli) => [
  { cmd: `${cli} shell`, desc: "Open interactive Sanourah shell + numbered menu" },
  { cmd: `${cli} list`, desc: "List all game servers (Minecraft & Palworld), ports, RAM, and live state" },
  { cmd: `${cli} create`, desc: "Guided interactive server creation wizard" },
  { cmd: `${cli} start`, desc: "Start server (auto-selects when 1 server exists)" },
  { cmd: `${cli} console -f`, desc: "Follow live server console stream until Ctrl+C" },
  { cmd: `${cli} attach`, desc: "Interactive live console session (/detach to exit)" },
  { cmd: `${cli} theme cyber`, desc: "Switch theme immediately (syncs to open browsers)" },
  { cmd: `${cli} stats`, desc: "Show host CPU/RAM/disk, active servers, players & IPs" },
  { cmd: `${cli} doctor`, desc: "Run health check on Python, SQLite, service, Java & tunnels" },
  { cmd: `${cli} ai diagnose`, desc: "Scan console & crash reports for fixes (no API key needed)" },
  { cmd: `${cli} service status`, desc: "Check systemd panel unit status & recent logs" },
  { cmd: `${cli} completion install`, desc: "Install bash tab completion for all Sanourah CLIs" },
];

function renderDocsCardHtml(card) {
  return `<div class="card docs-card">
    <div class="card-head" style="margin-bottom:2px">
      <h3>${esc(card.title)}</h3>
      ${card.badge ? `<span class="badge neutral">${esc(card.badge)}</span>` : ""}
    </div>
    <p>${esc(card.summary)}</p>
    ${(card.bullets || []).length ? `<ul class="docs-list">${card.bullets.map((b) => `<li>${esc(b)}</li>`).join("")}</ul>` : ""}
    ${card.callout ? `<div class="docs-callout">${esc(card.callout)}</div>` : ""}
  </div>`;
}

function renderDocsCmdRowHtml(row) {
  return `<div class="docs-cmd-row">
    <div class="docs-cmd-main">
      <code class="docs-cmd-code">${esc(row.cmd)}</code>
      <span class="muted sm-text">${esc(row.desc)}</span>
    </div>
    <button type="button" class="btn ghost xs" data-action="copy-text" data-text="${esc(row.cmd)}" data-msg="Copied command">Copy</button>
  </div>`;
}

function renderDocsView() {
  const box = $("docs-content");
  if (!box) return;
  const docs = state.docsData || {
    panel_name: state.panelName || "Sanourah",
    version: state.panelVersion || "1.19",
    channel: state.channel || "stable",
    port: state.activePort || 8080,
    cli_bin: state.channel === "beta" ? "sanourah-beta" : "sanourah",
    cli_alias: state.channel === "beta" ? "mc-beta" : "mc",
    allowed_software: state.channel === "beta"
      ? ["paper", "purpur", "velocity", "fabric", "neoforge", "forge", "vanilla", "bedrock", "palworld"]
      : ["paper", "purpur", "fabric", "neoforge", "forge", "vanilla", "palworld"],
    cli_sections: [],
  };

  if ($("docs-channel-badge")) {
    $("docs-channel-badge").textContent = docs.channel === "beta" ? `v${docs.version} BETA` : `v${docs.version}`;
  }

  const sections = buildDocsSectionsData(docs);
  const quickCli = DOCS_QUICK_CLI(docs.cli_bin);
  const q = ($("docs-search-input")?.value || "").trim().toLowerCase();
  $("docs-search-clear-btn")?.classList.toggle("hidden", !q);

  if (q) {
    const matchedCards = [];
    for (const group of [sections.start, sections.features, sections.shortcuts]) {
      for (const c of group) {
        const hay = `${c.title} ${c.badge || ""} ${c.summary} ${(c.bullets || []).join(" ")} ${c.callout || ""}`.toLowerCase();
        if (hay.includes(q)) matchedCards.push(c);
      }
    }
    const matchedCmds = [];
    const seenCmd = new Set();
    for (const r of quickCli) {
      if (`${r.cmd} ${r.desc}`.toLowerCase().includes(q) && !seenCmd.has(r.cmd)) {
        seenCmd.add(r.cmd);
        matchedCmds.push(r);
      }
    }
    for (const sec of docs.cli_sections || []) {
      for (const r of sec.commands || []) {
        if (`${sec.title} ${r.cmd} ${r.desc}`.toLowerCase().includes(q) && !seenCmd.has(r.cmd)) {
          seenCmd.add(r.cmd);
          matchedCmds.push(r);
        }
      }
    }
    const total = matchedCards.length + matchedCmds.length;
    if ($("docs-search-meta")) {
      $("docs-search-meta").textContent = `${total} result(s) across guides & CLI reference for "${q}"`;
      $("docs-search-meta").classList.remove("hidden");
    }
    if (!total) {
      box.innerHTML = `<div class="card"><p class="muted">No documentation entries matched "${esc(q)}". Try keywords like <code>java</code>, <code>backup</code>, <code>tunnel</code>, <code>theme</code>, or <code>shell</code>.</p></div>`;
      return;
    }
    box.innerHTML = `
      ${matchedCards.length ? `<h3 style="margin:4px 0 10px">Matching Guides (${matchedCards.length})</h3><div class="docs-grid" style="margin-bottom:16px">${matchedCards.map(renderDocsCardHtml).join("")}</div>` : ""}
      ${matchedCmds.length ? `<div class="card"><div class="card-head"><h3>Matching CLI Commands (${matchedCmds.length})</h3></div><div class="list-stack">${matchedCmds.map(renderDocsCmdRowHtml).join("")}</div></div>` : ""}
    `;
    return;
  }

  $("docs-search-meta")?.classList.add("hidden");
  document.querySelectorAll("[data-docs-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.docsTab === state.docsTab);
  });

  if (state.docsTab === "start" || state.docsTab === "features" || state.docsTab === "shortcuts") {
    const cards = sections[state.docsTab] || sections.start;
    const kbdBanner = state.docsTab === "shortcuts"
      ? `<div class="card" style="margin-bottom:14px">
          <div class="card-head"><h3>Quick Keyboard Reference</h3></div>
          <div class="docs-kbd-grid">
            <div class="docs-kbd-item"><span>Command Palette</span><kbd>Ctrl + K</kbd></div>
            <div class="docs-kbd-item"><span>Save Config / File Editor</span><kbd>Ctrl + S</kbd></div>
            <div class="docs-kbd-item"><span>Console Autocomplete</span><kbd>Tab</kbd></div>
            <div class="docs-kbd-item"><span>Command History</span><kbd>&uarr; / &darr;</kbd></div>
          </div>
        </div>`
      : "";
    box.innerHTML = `${kbdBanner}<div class="docs-grid">${cards.map(renderDocsCardHtml).join("")}</div>`;
    return;
  }

  // CLI reference tab
  const cliSections = docs.cli_sections || [];
  box.innerHTML = `
    <div class="card">
      <div class="card-head">
        <h3>Quick Everyday CLI (${esc(docs.cli_bin)} / ${esc(docs.cli_alias)})</h3>
        <span class="badge online">100% Web Parity</span>
      </div>
      <p class="muted sm-text" style="margin:0 0 10px">Tip: When only one server exists, you can omit the server name on commands like <code>${esc(docs.cli_bin)} start</code>, <code>stop</code>, <code>console -f</code>, and <code>attach</code>.</p>
      <div class="list-stack">${quickCli.map(renderDocsCmdRowHtml).join("")}</div>
    </div>
    ${cliSections.map((sec) => `
      <div class="card">
        <div class="card-head">
          <h3>${esc(sec.title)}</h3>
          <span class="badge neutral">${(sec.commands || []).length} commands</span>
        </div>
        <div class="list-stack">${(sec.commands || []).map(renderDocsCmdRowHtml).join("")}</div>
      </div>`).join("")}
  `;
}

async function loadDocsView() {
  if (!state.docsData) {
    try {
      state.docsData = await api("/api/docs");
    } catch (err) {
      toast(err.message, "err");
    }
  }
  renderDocsView();
}

document.querySelectorAll("[data-docs-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.docsTab = btn.dataset.docsTab || "start";
    if ($("docs-search-input")) $("docs-search-input").value = "";
    renderDocsView();
  });
});
$("docs-search-input")?.addEventListener("input", () => renderDocsView());
$("docs-search-form")?.addEventListener("submit", (e) => { e.preventDefault(); renderDocsView(); });
$("docs-search-clear-btn")?.addEventListener("click", () => {
  if ($("docs-search-input")) $("docs-search-input").value = "";
  renderDocsView();
});

// ---- About & Owner Contact ----
function renderAboutView(data) {
  const owner = (data?.owner_name || "").trim();
  const email = (data?.email || "").trim();
  const contact = (data?.contact || "").trim();
  const bio = (data?.bio || "").trim();
  const brand = (data?.panel_name || state.panelName || "Sanourah").trim() || "Sanourah";
  const ver = (data?.version || state.panelVersion || "1.19").trim() || "1.19";
  const isBeta = (data?.channel || state.channel) === "beta";
  if ($("about-disp-version")) {
    $("about-disp-version").textContent = isBeta ? `${brand} v${ver} Beta` : `${brand} v${ver}`;
  }
  $("about-heading-name").textContent = owner || "Host & Owner Information";
  $("about-disp-name").textContent = owner || "Not configured";
  $("about-disp-email").textContent = email || "Not configured";
  $("about-disp-contact").textContent = contact || "Not configured";
  $("about-disp-bio").textContent = bio || "No additional details yet.";

  const mailLink = $("about-mailto-link");
  const copyMail = $("about-copy-email-btn");
  if (email && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    mailLink.href = `mailto:${encodeURIComponent(email)}`;
    mailLink.classList.remove("hidden");
  } else {
    mailLink.href = "#";
    mailLink.classList.add("hidden");
  }
  copyMail.classList.toggle("hidden", !email);
  $("about-copy-contact-btn").classList.toggle("hidden", !contact);
}

async function loadAboutView() {
  try {
    const data = await api("/api/about");
    renderAboutView(data);
  } catch (err) { toast(err.message, "err"); }
}

$("about-copy-email-btn").addEventListener("click", () => {
  copyToClipboard($("about-disp-email").textContent.trim(), "Copied email");
});
$("about-copy-contact-btn").addEventListener("click", () => {
  copyToClipboard($("about-disp-contact").textContent.trim(), "Copied contact info");
});

// ---- Centralized Delegated Event Handler (Zero Inline JS / XSS-Safe) ----
document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-action]");
  if (!el) return;
  if (el.closest(".stop-prop") || el.tagName === "BUTTON") {
    e.stopPropagation();
  }
  const act = el.dataset.action;

  if (act === "copy-text") {
    copyToClipboard(el.dataset.text || "", el.dataset.msg || "Copied");
  } else if (act === "open-server") {
    if (el.tagName !== "BUTTON" && window.getSelection && window.getSelection().toString().trim()) return;
    openServer(el.dataset.id);
  } else if (act === "quick-server") {
    quickAction(el.dataset.id, el.dataset.op);
  } else if (act === "repair-server") {
    repairServer(el.dataset.id);
  } else if (act === "open-pack") {
    const item = state._catalogCache[el.dataset.key];
    if (!item) return;
    if (el.dataset.key.startsWith("mr:")) openPackModal("modrinth", item.project_id, item.title);
    else openPackModal("curseforge", String(item.id), item.name);
  } else if (act === "open-mr-ver") {
    const item = state._catalogCache[el.dataset.key];
    if (item) openMrVersionModal(item);
  } else if (act === "open-cf-ver") {
    const item = state._catalogCache[el.dataset.key];
    if (item) openCfItemModal(item);
  } else if (act === "install-mr") {
    el.disabled = true; el.textContent = "Installing...";
    try {
      const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/addons/install`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: el.dataset.pid,
          project_type: el.dataset.ptype,
          install_deps: Boolean($("addon-auto-deps")?.checked),
        }),
      });
      const depsCount = (res.installed_deps || []).length;
      toast(`Installed ${res.filename}${depsCount ? ` (+${depsCount} dep${depsCount > 1 ? "s" : ""})` : ""}`);
      el.textContent = "Installed";
      await loadInstalledAddons();
    } catch (err) { toast(err.message, "err"); el.disabled = false; el.textContent = "Install"; }
  } else if (act === "apply-addon-update") {
    el.disabled = true; el.textContent = "Updating...";
    try {
      const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/addons/apply-update`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          old_filename: el.dataset.old,
          project_id: el.dataset.pid,
          version_id: el.dataset.vid,
        }),
      });
      toast(`Updated to ${res.filename}`);
      el.closest(".addon-update-row")?.remove();
      const banner = $("addon-updates-banner");
      if (banner && !banner.querySelector(".addon-update-row")) {
        banner.classList.add("hidden");
        banner.innerHTML = "";
      }
      await loadInstalledAddons();
    } catch (err) { toast(err.message, "err"); el.disabled = false; el.textContent = "Update"; }
  } else if (act === "install-cf") {
    el.disabled = true; el.textContent = "Installing...";
    try {
      const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/addons/curseforge/install`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mod_id: parseInt(el.dataset.mid, 10), class_id: parseInt(el.dataset.clsid || "6", 10) }),
      });
      toast(`Installed ${res.filename}`);
      el.textContent = "Installed";
      await loadInstalledAddons();
    } catch (err) { toast(err.message, "err"); el.disabled = false; el.textContent = "Install"; }
  } else if (act === "toggle-addon") {
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/addons/toggle`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: el.dataset.fn }),
      });
      await loadInstalledAddons();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "delete-addon") {
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/addons?filename=${encodeURIComponent(el.dataset.fn)}`, { method: "DELETE" });
      toast(`Deleted ${el.dataset.fn}`);
      await loadInstalledAddons();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "run-shortcut") {
    const cmdText = String(el.dataset.cmd || "");
    if (cmdText.endsWith(" ")) {
      const inp = $("console-cmd-input");
      if (state.currentTab !== "console") selectTab("console");
      if (inp) {
        inp.value = cmdText;
        inp.focus();
        inp.setSelectionRange(cmdText.length, cmdText.length);
      }
      toast(`Type argument after '${cmdText.trim()}' and press Enter`);
      return;
    }
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/command`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command: cmdText }),
      });
      recordRecentCommand(state.currentServerId, cmdText);
      toast(`Executed: ${cmdText}`);
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "props-cat") {
    state.propsCat = el.dataset.cat || "all";
    if ($("props-search-input")) $("props-search-input").value = "";
    renderPropertiesForm();
  } else if (act === "pal-preset") {
    const pkey = el.dataset.preset || "";
    const preset = PALWORLD_GAMEPLAY_PRESETS[pkey];
    if (!preset) return;
    Object.entries(preset).forEach(([k, v]) => {
      _loadedProps[k] = v;
    });
    state.propsCat = "all";
    if ($("props-search-input")) $("props-search-input").value = "";
    renderPropertiesForm();
    toast(`Applied '${pkey.replace("_", " ")}' Palworld preset — click Save Properties to apply`);
  } else if (act === "clear-recent") {
    clearRecentCommands(state.currentServerId);
    toast("Cleared recent commands");
  } else if (act === "player-act") {
    runPlayerAction(el.dataset.player, el.dataset.op);
  } else if (act === "restore-backup") {
    if (!confirm(`Restore '${el.dataset.fn}'? Stop the server first. An automatic pre-restore-* safety snapshot will be created before restoring.`)) return;
    try {
      const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/backups/${encodeURIComponent(el.dataset.fn)}/restore`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ create_snapshot: true }),
      });
      toast(res.pre_restore_snapshot ? `Backup restored! Safety snapshot saved: ${res.pre_restore_snapshot}` : "Backup restored!");
      await loadBackups();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "sync-backup") {
    const prevTxt = el.textContent;
    el.disabled = true;
    el.textContent = "Syncing...";
    try {
      const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/backups/${encodeURIComponent(el.dataset.fn)}/sync`, { method: "POST" });
      toast(`Synced to ${res.destination || res.provider}`);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      el.disabled = false;
      el.textContent = prevTxt;
    }
  } else if (act === "open-alog") {
    const fn = el.dataset.file;
    if (fn && $("alog-file-select")) {
      $("alog-file-select").value = fn;
      loadArchivedLogFile(fn, $("alog-search-input").value.trim(), $("alog-level-select").value);
    }
  } else if (act === "delete-backup") {
    if (!confirm(`Delete backup '${el.dataset.fn}'?`)) return;
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/backups/${encodeURIComponent(el.dataset.fn)}`, { method: "DELETE" });
      toast("Backup deleted");
      await loadBackups();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "nav-dir") {
    loadFiles(el.dataset.path || "");
  } else if (act === "open-file") {
    openFileEditor(el.dataset.path);
  } else if (act === "unzip-file") {
    try {
      const r = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/files/unzip`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: el.dataset.path }),
      });
      toast(`Extracted ${r.extracted} files`);
      loadFiles(state.filesCwd);
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "rename-file") {
    const cur = el.dataset.name;
    const n = prompt("Rename to:", cur);
    if (!n?.trim() || n.trim() === cur) return;
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/files/rename`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: el.dataset.path, new_name: n.trim() }),
      });
      loadFiles(state.filesCwd);
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "delete-file") {
    if (!confirm(`Delete '${el.dataset.path}'?`)) return;
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/files?path=${encodeURIComponent(el.dataset.path)}`, { method: "DELETE" });
      loadFiles(state.filesCwd);
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "stop-bore") {
    const port = parseInt(el.dataset.port, 10);
    try {
      const res = await api("/api/tunnel/bore/stop", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ port }),
      });
      renderTunnelStatus(null, res.bore, null);
      toast(`Stopped bore.pub on :${port}`);
      await refreshAll();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "install-java") {
    const m = parseInt(el.dataset.major, 10);
    el.disabled = true; el.textContent = "Downloading...";
    try {
      await api("/api/java/install", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ major: m }) });
      toast(`Installed Java ${m}`);
      await refreshAll();
    } catch (err) { toast(err.message, "err"); el.disabled = false; el.textContent = `Install JRE ${m}`; }
  } else if (act === "remove-java") {
    const m = parseInt(el.dataset.major, 10);
    if (!confirm(`Remove portable Java ${m}?`)) return;
    try {
      await api(`/api/java/${m}`, { method: "DELETE" });
      toast(`Removed Java ${m}`);
      await refreshAll();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "edit-user-perms") {
    const u = state._usersMap[el.dataset.user];
    if (u) openUserPermModal(u);
  } else if (act === "reset-user-pw") {
    $("admin-pw-user").value = el.dataset.user;
    $("admin-pw-title").textContent = `Reset Password: ${el.dataset.user}`;
    $("admin-pw-new").value = "";
    $("admin-pw-modal").classList.remove("hidden");
  } else if (act === "toggle-user-role") {
    const uname = el.dataset.user;
    const nextRole = el.dataset.nextRole;
    if (!confirm(`Change '${uname}' to role '${nextRole}'?`)) return;
    try {
      await api(`/api/users/${encodeURIComponent(uname)}`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: nextRole }),
      });
      toast(`Updated '${uname}' to ${nextRole}`);
      await loadUsersView();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "delete-user") {
    const uname = el.dataset.user;
    if (!confirm(`Delete user '${uname}'?`)) return;
    try {
      await api(`/api/users/${encodeURIComponent(uname)}`, { method: "DELETE" });
      toast("User deleted");
      await loadUsersView();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "edit-role-perms") {
    const r = state._rolesMap[el.dataset.rid];
    if (r) openRolePermModal(r);
  } else if (act === "delete-role") {
    if (!confirm("Delete this role?")) return;
    try {
      await api(`/api/roles/${el.dataset.rid}`, { method: "DELETE" });
      toast("Role deleted");
      await loadUsersView();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "palette-run") {
    executePaletteIndex(parseInt(el.dataset.idx || "0", 10));
  } else if (act === "diagnose-crash") {
    const cname = el.dataset.name || "";
    const sid = state.currentServerId;
    if (!sid) return;
    selectTab("ai");
    try {
      const res = await api(`/api/servers/${encodeURIComponent(sid)}/ai/diagnose`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ crash_report: cname }),
      });
      pushAiMessage(sid, "bot", res.reply, res.suggested_commands || [], `Crash Analysis: ${cname}`);
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "share-crash") {
    shareLogToMclogs(el.dataset.name || "");
  } else if (act === "switch-world") {
    const wname = el.dataset.name || "";
    const curSrv = state.servers.find((s) => s.id === state.currentServerId);
    const isPal = curSrv?.software === "palworld";
    const msg = isPal
      ? `Switch active Palworld save slot in Pal/Saved/SaveGames/0 to '${wname}'? Stop the server first.`
      : `Switch active world (level-name) to '${wname}'? Stop the server first.`;
    if (!confirm(msg)) return;
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/worlds/switch`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: wname }),
      });
      toast(`Active world switched to '${wname}'`);
      await loadWorldsTab();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "reset-dim") {
    const dim = el.dataset.dim || "all";
    const curSrv = state.servers.find((s) => s.id === state.currentServerId);
    const isPal = curSrv?.software === "palworld";
    const msg = isPal
      ? "Permanently delete the active Palworld save (Pal/Saved/SaveGames/0)? Stop the server and make a backup first!"
      : `Permanently reset the '${dim.toUpperCase()}' dimension? Stop the server and make a backup first!`;
    if (!confirm(msg)) return;
    try {
      const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/worlds/reset`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ dimension: dim }),
      });
      toast(`Reset ${dim}: ${(res.removed || []).join(", ") || "clean"}`);
      await loadWorldsTab();
      await refreshAll();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "motd-insert") {
    const code = el.dataset.code || "";
    const inp = $(state.activeMotdInput) || $("motd-line-1");
    if (inp) {
      const s = inp.selectionStart ?? inp.value.length;
      const en = inp.selectionEnd ?? inp.value.length;
      inp.value = inp.value.slice(0, s) + code + inp.value.slice(en);
      inp.focus();
      inp.selectionStart = inp.selectionEnd = s + code.length;
      updateMotdPreviewAndProp();
    }
  } else if (act === "run-schedule") {
    el.disabled = true;
    try {
      const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/schedules/${el.dataset.id}/run`, {
        method: "POST",
      });
      toast(`Task ran: ${res.status || "OK"}`);
      await loadSchedulesTab();
    } catch (err) { toast(err.message, "err"); }
    finally { el.disabled = false; }
  } else if (act === "toggle-schedule") {
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/schedules/${el.dataset.id}`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: el.dataset.enabled === "1" }),
      });
      await loadSchedulesTab();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "delete-schedule") {
    if (!confirm("Delete this scheduled task?")) return;
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/schedules/${el.dataset.id}`, {
        method: "DELETE",
      });
      toast("Scheduled task deleted");
      await loadSchedulesTab();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "set-launch-file") {
    const mode = el.dataset.mode || "jar";
    const fpath = el.dataset.path || "";
    if (!fpath) return;
    if (!confirm(`Set startup executable to [${mode}] ${fpath}?`)) return;
    el.disabled = true;
    try {
      await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/config`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ launch_mode: mode, launch_target: fpath }),
      });
      toast(`Startup executable set to ${fpath}`);
      await refreshAll();
      renderFilesTable();
      loadServerSettingsTab();
    } catch (err) {
      toast(err.message, "err");
      el.disabled = false;
    }
  } else if (act === "zip-file") {
    el.disabled = true; el.textContent = "Zipping...";
    try {
      const res = await api(`/api/servers/${encodeURIComponent(state.currentServerId)}/files/zip`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: el.dataset.path }),
      });
      toast(`Created ${res.name} (${res.files} file(s))`);
      loadFiles(state.filesCwd);
    } catch (err) { toast(err.message, "err"); el.disabled = false; el.textContent = "Zip"; }
  } else if (act === "test-webhook") {
    el.disabled = true; el.textContent = "Sending...";
    try {
      const res = await api(`/api/webhooks/${el.dataset.id}/test`, { method: "POST" });
      toast(`Test webhook delivered (HTTP ${res.status || 200})`);
    } catch (err) { toast(err.message, "err"); }
    finally { el.disabled = false; el.textContent = "Test"; }
  } else if (act === "toggle-webhook") {
    try {
      await api(`/api/webhooks/${el.dataset.id}`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: el.dataset.enabled === "1" }),
      });
      await loadWebhooks();
    } catch (err) { toast(err.message, "err"); }
  } else if (act === "delete-webhook") {
    if (!confirm("Delete this alert webhook?")) return;
    try {
      await api(`/api/webhooks/${el.dataset.id}`, { method: "DELETE" });
      toast("Alert webhook deleted");
      await loadWebhooks();
    } catch (err) { toast(err.message, "err"); }
  }
});

function closeTunnelStream() {
  if (state.tunnelES) { state.tunnelES.close(); state.tunnelES = null; }
}

function closeStreams() {
  closeConsoleStream();
  closeTunnelStream();
}

bootstrap();
