/* AgentTg Mini App — Telegram theme-aware, initData-authenticated. */
const tg = window.Telegram.WebApp;
tg.ready();
tg.expand();

const $ = (sel) => document.querySelector(sel);
const HEADERS = { "X-Telegram-Init-Data": tg.initData, "Content-Type": "application/json" };

let state = { settings: null, memories: [], dashboard: null };

function toast(text) {
  const el = $("#toast");
  el.textContent = text;
  el.hidden = false;
  setTimeout(() => { el.hidden = true; }, 2600);
}

async function api(path, options = {}) {
  const resp = await fetch(path, { ...options, headers: { ...HEADERS, ...(options.headers || {}) } });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.json();
}

/* ---------- Tabs ---------- */
document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".page").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    $(`#page-${btn.dataset.tab}`).classList.add("active");
    tg.BackButton.hide();
    if (btn.dataset.tab === "memories") loadMemories();
    if (btn.dataset.tab === "dashboard") loadDashboard();
  });
});

/* ---------- Settings ---------- */
function renderSettings() {
  const s = state.settings;
  if (!s) return;
  $("#bot-title").textContent = s.persona.name || "دستیار هوشمند";
  $("#voice-model").textContent = s.voice_model;
  $("#voice-name").textContent = s.voice_name;
  $("#main-model").textContent = s.main_model;
  $("#persona-name").textContent = s.persona.name;
  $("#persona-tone").textContent = s.persona.tone;
  document.querySelectorAll("#voice-mode button").forEach((b) => {
    b.classList.toggle("selected", b.dataset.value === s.voice_mode);
  });
  $("#tab-dashboard").hidden = !s.is_admin;
}

document.querySelectorAll("#voice-mode button").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.settings.voice_mode = btn.dataset.value;
    renderSettings();
    tg.MainButton.setText("ذخیره تغییرات").show();
  });
});

tg.MainButton.onClick(async () => {
  tg.MainButton.showProgress(true).disable();
  try {
    await api("/api/webapp/settings", {
      method: "POST",
      body: JSON.stringify({ voice_mode: state.settings.voice_mode }),
    });
    toast("✅ تنظیمات ذخیره شد");
    tg.MainButton.hide();
  } catch (e) {
    toast("⚠️ ذخیره نشد — دوباره تلاش کنید");
  } finally {
    tg.MainButton.hideProgress().enable();
  }
});

/* ---------- Memories ---------- */
function renderMemories(filter = "") {
  const list = $("#memory-list");
  list.innerHTML = "";
  const items = state.memories.filter((m) => m.text.includes(filter) || m.category.includes(filter));
  $("#memory-empty").hidden = state.memories.length !== 0;
  items.forEach((m) => {
    const card = document.createElement("div");
    card.className = "card memory-card";
    const body = document.createElement("div");
    body.className = "text";
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = m.category;
    const p = document.createElement("div");
    p.textContent = m.text;
    body.append(chip, p);
    const del = document.createElement("button");
    del.className = "delete-btn";
    del.textContent = "🗑";
    del.setAttribute("aria-label", "حذف");
    del.addEventListener("click", async () => {
      try {
        await api(`/api/webapp/memories/${m.key}`, { method: "DELETE" });
        state.memories = state.memories.filter((x) => x.key !== m.key);
        renderMemories($("#memory-search").value);
        toast("🗑 حذف شد");
      } catch (e) {
        toast("⚠️ حذف نشد");
      }
    });
    card.append(body, del);
    list.appendChild(card);
  });
}

async function loadMemories() {
  try {
    state.memories = await api("/api/webapp/memories");
    renderMemories();
  } catch (e) {
    toast("⚠️ دریافت حافظه ناموفق بود");
  }
}

$("#memory-search").addEventListener("input", (e) => renderMemories(e.target.value));

/* ---------- Dashboard ---------- */
function statCard(label, value, cls = "") {
  return `<div class="stat-card"><div class="label">${label}</div><div class="value ${cls}">${value}</div></div>`;
}

async function loadDashboard() {
  try {
    const d = await api("/api/webapp/dashboard");
    const vs = d.voice_service && d.voice_service.status !== "down" ? ["🟢 فعال", "ok"] : ["🔴 قطع", "down"];
    $("#stats-grid").innerHTML =
      statCard("مدل اصلی", d.models.main) +
      statCard("مدل کمکی", d.models.utility) +
      statCard("سرویس صوتی", ...vs) +
      statCard("سرورهای MCP", d.mcp_servers.length) +
      statCard("کاربران مجاز", d.users.allowed) +
      statCard("مالکان", d.users.admins);
    const audit = $("#audit-list");
    audit.innerHTML = d.audit.length
      ? d.audit.map((a) => `<div class="audit-item">${a.action} ← ${a.target}<div class="meta">${a.result}</div></div>`).join("")
      : '<p class="hint">هنوز اکشنی ثبت نشده است.</p>';
  } catch (e) {
    toast("⚠️ داشبورد در دسترس نیست");
  }
}

/* ---------- Boot ---------- */
(async () => {
  try {
    state.settings = await api("/api/webapp/settings");
    renderSettings();
  } catch (e) {
    toast("⚠️ احراز هویت ناموفق — پنل را از داخل تلگرام باز کنید");
  }
})();
