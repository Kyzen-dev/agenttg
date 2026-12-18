/* AgentTg Mini App — vanilla JS, no build step */
(() => {
  "use strict";

  const tg = window.Telegram ? window.Telegram.WebApp : null;
  const BOT_USERNAME = "FjAgentbot";
  const BOT_URL = "https://t.me/" + BOT_USERNAME;

  const SCREENS = ["assistant", "memory", "voice", "more", "admin"];
  const TITLES = {
    assistant: ["دستیار", "شروع سریع و وضعیت سرویس"],
    memory: ["حافظه", "چیزهایی که دربارهٔ تو می‌دانم"],
    voice: ["صدا", "متن فارسی را به گفتار تبدیل کن"],
    more: ["بیشتر", "تنظیمات، کتابخانه و درباره"],
    admin: ["مدیریت", "سلامت سامانه و گزارش اکشن‌ها"],
  };
  const VOICE_LABELS = { "parisa.wav": "پریسا", "voice1.wav": "سارا", "voice2.wav": "امیر" };
  const VOICE_MODES = { off: "خاموش", auto: "خودکار", on: "همیشه" };
  const ACTION_FA = {
    send_message: "ارسال پیام",
    reply: "ریپلای",
    react: "ری‌اکشن",
    send_poll: "نظرسنجی",
    pin_message: "پین",
    unpin_message: "برداشتن پین",
    delete_messages: "حذف پیام",
    forward_messages: "فوروارد",
    set_chat_title: "تغییر عنوان",
    ban_member: "بن کاربر",
    unban_member: "رفع بن",
    send_to_other_chat: "ارسال به چت دیگر",
    send_with_buttons: "ارسال دکمه‌دار",
    edit_message: "ویرایش پیام",
    copy_message: "کپی پیام",
    send_photo: "ارسال عکس",
    send_file: "ارسال فایل",
    send_video: "ارسال ویدیو",
    send_voice: "ارسال ویس",
    send_audio: "ارسال صدا",
    send_album: "ارسال آلبوم",
    send_location: "ارسال موقعیت",
    send_contact: "ارسال مخاطب",
    mute_member: "ساکت‌کردن کاربر",
    create_invite_link: "ساخت لینک دعوت",
    revoke_invite_link: "باطل‌کردن لینک دعوت",
    set_chat_description: "تغییر توضیحات چت",
    set_chat_photo: "تغییر عکس چت",
    set_chat_permissions: "تنظیم دسترسی‌ها",
    set_bot_commands: "تنظیم دستورهای ربات",
    set_my_description: "تغییر توضیحات ربات",
    set_profile_photo: "تغییر عکس پروفایل ربات",
  };
  const MEMORY_CATEGORIES = ["عمومی", "هویت", "ترجیحات", "پروژه", "تصمیم"];

  const state = {
    home: null,
    settings: null,
    memories: [],
    dashboard: null,
    admin: false,
    screen: "assistant",
    memoryQuery: "",
    memoryFilter: "all",
    voiceText: "",
    voiceModel: "mini",
    voiceVoice: "parisa.wav",
    voiceTab: "create",
    voiceHistory: [],
    voiceHistoryLoaded: false,
    playingVoice: null,
    lastVoice: null,
    adminLogs: null,
    adminLogSource: "agenttg",
    adminCredits: [],
    adminBackup: null,
    ttsBusy: false,
    ttsAbort: null,
    addBusy: false,
    error: null,
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const main = () => $("#main");
  const toastHost = () => $("#toast-host");

  /* ---------------- DOM helpers ---------------- */
  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [key, value] of Object.entries(props)) {
        if (value == null || value === false) continue;
        if (key === "class") node.className = value;
        else if (key === "text") node.textContent = value;
        else if (key === "dataset") Object.assign(node.dataset, value);
        else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2).toLowerCase(), value);
        else if (value === true) node.setAttribute(key, "");
        else node.setAttribute(key, value);
      }
    }
    append(node, children);
    return node;
  }

  function append(node, children) {
    for (const child of children.flat(Infinity)) {
      if (child == null || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
  }

  function icon(name, cls = "") {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    if (cls) svg.setAttribute("class", cls);
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#i-" + name);
    svg.append(use);
    return svg;
  }

  function pill(text, tone = "") {
    return el("span", { class: "pill " + tone }, el("span", { class: "dot" }), text);
  }

  function btn(label, opts = {}) {
    return el(
      "button",
      {
        class: "btn " + (opts.variant ? "btn-" + opts.variant : "") + (opts.block ? " btn-block" : ""),
        type: "button",
        disabled: opts.disabled ? true : null,
        onclick: opts.onClick,
        "aria-label": opts.label || null,
      },
      opts.icon ? icon(opts.icon) : null,
      label,
    );
  }

  const faNum = new Intl.NumberFormat("fa-IR");
  const faDate = new Intl.DateTimeFormat("fa-IR-u-ca-persian", { dateStyle: "medium" });
  const faTime = new Intl.DateTimeFormat("fa-IR", { timeStyle: "short" });
  function fmtNum(n) { return faNum.format(Number(n) || 0); }
  function fmtDate(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    return faDate.format(d) + " · " + faTime.format(d);
  }
  function relTime(ts) {
    if (!ts) return "";
    const diff = Date.now() / 1000 - ts;
    if (diff < 60) return "همین حالا";
    if (diff < 3600) return fmtNum(Math.floor(diff / 60)) + " دقیقه پیش";
    if (diff < 86400) return fmtNum(Math.floor(diff / 3600)) + " ساعت پیش";
    return fmtNum(Math.floor(diff / 86400)) + " روز پیش";
  }
  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n < 1024) return fmtNum(n) + " بایت";
    if (n < 1024 * 1024) return fmtNum(Math.round(n / 1024)) + " کیلوبایت";
    return fmtNum((n / 1024 / 1024).toFixed(1)) + " مگابایت";
  }
  function truncate(s, n) {
    s = String(s || "");
    return s.length > n ? s.slice(0, n - 1) + "…" : s;
  }

  /* ---------------- API ---------------- */
  class ApiError extends Error {
    constructor(status, message, retryAfter) {
      super(message || "خطای نامشخص");
      this.status = status;
      this.retryAfter = retryAfter;
    }
  }

  async function api(path, opts = {}) {
    const headers = { "X-Telegram-Init-Data": (tg && tg.initData) || "" };
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch(path, {
      method: opts.method || "GET",
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
      cache: "no-store",
    });
    if (!response.ok) {
      let detail = "";
      try { const data = await response.json(); detail = typeof data.detail === "string" ? data.detail : ""; } catch { /* ignore */ }
      throw new ApiError(response.status, detail, response.headers.get("Retry-After"));
    }
    const type = response.headers.get("content-type") || "";
    return type.includes("application/json") ? response.json() : response;
  }

  function humanError(err) {
    if (err && err.name === "AbortError") return "درخواست لغو شد.";
    if (!(err instanceof ApiError)) return "اتصال برقرار نشد؛ اینترنت را بررسی کن.";
    if (err.status === 401) return "نشست تلگرام منقضی شده؛ Mini App را دوباره باز کن.";
    if (err.status === 403) return "دسترسی به این بخش برای تو مجاز نیست.";
    if (err.status === 429) return err.message || "کمی آرام‌تر؛ چند لحظه بعد دوباره تلاش کن.";
    if (err.status === 503) return err.message || "سرویس موقتاً در دسترس نیست.";
    if (err.status >= 500) return "خطای سرور؛ کمی بعد دوباره تلاش کن.";
    return err.message || "درخواست انجام نشد.";
  }

  /* ---------------- theme ---------------- */
  function withHash(color, fallback) {
    if (!color) return fallback;
    return color.startsWith("#") ? color : "#" + color;
  }
  function applyTheme() {
    const dark = tg && tg.colorScheme === "dark";
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    const bg = withHash(tg && tg.themeParams && tg.themeParams.bg_color, dark ? "#0e1319" : "#f3f5f8");
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", bg);
    if (tg) {
      try { tg.setHeaderColor(bg); } catch { /* older clients */ }
      try { tg.setBackgroundColor(bg); } catch { /* older clients */ }
    }
  }

  /* ---------------- toast / dialog / sheet ---------------- */
  function toast(message, opts = {}) {
    const host = toastHost();
    const node = el("div", { class: "toast " + (opts.type || ""), role: "status" }, message);
    let timer = null;
    const close = () => { clearTimeout(timer); node.remove(); };
    if (opts.actionLabel && opts.onAction) {
      node.append(el("button", {
        type: "button",
        onclick: () => { close(); opts.onAction(); },
      }, opts.actionLabel));
    }
    host.append(node);
    timer = setTimeout(close, opts.duration || (opts.actionLabel ? 6000 : 3600));
    node.addEventListener("focusin", () => clearTimeout(timer));
    return close;
  }

  function openOverlay(contentBuilder) {
    const host = $("#sheet-host");
    const scrim = el("div", { class: "scrim", onclick: () => close() });
    const panel = contentBuilder(close);
    host.append(scrim, panel);
    const onKey = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", onKey);
    const previous = document.activeElement;
    const focusable = panel.querySelector("button, input, textarea, select, [tabindex]");
    if (focusable) setTimeout(() => focusable.focus(), 30);
    function close() {
      document.removeEventListener("keydown", onKey);
      scrim.remove(); panel.remove();
      if (previous && previous.focus) previous.focus();
    }
    return close;
  }

  function sheet(opts) {
    return openOverlay((close) => {
      const panel = el("section", { class: "sheet", role: "dialog", "aria-modal": "true", "aria-label": opts.title },
        el("div", { class: "sheet-handle", "aria-hidden": "true" }),
        el("h2", { text: opts.title }),
        opts.sub ? el("p", { class: "sub", text: opts.sub }) : null,
        opts.content,
        el("div", { class: "sheet-actions" },
          btn(opts.cancelLabel || "بستن", { variant: "ghost", onClick: close }),
          opts.confirmLabel ? btn(opts.confirmLabel, { variant: "primary", onClick: () => opts.onConfirm && opts.onConfirm(close), disabled: opts.confirmDisabled }) : null,
        ),
      );
      return panel;
    });
  }

  function confirmDialog(opts) {
    return new Promise((resolve) => {
      const close = openOverlay((closeFn) => {
        const panel = el("section", { class: "dialog", role: "alertdialog", "aria-modal": "true", "aria-label": opts.title },
          el("h2", { text: opts.title }),
          el("p", { text: opts.body || "" }),
          opts.preview ? el("div", { class: "preview", text: opts.preview }) : null,
          el("div", { class: "dialog-actions" },
            btn(opts.cancelLabel || "انصراف", { variant: "ghost", onClick: () => { closeFn(); resolve(false); } }),
            btn(opts.confirmLabel || "تأیید", { variant: opts.danger ? "danger" : "primary", onClick: () => { closeFn(); resolve(true); } }),
          ),
        );
        return panel;
      });
      // if the scrim is clicked, openOverlay closes; resolve false on next tick
      const observer = new MutationObserver(() => {
        if (!$(".dialog")) { observer.disconnect(); resolve(false); }
      });
      observer.observe($("#sheet-host"), { childList: true });
    });
  }

  /* ---------------- shell ---------------- */
  function currentScreen() {
    const hash = (location.hash || "").replace(/^#\/?/, "").split("?")[0];
    return SCREENS.includes(hash) ? hash : "assistant";
  }

  function navigate(screen) {
    if (!SCREENS.includes(screen)) screen = "assistant";
    if (state.screen !== screen) state.error = null;
    location.hash = "#/" + (screen === "assistant" ? "" : screen);
  }

  function renderTopbar(screen) {
    const [title, sub] = TITLES[screen] || TITLES.assistant;
    const actions = el("div", { class: "topbar-actions" },
      el("button", { class: "btn btn-icon btn-ghost", type: "button", "aria-label": "تازه‌سازی", onclick: () => loadAll(true) }, icon("refresh")),
    );
    const bar = el("div", { class: "topbar-inner" },
      el("div", { class: "brand", "aria-hidden": "true" }, icon("spark")),
      el("div", { class: "grow" },
        el("h1", { text: title }),
        el("div", { class: "sub", text: sub }),
      ),
      actions,
    );
    $("#topbar").replaceChildren(bar);
  }

  function renderNav(screen) {
    const items = [
      ["assistant", "دستیار", "home"],
      ["memory", "حافظه", "memory"],
      ["voice", "صدا", "voice"],
      ["more", "بیشتر", "more"],
    ];
    const nav = el("nav", { class: "bottom-nav", "aria-label": "ناوبری اصلی" });
    for (const [key, label, ico] of items) {
      const a = el("a", {
        href: "#/" + (key === "assistant" ? "" : key),
        "aria-current": screen === key ? "page" : null,
        onclick: (e) => { e.preventDefault(); navigate(key); },
      }, icon(ico), el("span", { text: label }));
      nav.append(a);
    }
    $("#bottomnav").replaceChildren(nav);
  }

  function skeletonList(n = 3) {
    const box = el("div", { class: "list", "aria-hidden": "true" });
    for (let i = 0; i < n; i++) box.append(el("div", { class: "skeleton skeleton-row" }));
    return box;
  }

  function emptyState(opts) {
    return el("div", { class: "empty" },
      el("div", { class: "ico" }, icon(opts.icon || "spark")),
      el("h3", { text: opts.title }),
      el("p", { text: opts.text }),
      opts.actionLabel ? btn(opts.actionLabel, { variant: "primary", onClick: opts.onAction }) : null,
    );
  }

  function errorState(err, retry) {
    return el("div", { class: "alert error", role: "alert" },
      icon("shield"),
      el("div", { class: "grow" },
        el("div", { text: humanError(err) }),
        retry ? el("button", { class: "btn btn-sm btn-ghost", type: "button", style: "margin-top:10px", onclick: retry }, "تلاش دوباره") : null,
      ),
    );
  }

  function renderScreen() {
    const screen = currentScreen();
    state.screen = screen;
    if (screen === "admin" && !state.admin) {
      renderTopbar("more");
      renderNav("more");
      main().replaceChildren(el("div", { class: "section" },
        emptyState({ icon: "shield", title: "دسترسی نداری", text: "این صفحه فقط برای مالک ربات است.", actionLabel: "بازگشت", onAction: () => navigate("more") })
      ));
      return;
    }
    renderTopbar(screen);
    renderNav(screen);
    main().replaceChildren();

    if (state.error && screen !== "admin") {
      main().append(errorState(state.error, () => loadAll(true)));
      return;
    }
    if (!state.home || !state.settings) {
      main().append(el("div", { class: "section" }, skeletonList(4)));
      return;
    }

    const renderers = { assistant: renderAssistant, memory: renderMemory, voice: renderVoice, more: renderMore, admin: renderAdmin };
    const node = renderers[screen]();
    main().append(node);
    const heading = main().querySelector("h1, h2");
    if (heading) { heading.setAttribute("tabindex", "-1"); heading.focus({ preventScroll: true }); }
    window.scrollTo(0, 0);
  }

  /* ---------------- assistant ---------------- */
  function renderAssistant() {
    const user = tg && tg.initDataUnsafe && tg.initDataUnsafe.user;
    const name = user && (user.first_name || user.username);
    const voice = state.home.voice_service || {};
    const up = voice.status === "online";
    const recent = state.memories.slice(0, 2);
    const credits = typeof state.home.credits === "number" ? state.home.credits : null;

    const hero = el("section", { class: "hero" },
      el("div", { class: "spark", "aria-hidden": "true" }, icon("spark")),
      el("h2", { text: name ? "سلام " + name : "سلام" }),
      el("p", { text: "دستیار هوشمند تلگرام؛ حافظه، صدا، تصویر و تحقیق — همه در یک‌جا." }),
      el("div", { class: "hero-actions" },
        btn("ادامه گفتگو", { variant: "primary", icon: "chat", onClick: () => { if (tg && tg.close) tg.close(); else window.open(BOT_URL); } }),
        btn("ساخت صدا", { icon: "voice", onClick: () => navigate("voice") }),
        credits !== null ? el("button", { class: "chip", type: "button", onclick: buySheet }, "⭐ " + fmtNum(credits) + " اعتبار") : null,
      ),
    );

    const status = el("section", { class: "section" },
      el("div", { class: "row" },
        el("div", { class: "lead" }, icon("voice")),
        el("div", { class: "body" },
          el("span", { class: "title", text: "سرویس صوتی" }),
          el("span", { class: "sub", text: up ? "متصل و آماده" : "قطع است؛ مسیر متنی سالم است" }),
        ),
        el("div", { class: "trail" },
          pill(up ? "متصل" : "قطع", up ? "ok" : "bad"),
          up ? null : el("button", { class: "btn btn-icon btn-ghost", type: "button", "aria-label": "تلاش دوباره", onclick: () => loadAll(true) }, icon("refresh")),
        ),
      ),
    );

    const tiles = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "میان‌برها" })),
      el("div", { class: "grid-2" },
        tile("حافظه", "چیزهایی که یادم می‌ماند", "memory", () => navigate("memory")),
        tile("صدا", "متن فارسی به گفتار", "voice", () => navigate("voice")),
        tile("اسناد", "پرسش از فایل‌ها", "doc", () => botSheet("اسناد", "در ربات فایل PDF/TXT/DOCX بفرست، سپس از آن سؤال بپرس.")),
        tile("یادآور", "کارها را فراموش نکن", "bell", () => botSheet("یادآور", "در ربات بنویس «فردا ساعت ۹ …» یا /reminders را بزن.")),
      ),
    );

    const memories = el("section", { class: "section" },
      el("div", { class: "section-head" },
        el("h2", { text: "آخرین حافظه‌ها" }),
        el("button", { class: "link", type: "button", onclick: () => navigate("memory") }, "همه"),
      ),
      recent.length ? el("div", { class: "list" }, recent.map(memoryRow)) : emptyState({
        icon: "memory", title: "هنوز حافظه‌ای نیست", text: "یک نکته دربارهٔ خودت اضافه کن تا در پاسخ‌ها استفاده شود.",
        actionLabel: "افزودن حافظه", onAction: () => navigate("memory"),
      }),
    );

    const admin = state.admin ? el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "مدیریت" })),
      el("button", { class: "row row-btn", type: "button", onclick: () => navigate("admin") },
        el("div", { class: "lead" }, icon("shield")),
        el("div", { class: "body" },
          el("span", { class: "title", text: "پنل مدیریت" }),
          el("span", { class: "sub", text: "سلامت سرویس، مدل‌ها و گزارش اکشن‌ها" }),
        ),
        el("div", { class: "trail" }, icon("chevron")),
      ),
    ) : null;

    return el("div", null, onboardingCard(), hero, status, tiles, memories, admin);
  }

  function tile(title, sub, ico, onClick) {
    return el("button", { class: "tile", type: "button", onclick: onClick },
      el("div", { class: "lead" }, icon(ico)),
      el("b", { text: title }),
      el("span", { text: sub }),
    );
  }

  function botSheet(title, text) {
    sheet({
      title,
      sub: "این قابلیت داخل گفتگوی ربات انجام می‌شود.",
      content: el("div", { class: "alert" }, icon("spark"), el("div", { class: "grow", text })),
      confirmLabel: "باز کردن ربات",
      onConfirm: () => {
        if (tg && tg.openTelegramLink) tg.openTelegramLink(BOT_URL);
        else window.open(BOT_URL, "_blank");
      },
    });
  }

  function buySheet() {
    sheet({
      title: "خرید اعتبار",
      sub: "پرداخت با Telegram Stars انجام می‌شود و بلافاصله اعتبار اضافه می‌شود.",
      content: el("div", { class: "alert" }, icon("spark"),
        el("div", { class: "grow" },
          el("p", { style: "margin:0 0 6px", text: "بسته‌های موجود: ۵ / ۲۰ / ۶۰ اعتبار" }),
          el("p", { style: "margin:0", text: "تصویر، صدا و رونویسی هر کدام ۱ اعتبار مصرف می‌کنند." }),
        ),
      ),
      confirmLabel: "باز کردن /buy",
      onConfirm: () => openBotStart("buy"),
    });
  }

  function openBotStart(payload) {
    const url = BOT_URL + "?start=" + encodeURIComponent(payload);
    if (tg && tg.openTelegramLink) tg.openTelegramLink(url);
    else window.open(url, "_blank");
  }

  function onboardingCard() {
    if (localStorage.getItem("agenttg_onboarded") === "1") return null;
    const done = () => { localStorage.setItem("agenttg_onboarded", "1"); renderScreen(); };
    return el("section", { class: "card" },
      el("div", { class: "section-head" }, el("h2", { text: "شروع سریع" }), el("span", { class: "badge", text: "۳ گام" })),
      el("ol", { style: "margin:0;padding-inline-start:20px;color:var(--ink-2);font-size:13.5px" },
        el("li", { text: "با «ادامه گفتگو» به ربات برگرد و سؤالت را بپرس." }),
        el("li", { text: "در «حافظه» نکته‌های مهم دربارهٔ خودت را ذخیره کن." }),
        el("li", { text: "در «صدا» متن فارسی را به گفتار تبدیل کن." }),
      ),
      el("div", { class: "hero-actions", style: "margin-top:12px" },
        btn("شروع", { variant: "primary", onClick: done }),
        btn("رد کردن", { variant: "ghost", onClick: done }),
      ),
    );
  }

  /* ---------------- memory ---------------- */
  function memoryRow(fact) {
    return el("div", { class: "row" },
      el("div", { class: "lead" }, icon("memory")),
      el("div", { class: "body" },
        el("span", { class: "title", text: fact.text }),
        el("span", { class: "sub", text: fact.category || "عمومی" }),
      ),
      el("div", { class: "trail" },
        el("button", {
          class: "btn btn-icon btn-ghost", type: "button",
          "aria-label": "حذف حافظه",
          onclick: () => removeMemory(fact),
        }, icon("trash")),
      ),
    );
  }

  function filterMemories() {
    const q = state.memoryQuery.trim().toLowerCase();
    return state.memories.filter((m) => {
      if (state.memoryFilter !== "all" && (m.category || "عمومی") !== state.memoryFilter) return false;
      if (!q) return true;
      return (m.text + " " + (m.category || "")).toLowerCase().includes(q);
    });
  }

  function renderMemory() {
    const categories = ["all", ...Array.from(new Set(state.memories.map((m) => m.category || "عمومی")))];
    const filtered = filterMemories();

    const search = el("input", {
      class: "input", id: "memory-search", type: "search", placeholder: "جستجو در حافظه…", "aria-label": "جستجو در حافظه",
      value: state.memoryQuery,
      oninput: (e) => { state.memoryQuery = e.target.value; refreshMemoryList(); },
    });
    const chips = el("div", { class: "chips", role: "group", "aria-label": "دسته‌بندی" },
      categories.map((cat) => el("button", {
        class: "chip", type: "button", "aria-pressed": state.memoryFilter === cat ? "true" : "false",
        text: cat === "all" ? "همه" : cat,
        onclick: () => { state.memoryFilter = cat; renderScreen(); },
      })),
    );

    const list = el("div", { class: "list", id: "memory-list" });
    fillMemoryList(list, filtered);

    const box = el("div", null,
      el("div", { class: "section" },
        el("div", { class: "field" }, el("label", { for: "memory-search", text: "جستجو" }), search, chips),
      ),
      el("div", { class: "section" },
        el("div", { class: "section-head" },
          el("h2", { text: "حافظه‌ها" }),
          el("span", { class: "badge", text: fmtNum(filtered.length) }),
        ),
        list,
      ),
      el("button", { class: "fab", type: "button", "aria-label": "افزودن حافظه", onclick: openMemorySheet }, icon("plus")),
    );
    return box;
  }

  function fillMemoryList(container, rows) {
    container.replaceChildren();
    if (!state.memories.length) {
      container.append(emptyState({
        icon: "memory", title: "هنوز حافظه‌ای نیست",
        text: "بنویس چه چیزی را باید دربارهٔ تو به خاطر بسپارم.",
        actionLabel: "افزودن حافظه", onAction: openMemorySheet,
      }));
      return;
    }
    if (!rows.length) {
      container.append(emptyState({
        icon: "search", title: "نتیجه‌ای پیدا نشد",
        text: "عبارت جستجو یا دسته را تغییر بده.",
        actionLabel: "پاک‌کردن فیلتر", onAction: () => { state.memoryQuery = ""; state.memoryFilter = "all"; renderScreen(); },
      }));
      return;
    }
    for (const fact of rows) container.append(memoryRow(fact));
  }

  function refreshMemoryList() {
    const list = $("#memory-list");
    if (list) fillMemoryList(list, filterMemories());
  }

  function openMemorySheet() {
    const counter = el("div", { class: "counter", text: "۰ از ۵۰۰" });
    const area = el("textarea", {
      class: "textarea", id: "memory-text", maxlength: "500", placeholder: "مثلاً: قهوه را بدون شکر دوست دارم",
      "aria-label": "متن حافظه",
      oninput: (e) => {
        const n = e.target.value.length;
        counter.textContent = fmtNum(n) + " از ۵۰۰";
        counter.classList.toggle("warn", n > 450);
      },
    });
    let category = "عمومی";
    const chips = el("div", { class: "chips" },
      MEMORY_CATEGORIES.map((cat) => el("button", {
        class: "chip", type: "button", "aria-pressed": cat === category ? "true" : "false", text: cat,
        onclick: (e) => {
          category = cat;
          for (const chip of chips.children) chip.setAttribute("aria-pressed", chip === e.currentTarget ? "true" : "false");
        },
      })),
    );
    const save = async (close) => {
      const text = area.value.trim();
      if (!text) { toast("متن حافظه خالی است.", { type: "error" }); area.focus(); return; }
      if (state.addBusy) return;
      state.addBusy = true;
      const optimistic = { key: "tmp-" + Date.now(), text, category };
      state.memories.unshift(optimistic);
      close();
      renderScreen();
      try {
        const saved = await api("/api/webapp/memories", { method: "POST", body: { text, category } });
        const idx = state.memories.findIndex((m) => m.key === optimistic.key);
        if (idx >= 0) state.memories[idx] = saved;
        renderScreen();
        toast("حافظه ذخیره شد.", { type: "success" });
      } catch (err) {
        state.memories = state.memories.filter((m) => m.key !== optimistic.key);
        renderScreen();
        toast(humanError(err), { type: "error" });
      } finally {
        state.addBusy = false;
      }
    };
    sheet({
      title: "افزودن حافظه",
      sub: "این نکته در پاسخ‌های بعدی استفاده می‌شود.",
      content: el("div", null,
        el("div", { class: "field" }, el("label", { for: "memory-text", text: "متن حافظه" }), area, counter),
        el("div", { class: "field" }, el("label", { text: "دسته" }), chips),
      ),
      confirmLabel: "ذخیره",
      onConfirm: (close) => save(close),
    });
  }

  function removeMemory(fact) {
    if (String(fact.key).startsWith("tmp-")) return;
    confirmDialog({
      title: "حذف حافظه",
      body: "این حافظه از پاسخ‌های بعدی حذف می‌شود. می‌توانی تا چند ثانیه بازگردانی کنی.",
      preview: fact.text,
      confirmLabel: "حذف",
      danger: true,
    }).then((ok) => {
      if (!ok) return;
      const index = state.memories.findIndex((m) => m.key === fact.key);
      if (index < 0) return;
      state.memories.splice(index, 1);
      renderScreen();
      let undone = false;
      const timer = setTimeout(async () => {
        if (undone) return;
        try { await api("/api/webapp/memories/" + encodeURIComponent(fact.key), { method: "DELETE" }); }
        catch (err) {
          state.memories.splice(index, 0, fact);
          renderScreen();
          toast(humanError(err), { type: "error" });
        }
      }, 6000);
      toast("حافظه حذف شد.", {
        actionLabel: "بازگردانی",
        onAction: () => {
          undone = true;
          clearTimeout(timer);
          state.memories.splice(index, 0, fact);
          renderScreen();
        },
      });
    });
  }

  /* ---------------- voice ---------------- */
  function renderVoice() {
    const tabs = voiceTabs();
    if (state.voiceTab === "history") {
      if (!state.voiceHistoryLoaded) loadVoiceHistory();
      return el("div", null, tabs, renderVoiceHistory());
    }
    const counter = el("div", { class: "counter", text: fmtNum(state.voiceText.length) + " از ۶۰۰" });
    const area = el("textarea", {
      class: "textarea", id: "tts-text", maxlength: "600", placeholder: "متن فارسی را اینجا بنویس…",
      "aria-label": "متن برای تبدیل به صدا", value: state.voiceText,
      oninput: (e) => {
        state.voiceText = e.target.value;
        const n = e.target.value.length;
        counter.textContent = fmtNum(n) + " از ۶۰۰";
        counter.classList.toggle("warn", n > 540);
        const button = $("#tts-button");
        if (button) button.disabled = !e.target.value.trim() || state.ttsBusy;
      },
    });
    const model = el("select", {
      class: "select", "aria-label": "مدل صوتی",
      onchange: (e) => { state.voiceModel = e.target.value; },
    },
      el("option", { value: "mini", text: "Mini — سریع" }),
      el("option", { value: "lite", text: "Lite — باکیفیت‌تر" }),
    );
    model.value = state.voiceModel;
    const voice = el("select", {
      class: "select", "aria-label": "گوینده",
      onchange: (e) => { state.voiceVoice = e.target.value; },
    }, Object.entries(VOICE_LABELS).map(([value, label]) => el("option", { value, text: label })));
    voice.value = state.voiceVoice;

    const button = state.ttsBusy
      ? el("button", { class: "btn btn-danger btn-block", type: "button", onclick: () => { if (state.ttsAbort) state.ttsAbort.abort(); } }, icon("close"), "لغو ساخت")
      : el("button", {
          class: "btn btn-primary btn-block", type: "button", id: "tts-button",
          disabled: !state.voiceText.trim(),
          onclick: () => generateVoice(),
        }, icon("voice"), "ساخت صدا");

    const form = el("section", { class: "section" },
      el("div", { class: "card" },
        el("div", { class: "field" }, el("label", { for: "tts-text", text: "متن" }), area, counter),
        el("div", { class: "row-2" },
          el("div", { class: "field" }, el("label", { text: "مدل" }), model),
          el("div", { class: "field" }, el("label", { text: "گوینده" }), voice),
        ),
        button,
        el("p", { class: "small muted", style: "margin:10px 0 0", text: "فقط متن فارسی پشتیبانی می‌شود؛ ایموجی و کلمات لاتین حذف می‌شوند." }),
      ),
    );

    const result = state.lastVoice ? el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "آخرین نتیجه" })),
      el("div", { class: "player" },
        el("div", { class: "meta" },
          el("span", { text: (VOICE_LABELS[state.lastVoice.voice] || state.lastVoice.voice) + " · " + state.lastVoice.model }),
          el("span", { text: fmtBytes(state.lastVoice.size) }),
        ),
        el("audio", { controls: true, src: state.lastVoice.url, preload: "metadata" }),
        el("div", { class: "row-2", style: "margin-top:10px" },
          el("a", { class: "btn", href: state.lastVoice.url, download: "agenttg-voice.wav" }, icon("download"), "دانلود"),
          btn("پاک‌کردن", { variant: "ghost", onClick: () => { URL.revokeObjectURL(state.lastVoice.url); state.lastVoice = null; renderScreen(); } }),
        ),
      ),
    ) : null;

    return el("div", null, tabs, form, result);
  }

  function voiceTabs() {
    return el("div", { class: "segmented", role: "tablist", "aria-label": "بخش صدا" },
      el("button", {
        type: "button", role: "tab", "aria-selected": state.voiceTab === "create" ? "true" : "false",
        text: "ساخت صدا", onclick: () => { state.voiceTab = "create"; renderScreen(); },
      }),
      el("button", {
        type: "button", role: "tab", "aria-selected": state.voiceTab === "history" ? "true" : "false",
        text: "تاریخچهٔ من", onclick: () => { state.voiceTab = "history"; renderScreen(); },
      }),
    );
  }

  function renderVoiceHistory() {
    if (!state.voiceHistoryLoaded) return el("div", { class: "section" }, skeletonList(3));
    if (!state.voiceHistory.length) {
      return el("div", { class: "section" }, emptyState({
        icon: "voice", title: "هنوز صدایی نساخته‌ای",
        text: "از تب «ساخت صدا» یک نمونه بساز؛ اینجا فقط فایل‌های خودت نمایش داده می‌شوند.",
        actionLabel: "ساخت صدا", onAction: () => { state.voiceTab = "create"; renderScreen(); },
      }));
    }
    const player = state.playingVoice ? el("div", { class: "player" },
      el("div", { class: "meta" },
        el("span", { text: truncate(state.playingVoice.text, 70) }),
        el("span", { text: fmtDate(state.playingVoice.created) }),
      ),
      el("audio", { controls: true, autoplay: true, src: state.playingVoice.url, preload: "metadata" }),
    ) : null;
    const rows = state.voiceHistory.map((asset) => el("div", { class: "row" },
      el("div", { class: "lead" }, icon("voice")),
      el("div", { class: "body" },
        el("span", { class: "title", text: truncate(asset.text, 55) }),
        el("span", { class: "sub", text: `${fmtDate(asset.created)} · ${fmtNum(Math.round(asset.duration))} ثانیه · ${VOICE_LABELS[asset.voice] || asset.voice}` }),
      ),
      el("div", { class: "trail" },
        el("button", { class: "btn btn-icon btn-ghost", type: "button", "aria-label": "پخش", onclick: () => { state.playingVoice = asset; renderScreen(); } }, icon("play")),
        el("button", { class: "btn btn-icon btn-ghost", type: "button", "aria-label": "حذف", onclick: () => deleteVoice(asset) }, icon("trash")),
      ),
    ));
    return el("div", null, el("div", { class: "section" }, player), el("div", { class: "section" }, el("div", { class: "list" }, rows)));
  }

  async function loadVoiceHistory() {
    try {
      state.voiceHistory = await api("/api/webapp/voice-history");
      state.voiceHistoryLoaded = true;
      renderScreen();
    } catch (err) {
      toast(humanError(err), { type: "error" });
    }
  }

  function deleteVoice(asset) {
    confirmDialog({
      title: "حذف صدا",
      body: "این فایل از تاریخچهٔ تو حذف می‌شود.",
      preview: truncate(asset.text, 120),
      confirmLabel: "حذف",
      danger: true,
    }).then(async (ok) => {
      if (!ok) return;
      try {
        await api("/api/webapp/voice/" + encodeURIComponent(asset.id), { method: "DELETE" });
        state.voiceHistory = state.voiceHistory.filter((a) => a.id !== asset.id);
        if (state.playingVoice && state.playingVoice.id === asset.id) state.playingVoice = null;
        renderScreen();
        toast("صدا حذف شد.", { type: "success" });
      } catch (err) {
        toast(humanError(err), { type: "error" });
      }
    });
  }

  async function generateVoice() {
    const text = state.voiceText.trim();
    if (!text) { toast("متن خالی است.", { type: "error" }); return; }
    state.ttsBusy = true;
    renderScreen();
    state.ttsAbort = new AbortController();
    try {
      const response = await api("/api/webapp/tts", {
        method: "POST",
        body: { text, model: state.voiceModel, voice: state.voiceVoice },
        signal: state.ttsAbort.signal,
      });
      const blob = await response.blob();
      if (state.lastVoice) URL.revokeObjectURL(state.lastVoice.url);
      state.lastVoice = { url: URL.createObjectURL(blob), text, model: state.voiceModel, voice: state.voiceVoice, size: blob.size };
      state.voiceHistoryLoaded = false;
      state.voiceHistory = [];
      toast("صدا آماده شد.", { type: "success" });
    } catch (err) {
      if (err && err.name === "AbortError") toast("ساخت صدا لغو شد.");
      else toast(humanError(err), { type: "error" });
    } finally {
      state.ttsBusy = false;
      state.ttsAbort = null;
      renderScreen();
    }
  }

  /* ---------------- more ---------------- */
  function renderMore() {
    const s = state.settings;
    const modeRow = el("div", { class: "segmented", role: "tablist", "aria-label": "حالت پاسخ صوتی" },
      Object.entries(VOICE_MODES).map(([value, label]) => el("button", {
        type: "button", role: "tab", "aria-selected": s.voice_mode === value ? "true" : "false", text: label,
        onclick: () => setVoiceMode(value),
      })),
    );

    const ttsModel = el("select", {
      class: "select", "aria-label": "مدل صدای پیش‌فرض",
      onchange: (e) => saveTtsDefault("tts_model", e.target.value),
    },
      el("option", { value: "mini", text: "Mini — سریع" }),
      el("option", { value: "lite", text: "Lite — باکیفیت‌تر" }),
    );
    ttsModel.value = s.voice_model;
    const ttsVoice = el("select", {
      class: "select", "aria-label": "گویندهٔ پیش‌فرض",
      onchange: (e) => saveTtsDefault("tts_voice", e.target.value),
    }, Object.entries(VOICE_LABELS).map(([value, label]) => el("option", { value, text: label })));
    ttsVoice.value = s.voice_name;
    const ttsDefaults = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "پیش‌فرض‌های صدا" })),
      el("div", { class: "card" },
        el("p", { class: "card-sub", style: "margin:0 0 12px", text: "برای ساخت صدا در ربات و Mini App استفاده می‌شود." }),
        el("div", { class: "row-2" },
          el("div", { class: "field" }, el("label", { text: "مدل" }), ttsModel),
          el("div", { class: "field" }, el("label", { text: "گوینده" }), ttsVoice),
        ),
      ),
    );

    const langSelect = el("select", { class: "select", id: "assistant-language", "aria-label": "زبان پاسخ" },
      el("option", { value: "fa", text: "فارسی" }),
      el("option", { value: "en", text: "English" }),
    );
    langSelect.value = s.language || "fa";
    const personaName = el("input", {
      class: "input", id: "assistant-persona-name", type: "text", maxlength: "40",
      placeholder: "نام دستیار", "aria-label": "نام دستیار",
    });
    personaName.value = (s.persona && s.persona.name) || "";
    const personaTone = el("input", {
      class: "input", id: "assistant-persona-tone", type: "text", maxlength: "80",
      placeholder: "لحن دستیار", "aria-label": "لحن دستیار",
    });
    personaTone.value = (s.persona && s.persona.tone) || "";
    const mainModel = s.is_admin ? el("input", {
      class: "input ltr", id: "assistant-main-model", type: "text",
      placeholder: "provider:model", "aria-label": "مدل اصلی",
    }) : null;
    if (mainModel) mainModel.value = s.main_model || "";
    const assistant = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "دستیار" })),
      el("div", { class: "card" },
        el("div", { class: "row-2" },
          el("div", { class: "field" }, el("label", { text: "زبان پاسخ" }), langSelect),
          el("div", { class: "field" }, el("label", { text: "نام دستیار" }), personaName),
        ),
        el("div", { class: "field", style: "margin-top:10px" }, el("label", { text: "لحن دستیار" }), personaTone),
        mainModel ? el("div", { class: "field", style: "margin-top:10px" },
          el("label", { text: "مدل اصلی (فقط مالک)" }), mainModel,
        ) : null,
        el("div", { style: "margin-top:12px" },
          btn("ذخیرهٔ تنظیمات دستیار", { variant: "primary", block: true, onClick: saveAssistantSettings }),
        ),
      ),
    );

    const library = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "کتابخانه" })),
      el("div", { class: "list" },
        rowLink("یادآورها", "مدیریت کارهای زمان‌دار در ربات", "bell", () => botSheet("یادآورها", "در ربات /reminders را بزن یا بنویس «فردا ساعت ۹ …».")),
        rowLink("اسناد", "PDF/TXT/DOCX و پرسش از آن‌ها", "doc", () => botSheet("اسناد", "فایل را در ربات بفرست، سپس از آن سؤال بپرس. /docs فهرست را نشان می‌دهد.")),
        rowLink("استودیوی تصویر", "ساخت و ویرایش عکس", "image", () => botSheet("استودیوی تصویر", "در ربات /studio را بزن؛ ژانر، نور، نسبت و تعداد را تنظیم کن.")),
        rowLink("خلاصهٔ یوتیوب", "لینک یوتیوب را بفرست یا /youtube", "play", () => botSheet("خلاصهٔ یوتیوب", "لینک ویدیوی یوتیوب را در ربات بفرست یا /youtube را بزن؛ از زیرنویس خلاصهٔ فارسی با گزینه‌های کوتاه، کامل و زمان‌بندی‌شده ساخته می‌شود.")),
        rowLink("خرید اعتبار", "بسته‌های Telegram Stars", "spark", buySheet),
        rowLink("Inline", "پاسخ سریع در هر چت", "chat", () => botSheet("Inline", "در هر چتی بنویس @" + BOT_USERNAME + " و سؤالت را ادامه بده.")),
      ),
    );

    const data = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "داده و حریم خصوصی" })),
      el("div", { class: "list" },
        rowLink("خروجی حافظه", "دانلود JSON از حافظه‌های من", "download", exportMemories),
        rowLink("حریم خصوصی", "این داده‌ها کجا ذخیره می‌شوند؟", "shield", () => openPage("privacy")),
        rowLink("شرایط استفاده", "قواعد سرویس، اعتبار و پرداخت", "doc", () => openPage("terms")),
      ),
    );

    const about = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "درباره" })),
      el("div", { class: "card" },
        el("div", { class: "kv" }, el("span", { class: "k", text: "مدل اصلی" }), el("span", { class: "v ltr", text: s.main_model })),
        el("div", { class: "kv" }, el("span", { class: "k", text: "مدل صوتی" }), el("span", { class: "v", text: s.voice_model })),
        el("div", { class: "kv" }, el("span", { class: "k", text: "گوینده" }), el("span", { class: "v", text: VOICE_LABELS[s.voice_name] || s.voice_name })),
        el("div", { class: "kv" }, el("span", { class: "k", text: "پرسونا" }), el("span", { class: "v", text: s.persona ? s.persona.name : "—" })),
      ),
    );

    const admin = state.admin ? el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "مدیریت" })),
      rowLink("پنل مدیریت", "سلامت، مدل‌ها و audit", "shield", () => navigate("admin")),
    ) : null;

    return el("div", null,
      el("section", { class: "section" },
        el("div", { class: "section-head" }, el("h2", { text: "پاسخ صوتی" })),
        el("div", { class: "card" },
          el("p", { class: "card-sub", style: "margin:0 0 12px", text: "وقتی روشن باشد، ربات بعد از پاسخ متنی یک voice note هم می‌فرستد." }),
          modeRow,
        ),
      ),
      assistant, ttsDefaults, library, data, about, admin,
    );
  }

  function rowLink(title, sub, ico, onClick) {
    return el("button", { class: "row row-btn", type: "button", onclick: onClick },
      el("div", { class: "lead" }, icon(ico)),
      el("div", { class: "body" }, el("span", { class: "title", text: title }), el("span", { class: "sub", text: sub })),
      el("div", { class: "trail" }, icon("chevron")),
    );
  }

  async function setVoiceMode(mode) {
    const previous = state.settings.voice_mode;
    if (previous === mode) return;
    state.settings.voice_mode = mode;
    renderScreen();
    try {
      await api("/api/webapp/settings", { method: "POST", body: { voice_mode: mode } });
      toast("حالت پاسخ صوتی: " + VOICE_MODES[mode], { type: "success" });
    } catch (err) {
      state.settings.voice_mode = previous;
      renderScreen();
      toast(humanError(err), { type: "error" });
    }
  }

  async function saveTtsDefault(field, value) {
    const previous = state.settings[field];
    state.settings[field] = value;
    try {
      await api("/api/webapp/settings", { method: "POST", body: { [field]: value } });
      toast("پیش‌فرض صدا ذخیره شد.", { type: "success" });
    } catch (err) {
      state.settings[field] = previous;
      renderScreen();
      toast(humanError(err), { type: "error" });
    }
  }

  async function saveAssistantSettings() {
    const body = {};
    const langEl = document.getElementById("assistant-language");
    const nameEl = document.getElementById("assistant-persona-name");
    const toneEl = document.getElementById("assistant-persona-tone");
    const modelEl = document.getElementById("assistant-main-model");
    if (langEl) body.language = langEl.value;
    if (nameEl) body.persona_name = nameEl.value.trim();
    if (toneEl) body.persona_tone = toneEl.value.trim();
    if (modelEl && modelEl.value.trim()) body.main_model = modelEl.value.trim();
    try {
      await api("/api/webapp/settings", { method: "POST", body });
      state.settings = await api("/api/webapp/settings");
      renderScreen();
      toast("تنظیمات دستیار ذخیره شد.", { type: "success" });
    } catch (err) {
      toast(humanError(err), { type: "error" });
    }
  }

  function exportMemories() {
    const blob = new Blob([JSON.stringify(state.memories, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = el("a", { href: url, download: "agenttg-memories.json" });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("خروجی حافظه آماده شد.", { type: "success" });
  }

  function openPage(name) {
    const url = location.origin + "/" + name + ".html";
    if (tg && tg.openLink) tg.openLink(url);
    else window.open(url, "_blank", "noopener");
  }

  /* ---------------- admin ---------------- */
  function renderAdmin() {
    if (!state.dashboard) {
      const box = el("div", { class: "section" }, skeletonList(4));
      loadDashboard();
      return box;
    }
    const d = state.dashboard;
    const up = d.voice_service && d.voice_service.status === "online";
    const wdOk = typeof d.watchdog_age === "number" && d.watchdog_age < 180;

    const health = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "سلامت" })),
      el("div", { class: "grid-2" },
        statTile("سرویس صوتی", up ? "متصل" : "قطع", up ? "ok" : "bad"),
        statTile("مدل اصلی", d.models.main, ""),
        statTile("Uptime", fmtUptime(d.uptime_s), ""),
        statTile("Heartbeat ربات", d.heartbeat_age == null ? "—" : fmtNum(Math.round(d.heartbeat_age)) + " ثانیه", d.heartbeat_age != null && d.heartbeat_age < 60 ? "ok" : "bad"),
        statTile("Watchdog", wdOk ? "فعال" : "غیرفعال", wdOk ? "ok" : "bad"),
        statTile("کاربران", fmtNum((d.users.allowed || []).length) + " مجاز · " + fmtNum((d.users.admins || []).length) + " ادمین", ""),
      ),
      el("div", { class: "small muted", style: "margin-top:8px" }, "دامنه: ", el("span", { class: "ltr", text: d.public_url || "—" })),
    );

    const controls = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "کنترل" })),
      el("div", { class: "card" },
        el("div", { class: "row-2" },
          btn("ری‌استارت ربات", { variant: "primary", icon: "refresh", onClick: () => restartTarget("bot") }),
          btn("ری‌استارت Cilla", { icon: "voice", onClick: () => restartTarget("cilla") }),
        ),
        el("div", { style: "margin-top:10px" },
          btn("تهیهٔ بکاپ از دیتابیس‌ها", { icon: "download", block: true, onClick: runBackup }),
        ),
        state.adminBackup ? el("pre", { class: "logs", style: "margin-top:12px;max-height:150px", text: state.adminBackup }) : null,
        el("p", { class: "small muted", style: "margin:10px 0 0", text: "ری‌استارت ربات از طریق watchdog انجام می‌شود و ممکن است تا ۶۰ ثانیه طول بکشد." }),
      ),
    );

    const logs = adminLogsSection();
    const credits = adminCreditsSection();

    const usageData = d.usage || { days: 7, total_tokens: 0, total_cost: 0, by_model: [] };
    const usageCur = usageData.currency || "USD";
    const fmtCost = (v) => (usageCur === "IRT" ? fmtNum(Math.round(Number(v) || 0)) + " تومان" : "$" + Number(v || 0).toFixed(4));
    const usageSection = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "مصرف ۷ روز اخیر" })),
      el("div", { class: "grid-2" },
        statTile("گفتگوها", fmtNum(d.conversations || 0), ""),
        statTile("توکن‌ها", fmtNum(usageData.total_tokens || 0), ""),
        statTile("هزینهٔ تخمینی", fmtCost(usageData.total_cost), ""),
      ),
      (usageData.by_model && usageData.by_model.length)
        ? el("div", { class: "list", style: "margin-top:10px" }, usageData.by_model.map((row) => el("div", { class: "row" },
            el("div", { class: "body" },
              el("span", { class: "title ltr", text: row.model }),
              el("span", { class: "sub", text: "ورودی " + fmtNum(row.input_tokens) + " · خروجی " + fmtNum(row.output_tokens) }),
            ),
            el("div", { class: "trail" }, el("span", { class: "badge", text: fmtCost(row.cost) })),
          )))
        : el("div", { class: "small muted", style: "margin-top:10px", text: "هنوز مصرفی ثبت نشده است." }),
    );

    const mcp = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "سرورهای MCP" })),
      el("div", { class: "chips" }, (d.mcp_servers || []).map((name) => el("span", { class: "chip ltr", text: name }))),
    );
    const audit = el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "آخرین اکشن‌ها" })),
      (d.audit && d.audit.length) ? el("div", { class: "list" }, d.audit.map(auditRow)) : emptyState({ icon: "shield", title: "اکشنی ثبت نشده", text: "گزارش اکشن‌های حساس اینجا نمایش داده می‌شود." }),
    );
    return el("div", null, health, usageSection, controls, logs, credits, mcp, audit);
  }

  function fmtUptime(seconds) {
    const s = Math.max(0, Math.round(Number(seconds) || 0));
    if (s < 60) return fmtNum(s) + " ثانیه";
    if (s < 3600) return fmtNum(Math.floor(s / 60)) + " دقیقه";
    if (s < 86400) return fmtNum(Math.floor(s / 3600)) + " ساعت";
    return fmtNum(Math.floor(s / 86400)) + " روز";
  }

  function restartTarget(target) {
    const labels = { bot: "ربات", cilla: "سرویس صوتی Cilla", all: "ربات و Cilla" };
    confirmDialog({
      title: "ری‌استارت " + labels[target],
      body: "درخواست به watchdog ارسال می‌شود. در صورت ری‌استارت ربات، Mini App چند لحظه قطع می‌شود و بعد از بالا آمدن دوباره باز می‌شود.",
      confirmLabel: "ری‌استارت",
      danger: true,
    }).then(async (ok) => {
      if (!ok) return;
      try {
        const res = await api("/api/webapp/admin/restart", { method: "POST", body: { target } });
        toast(res.message || "درخواست ثبت شد.", { type: "success", duration: 7000 });
      } catch (err) {
        toast(humanError(err), { type: "error" });
      }
    });
  }

  async function runBackup() {
    toast("در حال تهیهٔ بکاپ…", { duration: 2000 });
    try {
      const res = await api("/api/webapp/admin/backup", { method: "POST", body: {} });
      state.adminBackup = (res.lines || []).join("\n");
      renderScreen();
      toast("بکاپ با موفقیت ساخته شد.", { type: "success" });
    } catch (err) {
      toast(humanError(err), { type: "error" });
    }
  }

  function adminLogsSection() {
    const sources = [["agenttg", "لاگ ربات"], ["watchdog", "Watchdog"], ["bot", "خطای ربات"]];
    const tabs = el("div", { class: "chips" },
      sources.map(([key, label]) => el("button", {
        class: "chip", type: "button", "aria-pressed": state.adminLogSource === key ? "true" : "false", text: label,
        onclick: () => { state.adminLogSource = key; state.adminLogs = null; loadAdminLogs(key); renderScreen(); },
      })),
    );
    const body = state.adminLogs === null
      ? el("div", { class: "small muted", text: "برای مشاهده، منبع را انتخاب کن." })
      : state.adminLogs.length
        ? el("pre", { class: "logs", text: state.adminLogs.join("\n") })
        : el("div", { class: "small muted", text: "لاگی برای نمایش نیست." });
    return el("section", { class: "section" },
      el("div", { class: "section-head" },
        el("h2", { text: "لاگ‌ها" }),
        el("button", { class: "link", type: "button", onclick: () => loadAdminLogs(state.adminLogSource) }, "به‌روزرسانی"),
      ),
      tabs,
      el("div", { style: "margin-top:10px" }, body),
    );
  }

  async function loadAdminLogs(source) {
    try {
      const res = await api("/api/webapp/admin/logs?source=" + encodeURIComponent(source) + "&lines=120");
      state.adminLogs = res.lines || [];
      state.adminLogSource = source;
      renderScreen();
    } catch (err) {
      toast(humanError(err), { type: "error" });
    }
  }

  function adminCreditsSection() {
    const rows = state.adminCredits.length
      ? el("div", { class: "list" }, state.adminCredits.map((row) => el("div", { class: "row" },
          el("div", { class: "lead" }, icon("spark")),
          el("div", { class: "body" },
            el("span", { class: "title ltr", text: String(row.user_id) }),
            el("span", { class: "sub", text: "موجودی اعتبار" }),
          ),
          el("div", { class: "trail" }, el("span", { class: "badge", text: "⭐ " + fmtNum(row.credits) })),
        )))
      : el("div", { class: "small muted", text: "کاربری در لیست مجاز/ادمین نیست." });

    const uidInput = el("input", { class: "input ltr", type: "number", placeholder: "user id", "aria-label": "شناسهٔ کاربر" });
    const amountInput = el("input", { class: "input ltr", type: "number", min: "1", max: "10000", placeholder: "مقدار", "aria-label": "مقدار اعتبار" });
    const reasonInput = el("input", { class: "input", type: "text", placeholder: "دلیل (اختیاری)", "aria-label": "دلیل" });
    const add = async () => {
      const user_id = uidInput.value.trim();
      const amount = amountInput.value.trim();
      if (!user_id || !amount) { toast("شناسه و مقدار اعتبار را وارد کن.", { type: "error" }); return; }
      try {
        const res = await api("/api/webapp/admin/credits", { method: "POST", body: { user_id, amount, reason: reasonInput.value.trim() } });
        toast("اعتبار اضافه شد. موجودی: " + fmtNum(res.credits), { type: "success" });
        await loadDashboard(true);
      } catch (err) {
        toast(humanError(err), { type: "error" });
      }
    };
    return el("section", { class: "section" },
      el("div", { class: "section-head" }, el("h2", { text: "اعتبار کاربران" })),
      el("div", { class: "card" },
        rows,
        el("hr", { class: "divider" }),
        el("div", { class: "field" }, el("label", { text: "افزودن اعتبار دستی" }),
          el("div", { class: "row-2" }, uidInput, amountInput),
        ),
        el("div", { class: "field" }, reasonInput),
        btn("افزودن اعتبار", { variant: "primary", block: true, onClick: add }),
      ),
    );
  }

  function statTile(label, value, tone) {
    return el("div", { class: "card" },
      el("div", { class: "small muted", text: label }),
      el("div", { style: "font-weight:800;font-size:17px;margin-top:4px", text: value }),
      tone ? el("div", { style: "margin-top:6px" }, pill(tone === "ok" ? "سالم" : "نیازمند بررسی", tone)) : null,
    );
  }

  function auditRow(row) {
    const resultTone = row.result === "done" ? "ok" : row.result === "failed" ? "bad" : "warn";
    const resultFa = { done: "انجام شد", denied: "رد شد", expired: "منقضی", failed: "خطا", no_approver: "بدون تأییدکننده" }[row.result] || row.result;
    return el("div", { class: "row" },
      el("div", { class: "lead" }, icon("shield")),
      el("div", { class: "body" },
        el("span", { class: "title", text: ACTION_FA[row.action] || row.action }),
        el("span", { class: "sub" },
          el("span", { class: "ltr", text: row.target || "—" }),
          " · ",
          row.ts ? relTime(row.ts) : "",
        ),
      ),
      el("div", { class: "trail" }, pill(resultFa, resultTone)),
    );
  }

  async function loadDashboard() {
    try {
      const [status, credits] = await Promise.all([
        api("/api/webapp/admin/status"),
        api("/api/webapp/admin/credits").catch(() => []),
      ]);
      state.dashboard = status;
      state.adminCredits = credits;
      renderScreen();
    } catch (err) {
      state.dashboard = null;
      main().replaceChildren(errorState(err, loadDashboard));
    }
  }

  /* ---------------- boot ---------------- */
  function showFatal(message) {
    $("#boot").hidden = true;
    $("#app").hidden = false;
    renderTopbar("assistant");
    $("#bottomnav").replaceChildren();
    main().replaceChildren(el("div", { class: "section" },
      emptyState({ icon: "shield", title: "Mini App در دسترس نیست", text: message, actionLabel: "باز کردن ربات", onAction: () => window.open(BOT_URL, "_blank") })
    ));
  }

  async function loadAll(refresh = false) {
    if (!tg || !tg.initData) {
      showFatal("این صفحه باید از داخل تلگرام و از دکمهٔ پنل باز شود.");
      return;
    }
    if (refresh) state.dashboard = null;
    try {
      const [home, settings] = await Promise.all([
        api("/api/webapp/home"),
        api("/api/webapp/settings"),
      ]);
      state.home = home;
      state.settings = settings;
      state.admin = !!home.is_admin;
      try { state.memories = await api("/api/webapp/memories"); } catch { state.memories = []; }
      state.error = null;
    } catch (err) {
      state.error = err;
    }
    $("#boot").hidden = true;
    $("#app").hidden = false;
    renderScreen();
  }

  function boot() {
    applyTheme();
    if (tg) {
      try { tg.ready(); } catch { /* ignore */ }
      try { tg.expand(); } catch { /* ignore */ }
      try { tg.onEvent("themeChanged", applyTheme); } catch { /* ignore */ }
      const user = tg.initDataUnsafe && tg.initDataUnsafe.user;
      if (user && user.language_code && user.language_code !== "fa") {
        // Keep Persian UI intentionally; the bot is Persian-first.
      }
    }
    window.addEventListener("hashchange", renderScreen);
    if (tg && tg.BackButton) {
      tg.BackButton.onClick(() => {
        if (currentScreen() !== "assistant") navigate("assistant");
      });
    }
    loadAll();
  }

  boot();
})();
