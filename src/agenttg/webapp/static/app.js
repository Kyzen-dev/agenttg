/* AgentTg Mini App — theme-aware, initData-authenticated, accessible navigation. */
const tg = window.Telegram?.WebApp;
if (tg) { tg.ready(); tg.expand(); }

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const HEADERS = { "X-Telegram-Init-Data": tg?.initData || "", "Content-Type": "application/json" };
const state = { settings: null, home: null, memories: [], ttsModel: "lite", audioUrl: null };

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function toast(text) {
  const node = $("#toast");
  node.textContent = text;
  node.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.hidden = true; }, 3200);
}
async function api(path, options = {}) {
  const resp = await fetch(path, { ...options, headers: { ...HEADERS, ...(options.headers || {}) } });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try { detail = (await resp.json()).detail || detail; } catch { /* non-json */ }
    throw new Error(detail);
  }
  return options.raw ? resp : resp.json();
}

/* ---------- Router ---------- */
function navigate(page) {
  $$(".page").forEach((p) => { p.hidden = p.id !== `page-${page}`; p.classList.toggle("active", p.id === `page-${page}`); });
  $$(".nav-item").forEach((b) => {
    const active = b.dataset.page === page;
    b.classList.toggle("active", active);
    b.setAttribute("aria-selected", String(active));
  });
  if (page === "memories") loadMemories();
  if (page === "history") loadHistory();
  if (page === "home") loadHome();
  window.scrollTo({ top: 0, behavior: "smooth" });
}
$$(".nav-item").forEach((b) => b.addEventListener("click", () => navigate(b.dataset.page)));

/* ---------- Home ---------- */
function statCard(label, value, cls = "") {
  const card = el("div", "stat-card");
  card.append(el("div", "label", label), el("div", `value ${cls}`, value));
  return card;
}
function shortModel(value) {
  if (!value) return "—";
  return value.replace("openai-compatible:", "");
}
async function loadHome() {
  try {
    const d = await api("/api/webapp/home");
    state.home = d;
    const online = d.voice_service && d.voice_service.status !== "down";
    $("#hero-service").textContent = online ? "سرویس صوتی متصل و آماده" : "سرویس صوتی قطع است";
    $("#hero-model").textContent = shortModel(d.models.main);
    const dot = $("#header-status");
    dot.className = `status-dot ${online ? "online" : "down"}`;
    const grid = $("#stats-grid");
    grid.replaceChildren(
      statCard("مدل کمکی", shortModel(d.models.utility)),
      statCard("سرویس صوتی", online ? "🟢 متصل" : "🔴 قطع", online ? "ok" : "down"),
      statCard("سرورهای MCP", String(d.mcp_servers.length)),
    );
    const mcp = $("#mcp-list");
    mcp.replaceChildren();
    if (!d.mcp_servers.length) mcp.append(el("p", "hint", "سروری فعال نیست؛ از presets در config اضافه کن."));
    d.mcp_servers.forEach((name) => mcp.append(el("span", "mcp-chip", name)));
    $("#admin-zone").hidden = !d.is_admin;
    if (d.is_admin) {
      const audit = $("#audit-list");
      audit.replaceChildren();
      if (!d.audit.length) audit.append(el("p", "hint", "هنوز اکشنی ثبت نشده است."));
      d.audit.forEach((a) => {
        const item = el("div", "audit-item", `${a.action} ← ${a.target}`);
        item.append(el("div", "meta", a.result));
        audit.append(item);
      });
      grid.append(statCard("کاربران مجاز", String(d.users.allowed)), statCard("مالکان", String(d.users.admins)));
    }
  } catch (e) {
    $("#hero-service").textContent = "اتصال به backend ناموفق";
    toast(e.message);
  }
}

/* ---------- Memories ---------- */
function renderMemories(filter = "") {
  const list = $("#memory-list");
  list.replaceChildren();
  const items = state.memories.filter((m) => m.text.includes(filter) || m.category.includes(filter));
  $("#memory-empty").hidden = items.length !== 0;
  $("#memory-empty h2").textContent = state.memories.length === 0 ? "هنوز چیزی به‌خاطرم نیست." : "چیزی با این جستجو پیدا نشد.";
  $("#memory-count").textContent = String(state.memories.length).replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);
  items.forEach((m) => {
    const card = el("div", "card memory-card");
    const body = el("div", "fact");
    body.append(el("span", "category-chip", m.category), document.createElement("br"), document.createTextNode(m.text));
    const del = el("button", "delete-btn", "🗑");
    del.setAttribute("aria-label", `حذف ${m.text.slice(0, 30)}`);
    del.addEventListener("click", async () => {
      try {
        await api(`/api/webapp/memories/${m.key}`, { method: "DELETE" });
        state.memories = state.memories.filter((x) => x.key !== m.key);
        renderMemories($("#memory-search").value);
        toast("از حافظه حذف شد");
      } catch (e) { toast(e.message); }
    });
    card.append(body, del);
    list.append(card);
  });
}
async function loadMemories() {
  try {
    state.memories = await api("/api/webapp/memories");
    renderMemories($("#memory-search").value);
  } catch (e) { toast(e.message); }
}
$("#memory-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = $("#memory-text").value.trim();
  if (!text) return;
  const button = event.target.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const saved = await api("/api/webapp/memories", {
      method: "POST",
      body: JSON.stringify({ text, category: $("#memory-category").value }),
    });
    state.memories.unshift(saved);
    $("#memory-text").value = "";
    renderMemories();
    toast("در حافظه ذخیره شد");
  } catch (e) { toast(e.message); } finally { button.disabled = false; }
});
$("#memory-search").addEventListener("input", (e) => renderMemories(e.target.value));

/* ---------- Voice studio ---------- */
$$("#tts-model button").forEach((b) => b.addEventListener("click", () => {
  state.ttsModel = b.dataset.value;
  $$("#tts-model button").forEach((x) => {
    x.classList.toggle("selected", x === b);
    x.setAttribute("aria-checked", String(x === b));
  });
}));
$("#tts-generate").addEventListener("click", async () => {
  const text = $("#tts-text").value.trim();
  if (!text) { toast("متن فارسی بنویس تا به صدا تبدیل شود"); return; }
  if (!/[\u0600-\u06FF]/.test(text)) { toast("فقط متن فارسی پشتیبانی می‌شود"); return; }
  const button = $("#tts-generate");
  button.disabled = true;
  button.textContent = "در حال ساخت صدا…";
  try {
    const resp = await api("/api/webapp/tts", {
      method: "POST",
      body: JSON.stringify({ text, model: state.ttsModel, voice: $("#tts-voice").value }),
      raw: true,
    });
    const blob = await resp.blob();
    if (state.audioUrl) URL.revokeObjectURL(state.audioUrl);
    state.audioUrl = URL.createObjectURL(blob);
    const player = $("#audio-player");
    player.src = state.audioUrl;
    $("#audio-result").hidden = false;
    await player.play().catch(() => {});
    toast("صدا آماده است");
  } catch (e) { toast(e.message); } finally {
    button.disabled = false;
    button.textContent = "تولید و پخش صدا ♪";
  }
});

/* ---------- Voice history ---------- */
async function loadHistory() {
  const list = $("#history-list");
  try {
    const rows = await api("/api/webapp/voice-history");
    $("#history-count").textContent = String(rows.length).replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);
    $("#history-empty").hidden = rows.length !== 0;
    list.replaceChildren();
    rows.forEach((row) => {
      const card = el("div", "card history-card");
      card.append(
        el("div", "file-name", row.filename),
        el("div", "meta", `${row.created} · ${row.duration.toFixed(1)} ثانیه · ${Math.round(row.size_kb)}KB`),
      );
      const audio = el("audio");
      audio.controls = true;
      audio.preload = "none";
      audio.src = row.play_url;
      card.append(audio);
      list.append(card);
    });
  } catch (e) {
    list.replaceChildren(el("p", "hint", e.message));
  }
}

/* ---------- Settings ---------- */
function renderSettings() {
  const s = state.settings;
  if (!s) return;
  $("#voice-model").textContent = s.voice_model;
  $("#voice-name").textContent = s.voice_name;
  $("#main-model").textContent = shortModel(s.main_model);
  $("#persona-name").textContent = s.persona.name;
  $("#persona-tone").textContent = s.persona.tone;
  $$("#voice-mode button").forEach((b) => {
    const selected = b.dataset.value === s.voice_mode;
    b.classList.toggle("selected", selected);
    b.setAttribute("aria-checked", String(selected));
  });
}
$$("#voice-mode button").forEach((b) => b.addEventListener("click", () => {
  state.settings.voice_mode = b.dataset.value;
  renderSettings();
}));
$("#settings-save").addEventListener("click", async () => {
  const button = $("#settings-save");
  button.disabled = true;
  try {
    await api("/api/webapp/settings", { method: "POST", body: JSON.stringify({ voice_mode: state.settings.voice_mode }) });
    toast("تنظیمات ذخیره شد");
  } catch (e) { toast(e.message); } finally { button.disabled = false; }
});

function showFatal(message) {
  document.body.classList.add("fatal");
  $("#fatal").hidden = false;
  if (message) $("#fatal p").textContent = message;
  $$("button, input, textarea, select").forEach((control) => {
    if (control.id !== "fatal-retry") control.disabled = true;
  });
}
$("#fatal-retry").addEventListener("click", () => window.location.reload());

/* ---------- Boot ---------- */
(async () => {
  try {
    const [settings, home] = await Promise.all([api("/api/webapp/settings"), api("/api/webapp/home")]);
    state.settings = settings;
    state.home = home;
    renderSettings();
    loadHome();
  } catch (e) {
    showFatal("برای استفاده، پنل را از داخل تلگرام باز کن — احراز هویت یا اتصال backend ناموفق بود.");
  }
})();
