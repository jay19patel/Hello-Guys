/* Hello-Guys Progressive HTMX + Module Switcher + Bell Tabs + Display Prefs + Cmd+K + SSE */
(function () {
  const DISPLAY_KEY = "hg-display";

  function readDisplay() {
    try {
      return JSON.parse(localStorage.getItem(DISPLAY_KEY) || "{}");
    } catch (_) {
      return {};
    }
  }

  function applyDisplay(pref) {
    const d = pref || readDisplay();
    const theme = d.theme === "light" ? "light" : "dark";
    const expanded = d.sidebarExpanded !== false;
    document.documentElement.classList.toggle("dark", theme === "dark");
    document.documentElement.classList.toggle("sidebar-expanded", expanded);
    document.documentElement.dataset.density = "comfortable";

    document.querySelectorAll("[data-display-theme]").forEach((btn) => {
      const active = btn.getAttribute("data-display-theme") === theme;
      btn.style.background = active ? "var(--surface-1)" : "transparent";
      btn.style.color = active ? "var(--text-primary)" : "var(--text-muted)";
      btn.style.fontWeight = active ? "600" : "500";
    });
  }

  window.toggleSidebarExpand = function () {
    const next = !document.documentElement.classList.contains("sidebar-expanded");
    hideSidebarTooltip();
    window.setDisplayPref("sidebarExpanded", next);
  };

  function hideSidebarTooltip() {
    const tip = document.getElementById("hg-sb-tooltip");
    if (tip) {
      tip.classList.remove("visible");
      tip.style.transform = "";
    }
  }

  function showSidebarTooltip(el, forceTip) {
    if (!forceTip && window.innerWidth < 1024) return;
    if (!forceTip && document.documentElement.classList.contains("sidebar-expanded")) return;
    const text = el?.getAttribute(forceTip ? "data-tip" : "data-sb-tip");
    const tip = document.getElementById("hg-sb-tooltip");
    if (!text || !tip) return;
    const rect = el.getBoundingClientRect();
    tip.textContent = text;
    if (el.closest("#app-sidebar")) {
      tip.style.left = `${Math.round(rect.right + 10)}px`;
      tip.style.top = `${Math.round(rect.top + rect.height / 2)}px`;
      tip.style.transform = "translateY(-50%)";
    } else {
      tip.style.left = `${Math.round(rect.left + rect.width / 2)}px`;
      tip.style.top = `${Math.round(rect.bottom + 8)}px`;
      tip.style.transform = "translateX(-50%)";
    }
    tip.classList.add("visible");
  }

  document.addEventListener("mouseover", (e) => {
    const tipTarget = e.target.closest("[data-tip]");
    if (tipTarget) {
      showSidebarTooltip(tipTarget, true);
      return;
    }
    const sbTarget = e.target.closest("#app-sidebar [data-sb-tip]");
    if (sbTarget) showSidebarTooltip(sbTarget, false);
    else hideSidebarTooltip();
  });
  document.addEventListener("mouseout", (e) => {
    const from = e.target.closest("[data-tip], #app-sidebar [data-sb-tip]");
    if (from && !from.contains(e.relatedTarget)) hideSidebarTooltip();
  });
  document.addEventListener("focusin", (e) => {
    const tipTarget = e.target.closest("[data-tip]");
    if (tipTarget) {
      showSidebarTooltip(tipTarget, true);
      return;
    }
    const sbTarget = e.target.closest("#app-sidebar [data-sb-tip]");
    if (sbTarget) showSidebarTooltip(sbTarget, false);
  });
  document.addEventListener("focusout", (e) => {
    if (e.target.closest("[data-tip], #app-sidebar [data-sb-tip]")) hideSidebarTooltip();
  });

  window.setDisplayPref = function (key, val) {
    const next = { ...readDisplay(), [key]: val };
    try {
      localStorage.setItem(DISPLAY_KEY, JSON.stringify(next));
    } catch (_) {}
    applyDisplay(next);
    if (key === "theme") initCharts();
  };

  window.toggleHubTheme = function () {
    const nextTheme = document.documentElement.classList.contains("dark") ? "light" : "dark";
    window.setDisplayPref("theme", nextTheme);
  };

  window.toggleMobileNav = function (open) {
    document.getElementById("app-sidebar")?.classList.toggle("mobile-open", open);
    document.getElementById("mobile-nav-backdrop")?.classList.toggle("open", open);
  };

  window.switchBellTab = function (tabName) {
    const nTab = document.getElementById("bell-tab-notifications");
    const fTab = document.getElementById("bell-tab-followups");
    const nBox = document.getElementById("bell-body-notifications");
    const fBox = document.getElementById("bell-body-followups");
    const activeCls = ["bg-subtle", "text-ink", "font-semibold"];
    const idleCls = ["text-muted", "hover:text-ink"];
    if (nTab) {
      activeCls.forEach((c) => nTab.classList.toggle(c, tabName === "notifications"));
      idleCls.forEach((c) => nTab.classList.toggle(c, tabName !== "notifications"));
    }
    if (fTab) {
      activeCls.forEach((c) => fTab.classList.toggle(c, tabName === "followups"));
      idleCls.forEach((c) => fTab.classList.toggle(c, tabName !== "followups"));
    }
    if (nBox) nBox.style.display = tabName === "notifications" ? "block" : "none";
    if (fBox) fBox.style.display = tabName === "followups" ? "block" : "none";
  };

  async function loadBellData() {
    const nBox = document.getElementById("bell-body-notifications");
    const fBox = document.getElementById("bell-body-followups");
    const note = (text) => `<div class="px-4 py-6 text-center text-[13px] text-muted">${text}</div>`;
    [nBox, fBox].forEach((box) => { if (box && !box.innerHTML.trim()) box.innerHTML = note("Loading…"); });
    try {
      const [nRes, fRes] = await Promise.all([
        fetch("/api/v1/notifications?page_size=8", { credentials: "same-origin" }),
        fetch("/api/v1/follow-ups?status_filter=pending&page_size=8", { credentials: "same-origin" }),
      ]);
      // A 401 body has no items; without this the drawer would claim "all caught up".
      if (!nRes.ok || !fRes.ok) throw new Error(`HTTP ${nRes.status}/${fRes.status}`);
      const nData = await nRes.json();
      const fData = await fRes.json();

      if (nBox) {
        const items = nData.items || [];
        nBox.innerHTML = items.length
          ? items
              .map(
                (item) => `<a href="${escapeHtml(item.url || "/my-day/notifications")}" hx-boost="true" class="flex items-start justify-between gap-3 px-4 py-3 hover:bg-subtle/60 transition-colors ${item.is_read ? "" : "bg-accent/[0.04]"}">
                  <div class="min-w-0 flex-1">
                    <div class="text-[13px] ${item.is_read ? "font-medium" : "font-semibold"} text-ink truncate">${escapeHtml(item.title)}</div>
                    <div class="text-[11.5px] text-muted truncate mt-0.5">${escapeHtml(item.body || item.category)}</div>
                  </div>
                  <span class="pill shrink-0 ${item.is_read ? "bg-subtle text-muted" : "bg-accent-soft text-accent"}">${escapeHtml(item.category)}</span>
                </a>`,
              )
              .join("")
          : '<div class="px-4 py-6 text-center text-[13px] text-muted">You are all caught up.</div>';
      }

      if (fBox) {
        const items = fData.items || [];
        fBox.innerHTML = items.length
          ? items
              .map(
                (fu) => `<div class="flex items-center justify-between gap-3 px-4 py-3 hover:bg-subtle/60 transition-colors">
                  <a href="${escapeHtml(fu.related_url || "/my-day/follow-ups")}" hx-boost="true" class="min-w-0 flex-1">
                    <div class="text-[13px] font-semibold text-ink truncate">${escapeHtml(fu.title)}</div>
                    <div class="text-[11.5px] text-muted truncate mt-0.5">${escapeHtml(fu.priority)} · ${escapeHtml(fu.source || "manual")}</div>
                  </a>
                  <button type="button" class="btn btn-ghost btn-sm shrink-0" onclick="bellFollowupDone(${fu.id})" aria-label="Complete follow-up"><i class="fa-solid fa-check text-[11px]"></i></button>
                </div>`,
              )
              .join("")
          : '<div class="px-4 py-6 text-center text-[13px] text-muted">No pending follow-ups.</div>';
      }
    } catch (_) {
      [nBox, fBox].forEach((box) => { if (box) box.innerHTML = note("Could not load. Refresh the page and try again."); });
    }
  }
  window.loadBellDrawer = loadBellData;

  window.bellFollowupDone = async function (id) {
    await fetch(`/api/v1/follow-ups/${id}/action`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ action: "done" }),
    });
    loadBellData();
    window.showToast("Follow-up completed", "", "ok");
  };

  window.bellMarkAllRead = async function () {
    await fetch("/api/v1/notifications/read", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ ids: null }),
    });
    const badge = document.getElementById("notif-badge-count");
    if (badge) {
      badge.textContent = "0";
      badge.style.display = "none";
    }
    loadBellData();
  };

  window.showToast = function (title, detail, tone) {
    const stack = document.getElementById("toast-stack");
    if (!stack) return;
    const el = document.createElement("div");
    el.className = "cred-enter rounded-xl border border-line bg-surface px-4 py-3 shadow-card text-[13px] transition-opacity duration-200";
    const colorClass = tone === "bad" ? "text-bad" : tone === "ok" ? "text-ok" : "text-accent";
    el.innerHTML = `<div class="font-semibold ${colorClass}">${escapeHtml(title)}</div>${
      detail ? `<div class="text-[11.5px] text-muted mt-0.5">${escapeHtml(detail)}</div>` : ""
    }`;
    stack.appendChild(el);
    setTimeout(() => { el.style.opacity = "0"; setTimeout(() => el.remove(), 200); }, 4200);
  };

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setProgress(active) {
    document.getElementById("nav-progress")?.classList.toggle("active", active);
  }

  // Smooth HTMX Boost Engine: swaps #app-main inside same module, or #page-root when switching modules/Hub!
  async function executeHx(url, options, pushHistory) {
    const targetSel = options.target || "#app-main";
    const swapMode = options.swap || "innerHTML";

    setProgress(true);
    document.querySelectorAll(".popover-panel.open, .palette-popover.open").forEach((el) => el.classList.remove("open"));
    try {
      const headers = new Headers(options.headers || {});
      headers.set("HX-Request", "true");

      const resp = await fetch(url, {
        method: options.method || "GET",
        body: options.body || undefined,
        headers,
        credentials: "same-origin",
      });

      const hxRedirect = resp.headers.get("hx-redirect");
      if (hxRedirect) {
        if (options.followHxBoost !== false) {
          return executeHx(hxRedirect, { method: "GET", target: "#page-root" }, true);
        }
        window.location.href = hxRedirect;
        return;
      }
      if (resp.redirected) {
        window.location.href = resp.url;
        return;
      }

      const html = await resp.text();
      // API-style JSON errors (403, 409, 422…) become a toast instead of raw JSON in the page.
      if (!resp.ok && (resp.headers.get("content-type") || "").includes("application/json")) {
        let msg = `Request failed (${resp.status})`;
        try {
          const err = JSON.parse(html).error || {};
          msg = err.message || msg;
          const first = Array.isArray(err.details) ? err.details[0] : null;
          if (first && first.msg) msg = `${msg} ${first.loc?.slice(-1)[0] || ""}: ${first.msg}`;
        } catch (_e) { /* keep generic message */ }
        window.showToast(resp.status === 403 ? "Not allowed" : "Could not save", msg, "bad");
        return;
      }
      const doc = new DOMParser().parseFromString(html, "text/html");
      if (doc.title) document.title = doc.title;

      const curRoot = document.getElementById("page-root");
      const nextRoot = doc.getElementById("page-root");
      const curModule = curRoot?.dataset.module || "";
      const nextModule = nextRoot?.dataset.module || "";

      let swappedRoot = null;
      // Switching between Hub <-> Module or across different modules updates sidebar + module pill bar seamlessly!
      if ((targetSel === "#page-root" || curModule !== nextModule) && curRoot && nextRoot) {
        curRoot.innerHTML = nextRoot.innerHTML;
        curRoot.dataset.module = nextModule;
        swappedRoot = curRoot;
      } else {
        const targetEl = document.querySelector(targetSel);
        if (!targetEl) {
          window.location.href = url;
          return;
        }
        let content = html;
        if (targetSel === "#app-main") {
          const mainNode = doc.querySelector("#app-main");
          if (mainNode) content = mainNode.innerHTML;
          const nextSidebar = doc.getElementById("app-sidebar");
          const curSidebar = document.getElementById("app-sidebar");
          if (nextSidebar && curSidebar) curSidebar.innerHTML = nextSidebar.innerHTML;
        }
        if (swapMode === "outerHTML") {
          targetEl.outerHTML = content;
        } else {
          targetEl.innerHTML = content;
          swappedRoot = targetEl;
        }
      }

      const finalUrl = options.pushUrl || (pushHistory ? url : null);
      if (finalUrl) window.history.pushState({ hxUrl: finalUrl }, "", finalUrl);

      // AlpineJS v3 auto-initializes inserted DOM nodes via MutationObserver; avoid calling initTree twice.
      applyDisplay();
      initCharts();
      restoreSettingsTab();
      window.refreshHubAiStatus();
      window.HGLiveMeeting?.wireHeaderControls();
      window.toggleMobileNav(false);
      if (targetSel === "#app-main" || targetSel === "#page-root") window.scrollTo({ top: 0, behavior: "instant" });

      const toastMsg = resp.headers.get("hx-toast");
      if (toastMsg) window.showToast(toastMsg, "", resp.ok ? "ok" : "bad");
    } catch (err) {
      window.showToast("Request failed", String(err), "bad");
    } finally {
      setProgress(false);
    }
  }

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".popover-anchor") && !e.target.closest(".sidebar-footer")) {
      document.querySelectorAll(".popover-panel.open, .palette-popover.open").forEach((el) => el.classList.remove("open"));
    }

    const link = e.target.closest("a[href]");
    if (link && link.hasAttribute("hx-boost") && !e.metaKey && !e.ctrlKey && !e.shiftKey) {
      const href = link.getAttribute("href");
      if (href && href.startsWith("/") && !href.startsWith("/api/")) {
        e.preventDefault();
        executeHx(href, { method: "GET", target: link.getAttribute("hx-target") || "#app-main" }, true);
        return;
      }
    }

    const btn = e.target.closest("[hx-post], [hx-delete], [hx-get]");
    if (!btn || btn.tagName === "FORM") return;
    const confirmMsg = btn.getAttribute("hx-confirm");
    if (confirmMsg && !window.confirm(confirmMsg)) return;

    const method = btn.hasAttribute("hx-delete") ? "DELETE" : btn.hasAttribute("hx-post") ? "POST" : "GET";
    const url = btn.getAttribute("hx-delete") || btn.getAttribute("hx-post") || btn.getAttribute("hx-get");
    if (!url) return;
    e.preventDefault();
    const done = markBusy(btn);
    executeHx(
      url,
      {
        method,
        target: btn.getAttribute("hx-target") || "#app-main",
        swap: btn.getAttribute("hx-swap") || "innerHTML",
        pushUrl: btn.getAttribute("hx-push-url"),
      },
      false,
    ).finally(done);
  });

  document.addEventListener("submit", (e) => {
    const form = e.target.closest("form[hx-post], form[hx-get]");
    if (!form) return;
    e.preventDefault();
    const confirmMsg = e.submitter?.getAttribute("hx-confirm") || form.getAttribute("hx-confirm");
    if (confirmMsg && !window.confirm(confirmMsg)) return;
    const method = form.hasAttribute("hx-post") ? "POST" : "GET";
    let url = form.getAttribute("hx-post") || form.getAttribute("hx-get");
    if (!url) return;

    const formData = new FormData(form, e.submitter || undefined);
    let body;
    if (method === "GET") {
      const qs = new URLSearchParams(formData).toString();
      url = qs ? `${url.split("?")[0]}?${qs}` : url;
    } else {
      body = formData;
    }

    const done = markBusy(form); // after FormData, so the clicked button's value is still sent
    executeHx(
      url,
      {
        method,
        body,
        target: form.getAttribute("hx-target") || "#app-main",
        swap: form.getAttribute("hx-swap") || "innerHTML",
        pushUrl: form.getAttribute("hx-push-url") === "false" ? null : method === "GET" ? url : form.getAttribute("hx-push-url"),
      },
      false,
    ).finally(done);
  });

  window.addEventListener("popstate", () => {
    executeHx(window.location.href, { method: "GET", target: "#page-root" }, false);
  });

  // Cmd+K Search Modal
  let searchReturnFocus = null;
  window.openSearchModal = function () {
    const modal = document.getElementById("search-modal");
    const input = document.getElementById("search-modal-input");
    if (!modal) return;
    searchReturnFocus = document.activeElement;
    modal.classList.remove("hidden");
    modal.classList.add("flex");
    if (input) {
      input.value = "";
      setTimeout(() => input.focus(), 20);
    }
  };
  window.closeSearchModal = function () {
    const modal = document.getElementById("search-modal");
    if (!modal || modal.classList.contains("hidden")) return;
    modal.classList.add("hidden");
    modal.classList.remove("flex");
    searchReturnFocus?.focus?.();
    searchReturnFocus = null;
  };

  let searchTimer = null;
  document.addEventListener("input", (e) => {
    if (e.target?.id !== "search-modal-input") return;
    const q = e.target.value.trim();
    const out = document.getElementById("search-modal-results");
    if (!out) return;
    clearTimeout(searchTimer);
    if (!q) {
      out.innerHTML = '<div class="p-4 text-[13px] text-muted">Type to search CRM, follow-ups, projects, CMS, and briefs...</div>';
      return;
    }
    searchTimer = setTimeout(async () => {
      try {
        const res = await fetch(`/api/v1/search?q=${encodeURIComponent(q)}&limit=5`, { credentials: "same-origin" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const hits = await res.json();
        if (!Array.isArray(hits) || hits.length === 0) {
          out.innerHTML = '<div class="p-4 text-[13px] text-muted">No matching records found.</div>';
          return;
        }
        out.innerHTML = hits
          .map(
            (h) => `<a class="flex items-center justify-between gap-3 px-4 py-3 hover:bg-subtle/60 transition-colors" href="${escapeHtml(h.url)}" hx-boost="true" onclick="closeSearchModal()">
              <div class="min-w-0 flex-1"><div class="text-[13px] font-semibold text-ink truncate">${escapeHtml(h.title)}</div><div class="text-[11.5px] text-muted truncate">${escapeHtml(h.subtitle)}</div></div>
              <span class="pill bg-subtle text-muted shrink-0">${escapeHtml(h.module)}</span>
            </a>`,
          )
          .join("");
      } catch (_) {
        out.innerHTML = '<div class="p-4 text-[13px] text-muted">Search failed. Refresh the page and try again.</div>';
      }
    }, 160);
  });

  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      const modal = document.getElementById("search-modal");
      if (modal && !modal.classList.contains("hidden")) window.closeSearchModal();
      else window.openSearchModal();
    } else if (e.key === "Escape") {
      window.closeSearchModal();
    }
  });

  // Live Notification SSE
  function startNotificationsSse() {
    if (!document.getElementById("notif-badge-count")) return;
    try {
      const es = new EventSource("/api/v1/notifications/stream", { withCredentials: true });
      // The server sends named events, so onmessage would never fire.
      es.addEventListener("notification.created", (ev) => {
        try {
          const data = JSON.parse(ev.data || "{}").payload || {};
          if (data.title) window.showToast("New Notification", data.title, "ok");
          const badge = document.getElementById("notif-badge-count");
          if (badge) {
            const next = (parseInt(badge.textContent || "0", 10) || 0) + 1;
            badge.textContent = String(next);
            badge.style.display = "inline-flex";
          }
        } catch (_) {}
      });
    } catch (_) {}
  }

  window.sendAgentMessage = async function (e, threadId) {
    e.preventDefault();
    const form = e.target;
    const input = form.querySelector('textarea[name="content"], input[name="content"]');
    const btn = form.querySelector('button[type="submit"]');
    const box = document.getElementById("chat-messages");
    const statusEl = document.getElementById("agent-run-status");
    const text = (input?.value || "").trim();
    if (!text || !threadId) return;

    if (input) input.value = "";
    if (btn) btn.disabled = true;
    if (box) {
      const userDiv = document.createElement("div");
      userDiv.className = "bubble bubble-user";
      userDiv.textContent = text;
      box.appendChild(userDiv);
      box.scrollTop = box.scrollHeight;
    }
    if (statusEl) statusEl.textContent = "Agent thinking...";

    try {
      const resp = await fetch(`/api/v1/ai/threads/${encodeURIComponent(threadId)}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ content: text }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        const msg = data?.error?.message || data?.detail || `HTTP ${resp.status}`;
        window.showToast("Agent Error", msg, "bad");
        if (statusEl) statusEl.textContent = msg;
        return;
      }
      if (data.reply && box) {
        const aiDiv = document.createElement("div");
        aiDiv.className = "bubble bubble-assistant";
        aiDiv.textContent = data.reply.content || "";
        box.appendChild(aiDiv);
        box.scrollTop = box.scrollHeight;
      }
      if (statusEl) statusEl.textContent = `Run ${data.run?.status || "completed"}`;
    } catch (err) {
      window.showToast("Chat Failed", String(err), "bad");
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  const PRESETS = {
    openai: { profile: "openai", model: "gpt-4o-mini", base: "" },
    groq: { profile: "groq", model: "groq/llama-3.3-70b-versatile", base: "" },
    gemini: { profile: "gemini", model: "gemini/gemini-2.5-flash", base: "" },
    anthropic: { profile: "anthropic", model: "anthropic/claude-3-5-haiku-latest", base: "" },
    mistral: { profile: "mistral", model: "mistral/mistral-small-latest", base: "" },
    deepseek: { profile: "deepseek", model: "deepseek/deepseek-chat", base: "" },
    ollama: { profile: "ollama", model: "ollama_chat/llama3.2", base: "http://host.docker.internal:11434" },
    openrouter: { profile: "openrouter", model: "openrouter/openai/gpt-4o-mini", base: "" },
    custom: { profile: "custom-llm", model: "gpt-4o-mini", base: "https://api.openai.com/v1" },
  };
  window.applyProviderPreset = function (provider) {
    const p = PRESETS[provider] || PRESETS.openai;
    const f = document.getElementById("llm-config-form");
    if (!f) return;
    f.querySelector('[name="name"]').value = p.profile;
    f.querySelector('[name="model_id"]').value = p.model;
    f.querySelector('[name="api_base"]').value = p.base;
  };

  window.runInlineConnectionTest = async function (kind) {
    const out = document.getElementById(kind === "google" ? "google-test-result" : "llm-test-result");
    if (out) out.innerHTML = '<span class="muted text-xs">Testing live connection...</span>';
    try {
      let resp;
      if (kind === "google") {
        resp = await fetch("/api/v1/google/test", { method: "POST", credentials: "same-origin" });
      } else {
        const f = document.getElementById("llm-config-form");
        const payload = {
          name: f?.querySelector('[name="name"]')?.value || "",
          model_id: f?.querySelector('[name="model_id"]')?.value || "",
          api_base: f?.querySelector('[name="api_base"]')?.value || "",
          api_key: f?.querySelector('[name="api_key"]')?.value || "",
          params: { provider: f?.querySelector('[name="provider"]')?.value || "openai" },
        };
        resp = await fetch("/api/v1/ai/console/models/test", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "same-origin",
          body: JSON.stringify(payload),
        });
      }
      const data = await resp.json();
      if (!out) return;
      if (data.ok) {
        out.innerHTML = `<div class="mt-2.5 flex items-center justify-between gap-2 rounded-xl border border-ok/30 bg-ok/10 px-3.5 py-2.5 text-[12.5px] text-ok"><span><strong>Connected</strong> · ${escapeHtml(
          kind === "google" ? data.email || data.calendar_id : `${data.model_id} (${data.reply || "OK"})`,
        )}</span><span class="font-mono text-[11px]">${data.latency_ms}ms</span></div>`;
      } else {
        out.innerHTML = `<div class="mt-2.5 rounded-xl border border-bad/30 bg-bad/10 px-3.5 py-2.5 text-[12.5px] text-bad">${escapeHtml(
          data.error || "Connection failed",
        )}</div>`;
      }
    } catch (err) {
      if (out) out.innerHTML = `<div class="mt-2.5 rounded-xl border border-bad/30 bg-bad/10 px-3.5 py-2.5 text-[12.5px] text-bad">${escapeHtml(String(err))}</div>`;
    }
  };

  function _renderLlmTestBanner(out, data) {
    if (!out) return;
    if (data.ok) {
      out.innerHTML = `<div class="mt-2.5 flex items-center justify-between gap-2 rounded-xl border border-ok/30 bg-ok/10 px-3.5 py-2 text-[12px] text-ok"><span><strong>Connected</strong> · ${escapeHtml(
        `${data.model_id} (${data.reply || "OK"})`,
      )}</span><span class="font-mono text-[11px] shrink-0">${data.latency_ms}ms</span></div>`;
    } else {
      out.innerHTML = `<div class="mt-2.5 rounded-xl border border-bad/30 bg-bad/10 px-3.5 py-2 text-[12px] text-bad">${escapeHtml(
        data.error || "Connection failed",
      )}</div>`;
    }
  }

  window.filterSettingsTab = function (section, btn) {
    document.querySelectorAll("[data-settings-tab]").forEach((el) => {
      const active = el.getAttribute("data-settings-tab") === section;
      el.classList.toggle("bg-subtle", active);
      el.classList.toggle("text-ink", active);
      el.classList.toggle("font-semibold", active);
      el.classList.add("btn-ghost");
    });
    document.querySelectorAll(".settings-section").forEach((el) => {
      const sec = el.getAttribute("data-section");
      el.classList.toggle("hidden", section !== "all" && sec !== section);
    });
    try {
      sessionStorage.setItem("hg_settings_tab", section);
    } catch (_) {}
  };

  window.toggleModelEdit = function (modelId) {
    const panel = document.getElementById(`model-edit-${modelId}`);
    if (panel) panel.classList.toggle("hidden");
  };

  window.testSavedModel = async function (modelId) {
    const out = document.getElementById(`model-test-${modelId}`);
    if (out) out.innerHTML = '<div class="mt-2 text-[12px] text-muted">Testing saved model...</div>';
    try {
      const resp = await fetch(`/api/v1/ai/console/models/${encodeURIComponent(modelId)}/test`, {
        method: "POST",
        credentials: "same-origin",
      });
      const data = await resp.json();
      _renderLlmTestBanner(out, resp.ok ? data : { ok: false, error: data?.error?.message || data?.detail || `HTTP ${resp.status}` });
    } catch (err) {
      _renderLlmTestBanner(out, { ok: false, error: String(err) });
    }
  };

  window._hgLocalCache = null;

  window.applyLocalLLMSelection = function (idxStr) {
    const cache = window._hgLocalCache;
    if (!cache || !Array.isArray(cache.llm_models)) return;
    const item = cache.llm_models[Number(idxStr)];
    const f = document.getElementById("llm-config-form");
    if (!item || !f) return;
    const provEl = f.querySelector('[name="provider"]');
    const kindEl = f.querySelector('[name="kind"]');
    if (provEl) provEl.value = item.provider || "ollama";
    if (kindEl) kindEl.value = item.kind || "chat";
    f.querySelector('[name="name"]').value = item.profile_name || "ollama";
    f.querySelector('[name="model_id"]').value = item.model_id || "";
    f.querySelector('[name="api_base"]').value = item.api_base || "";
    const keyEl = f.querySelector('[name="api_key"]');
    if (keyEl) keyEl.value = "";
  };

  window.applyLocalSTTSelection = function (idxStr) {
    const cache = window._hgLocalCache;
    if (!cache || !Array.isArray(cache.stt_options)) return;
    const item = cache.stt_options[Number(idxStr)];
    const f = document.getElementById("stt-config-form");
    if (!item || !f) return;
    f.querySelector('[name="stt_base_url"]').value = item.base_url || "";
    f.querySelector('[name="stt_model"]').value = item.model || "whisper-1";
    f.querySelector('[name="stt_api_key"]').value = item.api_key || "";
  };

  window.applyGroqSTTPreset = function () {
    const f = document.getElementById("stt-config-form");
    if (!f) return;
    f.querySelector('[name="stt_base_url"]').value = "https://api.groq.com/openai/v1";
    f.querySelector('[name="stt_model"]').value = "whisper-large-v3-turbo";
    const keyInput = f.querySelector('[name="stt_api_key"]');
    if (keyInput) keyInput.focus();
    window.showToast("Groq Whisper Loaded", "Paste your Groq API key and click Save STT.", "ok");
  };

  window.applyOpenAISTTPreset = function () {
    const f = document.getElementById("stt-config-form");
    if (!f) return;
    f.querySelector('[name="stt_base_url"]').value = "https://api.openai.com/v1";
    f.querySelector('[name="stt_model"]').value = "whisper-1";
    const keyInput = f.querySelector('[name="stt_api_key"]');
    if (keyInput) keyInput.focus();
    window.showToast("OpenAI Whisper Loaded", "Paste your OpenAI API key and click Save STT.", "ok");
  };

  window.applyTTSPreset = function (provider) {
    const f = document.getElementById("tts-config-form");
    if (!f) return;
    const prov = f.querySelector('[name="tts_provider"]');
    const urlEl = f.querySelector('[name="tts_base_url"]');
    const modelEl = f.querySelector('[name="tts_model"]');
    if (prov) prov.value = provider;
    if (provider === "edge") {
      if (urlEl) urlEl.value = "";
      if (modelEl) modelEl.value = "";
      window.showToast("Edge TTS Selected", "Free built-in neural voices ready — click Save TTS Settings.", "ok");
    } else if (provider === "openai") {
      if (urlEl) urlEl.value = "https://api.openai.com/v1";
      if (modelEl) modelEl.value = "gpt-4o-mini-tts";
      window.showToast("OpenAI TTS Preset", "Enter API key (or custom speech URL) and click Save TTS Settings.", "ok");
    } else if (provider === "chatterbox") {
      if (urlEl) urlEl.value = "http://127.0.0.1:8765";
      if (modelEl) modelEl.value = "chatterbox-mtl";
      window.showToast("Chatterbox Bridge Preset", "Start local_ai/bridge.sh and click Save TTS Settings.", "ok");
    }
  };

  function _populateLocalPanels(data, scope) {
    window._hgLocalCache = data;
    if (scope === "all" || scope === "llm") {
      const box = document.getElementById("local-llm-box");
      const statusEl = document.getElementById("local-llm-status");
      const sel = document.getElementById("local-llm-picker");
      if (box && statusEl && sel) {
        box.classList.remove("hidden");
        const list = data.llm_models || [];
        if (list.length > 0) {
          statusEl.innerHTML = `<span class="text-ok font-semibold">${list.length} local model(s) detected</span>${data.ollama_url ? ` · Ollama: <span class="font-mono">${escapeHtml(data.ollama_url)}</span>` : ""}`;
          sel.innerHTML = list
            .map((m, idx) => `<option value="${idx}">[${escapeHtml(m.kind)}] ${escapeHtml(m.label)}</option>`)
            .join("");
          sel.disabled = false;
          sel.value = "0";
          window.applyLocalLLMSelection("0");
        } else {
          statusEl.innerHTML = `<span class="text-warn font-semibold">No running Ollama/LM Studio detected on :11434 or :1234.</span> <span class="text-muted">Start Ollama &amp; run <code>ollama pull llama3.2</code>, then detect again.</span>`;
          sel.innerHTML = '<option value="">No local LLM models found</option>';
          sel.disabled = true;
        }
      }
    }
    if (scope === "all" || scope === "stt") {
      const box = document.getElementById("local-stt-box");
      const statusEl = document.getElementById("local-stt-status");
      const sel = document.getElementById("local-stt-picker");
      if (box && statusEl && sel) {
        box.classList.remove("hidden");
        const opts = data.stt_options || [];
        const anyRunning = opts.some((x) => x.running);
        statusEl.innerHTML = anyRunning
          ? '<span class="text-ok font-semibold">Whisper STT endpoint reachable</span>'
          : '<span class="text-warn font-semibold">No local bridge detected · preset URL loaded (start local_ai/bridge.sh or use Groq)</span>';
        sel.innerHTML = opts
          .map((o, idx) => `<option value="${idx}">${escapeHtml(o.label)}</option>`)
          .join("");
        if (opts.length > 0) {
          sel.value = "0";
          window.applyLocalSTTSelection("0");
        }
      }
    }
    const cbBadge = document.getElementById("local-chatterbox-status");
    if (cbBadge) {
      cbBadge.textContent = data.chatterbox_running
        ? `Chatterbox Running (${data.chatterbox_url})`
        : "Chatterbox Offline (Using Edge TTS)";
      cbBadge.className = data.chatterbox_running
        ? "pill bg-ok/15 text-ok"
        : "pill bg-subtle text-muted";
    }
  }

  window.detectLocalServices = async function (scope = "all") {
    const statusTarget =
      scope === "llm"
        ? document.getElementById("local-llm-status")
        : scope === "stt"
          ? document.getElementById("local-stt-status")
          : null;
    if (scope !== "all") {
      const box = document.getElementById(`local-${scope}-box`);
      if (box) box.classList.remove("hidden");
    }
    if (statusTarget) statusTarget.innerHTML = '<span class="text-muted">Scanning system services…</span>';
    try {
      const resp = await fetch("/api/v1/ai/console/local-detect", { credentials: "same-origin" });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data?.error?.message || data?.detail || `HTTP ${resp.status}`);
      _populateLocalPanels(data, scope);
      if (scope === "all") {
        window.showToast(
          "System Scan Complete",
          `${(data.llm_models || []).length} local LLM(s) found · Local STT updated`,
          "ok",
        );
      }
    } catch (err) {
      window.showToast("Local Detect Failed", err?.message || String(err), "bad");
      if (statusTarget) statusTarget.innerHTML = `<span class="text-bad">${escapeHtml(err?.message || String(err))}</span>`;
    }
  };

  window.testEditedModel = async function (modelId) {
    const form = document.getElementById(`model-edit-form-${modelId}`);
    const out = document.getElementById(`model-test-${modelId}`);
    if (out) out.innerHTML = '<div class="mt-2 text-[12px] text-muted">Testing updated config...</div>';
    try {
      const apiBase = form?.querySelector('[name="api_base"]')?.value || "";
      const payload = {
        saved_model_id: Number(modelId),
        name: form?.querySelector('[name="name"]')?.value || "",
        model_id: form?.querySelector('[name="llm_model_id"]')?.value || "",
        api_base: apiBase,
        api_key: form?.querySelector('[name="api_key"]')?.value || "",
        params: {
          provider: form?.querySelector('[name="provider"]')?.value || "",
          _base_edited: true,
        },
      };
      const resp = await fetch("/api/v1/ai/console/models/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      _renderLlmTestBanner(out, resp.ok ? data : { ok: false, error: data?.error?.message || data?.detail || `HTTP ${resp.status}` });
    } catch (err) {
      _renderLlmTestBanner(out, { ok: false, error: String(err) });
    }
  };

  function scrollInboxBottom() {
    const box = document.getElementById("inbox-messages");
    if (box) box.scrollTop = box.scrollHeight;
  }

  window.filterChannelContacts = function (platFilter) {
    const table = document.getElementById("channelsContactTable");
    if (!table) return;
    if (platFilter !== undefined) table.dataset.platform = platFilter;
    const activePlat = table.dataset.platform || "all";
    const query = (document.getElementById("channelsContactSearch")?.value || "").trim().toLowerCase();

    document.querySelectorAll("[data-ch-filter]").forEach((btn) => {
      const on = btn.getAttribute("data-ch-filter") === activePlat;
      btn.classList.toggle("bg-subtle", on);
      btn.classList.toggle("text-ink", on);
      btn.classList.toggle("font-semibold", on);
      btn.classList.toggle("text-muted", !on);
    });

    table.querySelectorAll("tbody tr[data-platform]").forEach((tr) => {
      const p = tr.getAttribute("data-platform") || "";
      const txt = tr.textContent.toLowerCase();
      const matchPlat = activePlat === "all" || p === activePlat || (activePlat === "facebook" && p === "messenger");
      const matchSearch = !query || txt.includes(query);
      tr.classList.toggle("hidden", !(matchPlat && matchSearch));
    });
  };

  function initCharts() {
    scrollInboxBottom();
    if (typeof window.Chart !== "function") return;
    const cs = getComputedStyle(document.documentElement);
    const isDark = document.documentElement.classList.contains("dark");
    const heroColor = isDark ? (cs.getPropertyValue("--text-hero").trim() || "#8FA6B3") : "#3B3F9E";
    const mutedColor = cs.getPropertyValue("--text-muted").trim() || "#8C98AA";
    const gridColor = isDark ? "rgba(255,255,255,0.05)" : "rgba(15,23,42,0.06)";

    const canvas = document.getElementById("velocityChart");
    if (canvas) {
      const rawLabels = canvas.dataset.labels ? JSON.parse(canvas.dataset.labels) : ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
      const rawValues = canvas.dataset.values ? JSON.parse(canvas.dataset.values) : [18, 26, 42, 31, 38, 22, 34];
      if (canvas._hgChart) canvas._hgChart.destroy();
      canvas._hgChart = new window.Chart(canvas.getContext("2d"), {
        type: "line",
        data: {
          labels: rawLabels.map((l) => String(l).toLowerCase()),
          datasets: [
            {
              data: rawValues,
              borderColor: heroColor,
              backgroundColor: isDark ? "rgba(143,166,179,0.12)" : "rgba(59,63,158,0.10)",
              borderWidth: 2,
              fill: true,
              stepped: "middle",
              pointRadius: 3,
              pointBackgroundColor: heroColor,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: {
            x: { grid: { display: false }, ticks: { color: mutedColor, font: { size: 11 } } },
            y: { beginAtZero: true, grid: { color: gridColor }, ticks: { color: mutedColor, font: { size: 10 } } },
          },
        },
      });
    }

    const dailyEl = document.getElementById("channelsDailyChart");
    if (dailyEl) {
      if (dailyEl._hgChart) dailyEl._hgChart.destroy();
      const payload = dailyEl.dataset.chart ? JSON.parse(dailyEl.dataset.chart) : null;
      if (payload && Array.isArray(payload.labels)) {
        const s = payload.series || {};
        const ds = [
          { label: "Website", data: s.website || [], backgroundColor: "#F59E0B", borderRadius: 4 },
          { label: "WhatsApp", data: s.whatsapp || [], backgroundColor: "#1F9D6B", borderRadius: 4 },
          { label: "Instagram", data: s.instagram || [], backgroundColor: "#A855F7", borderRadius: 4 },
          { label: "Email", data: s.email || [], backgroundColor: "#6366F1", borderRadius: 4 },
          { label: "Google Chat", data: s.google_chat || [], backgroundColor: "#10B981", borderRadius: 4 },
          { label: "Facebook", data: s.facebook || [], backgroundColor: "#3B82F6", borderRadius: 4 },
          { label: "Telegram", data: s.telegram || [], backgroundColor: "#38BDF8", borderRadius: 4 },
        ].filter((d) =>
          d.data.some((v) => v > 0) ||
          d.label === "Website" ||
          d.label === "WhatsApp" ||
          d.label === "Instagram" ||
          d.label === "Email" ||
          d.label === "Google Chat"
        );
        dailyEl._hgChart = new window.Chart(dailyEl.getContext("2d"), {
          type: "bar",
          data: { labels: payload.labels, datasets: ds },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: {
                display: true,
                position: "bottom",
                labels: { color: mutedColor, boxWidth: 10, boxHeight: 10, font: { size: 11 } },
              },
            },
            scales: {
              x: { stacked: true, grid: { display: false }, ticks: { color: mutedColor, maxTicksLimit: 10, font: { size: 10 } } },
              y: { stacked: true, beginAtZero: true, grid: { color: gridColor }, ticks: { color: mutedColor, precision: 0, font: { size: 10 } } },
            },
          },
        });
      }
    }

    initExpenseCharts(mutedColor, gridColor);

    const acctEl = document.getElementById("channelsAccountBarChart");
    if (acctEl) {
      if (acctEl._hgChart) acctEl._hgChart.destroy();
      const accts = acctEl.dataset.accounts ? JSON.parse(acctEl.dataset.accounts) : [];
      if (Array.isArray(accts) && accts.length) {
        acctEl._hgChart = new window.Chart(acctEl.getContext("2d"), {
          type: "bar",
          data: {
            labels: accts.map((a) => a.name),
            datasets: [
              { label: "Received", data: accts.map((a) => a.received), backgroundColor: "#1F9D6B", borderRadius: 4 },
              { label: "Sent", data: accts.map((a) => a.sent), backgroundColor: "#3B3F9E", borderRadius: 4 },
              { label: "Comments", data: accts.map((a) => a.comments), backgroundColor: "#8FA6B3", borderRadius: 4 },
            ],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: {
                display: true,
                position: "bottom",
                labels: { color: mutedColor, boxWidth: 10, boxHeight: 10, font: { size: 11 } },
              },
            },
            scales: {
              x: { grid: { display: false }, ticks: { color: mutedColor, font: { size: 11 } } },
              y: { beginAtZero: true, grid: { color: gridColor }, ticks: { color: mutedColor, precision: 0, font: { size: 10 } } },
            },
          },
        });
      }
    }
  }

  function initExpenseCharts(mutedColor, gridColor) {
    const money = (v) => (v < 0 ? "-₹" : "₹") + Math.abs(Number(v)).toLocaleString("en-IN", { maximumFractionDigits: 0 });
    const monthlyEl = document.getElementById("expensesMonthlyChart");
    if (monthlyEl) {
      if (monthlyEl._hgChart) monthlyEl._hgChart.destroy();
      const d = JSON.parse(monthlyEl.dataset.chart || "{}");
      monthlyEl._hgChart = new window.Chart(monthlyEl.getContext("2d"), {
        data: {
          labels: d.labels || [],
          datasets: [
            { type: "bar", label: "Money in", data: d.income || [], backgroundColor: "#1F9D6B", borderRadius: 4 },
            { type: "bar", label: "Money out", data: d.expenses || [], backgroundColor: "#E5484D", borderRadius: 4 },
            { type: "line", label: "Profit", data: d.profit || [], borderColor: "#3B3F9E", backgroundColor: "#3B3F9E", borderWidth: 2, pointRadius: 3, tension: 0.3 },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { display: true, position: "bottom", labels: { color: mutedColor, boxWidth: 10, boxHeight: 10, font: { size: 11 } } },
            tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${money(c.parsed.y)}` } },
          },
          scales: {
            x: { grid: { display: false }, ticks: { color: mutedColor, font: { size: 11 } } },
            y: { grid: { color: gridColor }, ticks: { color: mutedColor, font: { size: 10 }, callback: money } },
          },
        },
      });
    }
    const catEl = document.getElementById("expensesCategoryChart");
    if (catEl) {
      if (catEl._hgChart) catEl._hgChart.destroy();
      const cats = JSON.parse(catEl.dataset.chart || "{}").categories || [];
      const palette = ["#3B3F9E", "#1F9D6B", "#E5484D", "#F59E0B", "#A855F7", "#38BDF8", "#8FA6B3", "#EC4899", "#14B8A6", "#64748B"];
      catEl._hgChart = new window.Chart(catEl.getContext("2d"), {
        type: "doughnut",
        data: {
          labels: cats.map((c) => c.label),
          datasets: [{ data: cats.map((c) => c.value), backgroundColor: palette, borderWidth: 0 }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          cutout: "62%",
          plugins: {
            legend: { display: false },
            tooltip: { callbacks: { label: (c) => `${c.label}: ${money(c.parsed)}` } },
          },
        },
      });
    }
  }

  window.submitInlineAiPrompt = async function (e, form) {
    e.preventDefault();
    const input = form.querySelector('input[name="prompt"]');
    const prompt = (input?.value || "").trim();
    if (!prompt) return;
    if (input) input.value = "";
    const out = document.getElementById("inline-ai-reply");
    if (out) {
      out.classList.remove("hidden");
      out.style.display = "block";
      out.innerHTML = '<span class="text-[12px] text-muted">Asking General Assistant...</span>';
    }
    try {
      const tRes = await fetch("/api/v1/ai/threads", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ agent_id: "general_assistant", title: prompt.slice(0, 48) }),
      });
      const thread = await tRes.json();
      const mRes = await fetch(`/api/v1/ai/threads/${thread.id}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ content: prompt }),
      });
      const msgData = await mRes.json();
      const answer = msgData?.reply?.content || msgData?.error?.message || "Opened in AI Studio.";
      if (out) {
        out.innerHTML = `<div class="flex items-center justify-between gap-2"><strong class="text-[12px] text-ink">General Assistant</strong><a href="/ai/chat?thread_id=${encodeURIComponent(thread.id)}" hx-boost="true" class="text-[12px] text-accent font-semibold hover:underline">Open Thread →</a></div><div class="text-[13px] text-ink mt-1 leading-relaxed break-words">${escapeHtml(answer)}</div>`;
      }
    } catch (err) {
      if (out) out.innerHTML = `<span class="text-[12px] text-bad">${escapeHtml(String(err))}</span>`;
    }
  };

  // Alpine Component Factories (available cleanly after both SSR and HTMX swaps)
  window.liveAgentsMonitor = function (initialRuns) {
    return {
      runs: Array.isArray(initialRuns) ? initialRuns : [],
      lastSync: "just now",
      timer: null,
      init() {
        this.timer = setInterval(() => this.refresh(), 4000);
      },
      destroy() {
        if (this.timer) clearInterval(this.timer);
      },
      async refresh() {
        try {
          const r = await fetch("/api/v1/ai/console/live-runs", { credentials: "same-origin" });
          if (!r.ok) return;
          const d = await r.json();
          this.runs = d.runs || [];
          this.lastSync = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
        } catch (_) {}
      },
    };
  };

  // /chats/website-demo: staff chat as a website visitor through the real website bot.
  window.websiteChatDemo = function (cfg) {
    const REASONS = {
      ai_off: "AI is off for the workspace, so the message went to the team Inbox.",
      human_mode: "A team member has this chat, so the bot stays quiet.",
      ai_replies_off: "AI replies are turned off for the website chat.",
    };
    return {
      visitors: cfg.visitors || [],
      questions: cfg.questions || [],
      visitor: "",
      threadId: "",
      messages: [],
      turns: [],
      draft: "",
      busy: false,
      humanMode: false,
      seen: [], // team replies already shown (team replies have no run_id; bot replies do)
      poll: null,
      init() {
        this.newVisitor();
      },
      destroy() {
        clearInterval(this.poll);
      },
      newVisitor() {
        clearInterval(this.poll);
        this.poll = null;
        const others = this.visitors.filter((v) => v !== this.visitor);
        this.visitor = others[Math.floor(Math.random() * others.length)] || "Website Visitor";
        Object.assign(this, { threadId: "", messages: [], turns: [], draft: "", humanMode: false, seen: [] });
      },
      inboxUrl() {
        return `/chats/inbox?kind=chat&selected_id=${encodeURIComponent(this.threadId)}`;
      },
      reasonText(code) {
        return REASONS[code] || "";
      },
      shortArgs(args) {
        const s = String(args || "");
        return s.length > 70 ? `${s.slice(0, 70)}…` : s;
      },
      push(role, content, meta = "") {
        this.messages.push({ key: this.messages.length + 1, role, content, meta });
        this.$nextTick(() => { this.$refs.log.scrollTop = this.$refs.log.scrollHeight; });
      },
      async api(method, url, body) {
        const resp = await fetch(url, {
          method,
          credentials: "same-origin",
          headers: body ? { "Content-Type": "application/json" } : {},
          body: body ? JSON.stringify(body) : undefined,
        });
        const data = await resp.json().catch(() => ({}));
        if (resp.status === 401) throw new Error("Your session expired. Refresh the page.");
        if (!resp.ok) throw new Error(data.error?.message || `Request failed (${resp.status})`);
        return data;
      },
      ask(text) {
        this.draft = text;
        this.send();
      },
      async send() {
        const text = this.draft.trim();
        if (!text || this.busy) return;
        this.draft = "";
        this.busy = true;
        this.push("user", text);
        try {
          if (!this.threadId) {
            this.threadId = (await this.api("POST", "/api/v1/ai/demo/threads", { title: this.visitor })).id;
          }
          const res = await this.api("POST", `/api/v1/ai/demo/threads/${this.threadId}/messages`, { content: text });
          this.turns.unshift({ key: Date.now(), question: text, ...res });
          if (res.reply) {
            this.push("assistant", res.reply.content, `Bot · ${res.debug.seconds}s`);
          } else if (res.mode === "human_queue") {
            if (!this.humanMode) this.push("system", "Sent to the team. A person will reply here.");
            this.humanMode = true;
            this.startPolling();
          } else {
            this.push("system", res.debug.error ? `The bot failed: ${res.debug.error}` : "The bot did not reply.");
          }
        } catch (err) {
          this.push("system", err.message || String(err));
        } finally {
          this.busy = false;
        }
      },
      async handoff() {
        if (!this.threadId || this.busy) return;
        try {
          await this.api("POST", `/api/v1/ai/public/threads/${this.threadId}/handoff`);
          this.humanMode = true;
          this.push("system", "You asked for a person. Reply from the Inbox and it appears here.");
          this.startPolling();
        } catch (err) {
          this.push("system", err.message || String(err));
        }
      },
      startPolling() {
        if (!this.poll) this.poll = setInterval(() => this.pollReplies(), 4000);
      },
      async pollReplies() {
        if (!this.threadId || this.busy) return;
        try {
          const list = await this.api("GET", `/api/v1/ai/public/threads/${this.threadId}/messages`);
          list.filter((m) => m.role === "assistant" && !m.run_id && !this.seen.includes(m.id)).forEach((m) => {
            this.seen.push(m.id);
            this.push("assistant", m.content, `Team${m.name ? ` · ${m.name}` : ""}`);
          });
        } catch (_) { /* keep polling; a blip should not end the demo */ }
      },
    };
  };

  let activeChatAudioGlobal = null;
  function stopAllChatAudio() {
    if (activeChatAudioGlobal) {
      try {
        activeChatAudioGlobal.pause();
      } catch (_) {}
      activeChatAudioGlobal = null;
    }
    if (typeof window.speechSynthesis !== "undefined") {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }
  }

  window.aiMeetingRoom = function (config) {
    const cfg = typeof config === "string" ? { agentId: config } : config || {};
    return {
      selectedAgent: cfg.agentId || "auto",
      agentIds: Array.isArray(cfg.agentIds) ? cfg.agentIds : [],
      threadId: cfg.threadId || null,
      threadMap: {},
      lastAgentId: "",
      prompt: "",
      messages: Array.isArray(cfg.messages) ? cfg.messages : [],
      sending: false,
      localAgentStates: {},
      liveAgentStatuses: {},
      writingTimer: null,
      voiceEnabled: localStorage.getItem("hg-text-reply-voice") === "1",
      ttsEnabled: true,
      elapsedSeconds: 0,
      timer: null,
      activeAudio: null,
      liveActive: false,
      liveConnecting: false,
      liveMicEnabled: true,
      liveCallPhase: "",
      liveMicLevel: 0,
      liveStartedAt: 0,
      liveStatus: "Ask anything by voice or text. The right specialist answers.",
      liveSpeaker: "",
      liveUnsub: null,
      liveRenderedCount: 0,
      init() {
        try {
          localStorage.removeItem("hg-voice-mode");
        } catch (_) {}
        this.timer = setInterval(() => {
          this.elapsedSeconds += 1;
        }, 1000);
        if (window.HGLiveMeeting) {
          this.liveUnsub = window.HGLiveMeeting.subscribe((st) => {
            this.liveActive = Boolean(st.active);
            this.liveConnecting = Boolean(st.connecting);
            this.liveMicEnabled = Boolean(st.micEnabled);
            this.liveCallPhase = st.callPhase || "";
            this.liveMicLevel = Number(st.micLevel || 0);
            this.liveStartedAt = Number(st.startedAt || 0);
            this.liveSpeaker = st.speakerName || "";
            this.liveAgentStatuses = st.agentStatuses ? { ...st.agentStatuses } : {};
            if (st.routeText) this.liveStatus = st.routeText;
              if (Array.isArray(st.transcript) && st.transcript.length > this.liveRenderedCount) {
                for (let i = this.liveRenderedCount; i < st.transcript.length; i += 1) {
                  const item = st.transcript[i];
                  if (item.threadId) {
                    this.threadId = item.threadId;
                  }
                  const role = item.isUser ? "user" : "assistant";
                  const content = item.text || "";
                  const alreadyInFeed = this.messages.some(
                    (m) => m.role === role && m.content === content,
                  );
                  if (!alreadyInFeed) {
                    this.messages.push({
                      role,
                      content,
                      agent: item.isUser ? "You (Voice)" : `${item.name} · ${item.role || ""}`.trim(),
                    });
                  }
                }
                if (st.threadId) this.threadId = st.threadId;
                this.liveRenderedCount = st.transcript.length;
                this.refreshConversationsPanel();
                this.$nextTick(() => {
                  const box = document.getElementById("chat-messages");
                  if (box) box.scrollTop = box.scrollHeight;
                });
              }
          });
        }
      },
      destroy() {
        if (this.timer) clearInterval(this.timer);
        if (this.writingTimer) clearTimeout(this.writingTimer);
        if (this.liveUnsub) this.liveUnsub();
        this.stopPlayback();
      },
      stopPlayback() {
        stopAllChatAudio();
        if (this.activeAudio) {
          try {
            this.activeAudio.pause();
          } catch (_) {}
          this.activeAudio = null;
        }
      },
      async refreshConversationsPanel() {
        const panel = document.getElementById("meeting-conversations-panel");
        if (!panel) return;
        try {
          const targetTid =
            this.threadId || Object.values(this.threadMap || {}).find(Boolean) || "";
          const url = targetTid
            ? `/ai/chat?thread_id=${encodeURIComponent(targetTid)}`
            : "/ai/chat";
          const resp = await fetch(url, { credentials: "same-origin" });
          if (!resp.ok) return;
          const html = await resp.text();
          const doc = new DOMParser().parseFromString(html, "text/html");
          const nextPanel = doc.getElementById("meeting-conversations-panel");
          if (nextPanel) panel.innerHTML = nextPanel.innerHTML;
        } catch (_) {}
      },
      async toggleLiveCall() {
        if (!window.HGLiveMeeting) {
          window.showToast("Voice Call Missing", "Realtime voice manager failed to load.", "bad");
          return;
        }
        if (window.HGLiveMeeting.isActive()) {
          await window.HGLiveMeeting.disconnect();
          return;
        }
        this.stopPlayback();
        try {
          await window.HGLiveMeeting.connect({
            mode: this.selectedAgent || "auto",
            threadId: this.threadId || "",
          });
        } catch (err) {
          window.showToast("Voice Call Failed", err?.message || String(err), "bad");
        }
      },
      toggleLiveMic() {
        window.HGLiveMeeting?.toggleMic();
      },
      interruptCall() {
        window.HGLiveMeeting?.interrupt();
      },
      toggleVoiceMode() {
        this.voiceEnabled = !this.voiceEnabled;
        try {
          localStorage.setItem("hg-text-reply-voice", this.voiceEnabled ? "1" : "0");
        } catch (_) {}
        if (!this.voiceEnabled) this.stopPlayback();
        window.showToast(
          this.voiceEnabled ? "Text Reply Voice ON" : "Text Reply Voice OFF",
          this.voiceEnabled ? "Typed replies will also be read aloud." : "Silent text chat active (voice runs during Live Call).",
          "ok",
        );
      },
      formattedCallTime() {
        if (!this.liveStartedAt) return "00:00";
        void this.elapsedSeconds;
        const secs = Math.max(0, Math.floor((Date.now() - this.liveStartedAt) / 1000));
        const m = String(Math.floor(secs / 60)).padStart(2, "0");
        const s = String(secs % 60).padStart(2, "0");
        return `${m}:${s}`;
      },
      formattedTime() {
        const m = String(Math.floor(this.elapsedSeconds / 60)).padStart(2, "0");
        const s = String(this.elapsedSeconds % 60).padStart(2, "0");
        return `${m}:${s}`;
      },
      selectAgent(agentId) {
        this.selectedAgent = agentId;
        if (this.liveActive) {
          window.HGLiveMeeting?.setMode(agentId || "auto");
        }
      },
      agentLiveState(agentId) {
        const direct = this.liveAgentStatuses[agentId] || this.localAgentStates[agentId] || "";
        if (direct) return direct;
        return this.liveActive ? "listening" : "";
      },
      activeActivityText() {
        const merged = { ...this.localAgentStates, ...this.liveAgentStatuses };
        const entries = Object.entries(merged);
        const speaking = entries.find(([, st]) => st === "speaking");
        if (speaking) return "Speaking…";
        const writing = entries.find(([, st]) => st === "writing");
        if (writing) return "Writing response…";
        const thinking = entries.find(([, st]) => st === "thinking");
        if (thinking || this.sending) return "Thinking…";
        if (this.liveActive) return "Live voice active · Speak naturally";
        return "Text mode · Click Start Live Call for voice";
      },
      async speakReply(text, voice = "", agentId = "") {
        if (!this.voiceEnabled || !this.ttsEnabled || !text) return;
        this.stopPlayback();
        try {
          if (agentId) this.localAgentStates = { [agentId]: "speaking" };
          const resp = await fetch("/api/v1/ai/voice/speak", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify({ text: text.slice(0, 1400), voice }),
          });
          if (resp.ok) {
            const blob = await resp.blob();
            const url = URL.createObjectURL(blob);
            stopAllChatAudio();
            const audio = new Audio(url);
            activeChatAudioGlobal = audio;
            this.activeAudio = audio;
            const clearSpeaking = () => {
              URL.revokeObjectURL(url);
              if (activeChatAudioGlobal === audio) activeChatAudioGlobal = null;
              if (agentId && this.localAgentStates[agentId] === "speaking") {
                this.localAgentStates = {};
              }
            };
            audio.onended = clearSpeaking;
            audio.onerror = clearSpeaking;
            await audio.play();
            return;
          }
        } catch (_) {}
        if (agentId) this.localAgentStates = {};
        if (typeof window.speechSynthesis !== "undefined") {
          window.speechSynthesis.speak(new SpeechSynthesisUtterance(text.slice(0, 400)));
        }
      },
      async sendMessage() {
        const text = (this.prompt || "").trim();
        if (!text || this.sending) return;
        if (this.liveActive && window.HGLiveMeeting?.sendText(text, this.selectedAgent)) {
          this.prompt = "";
          return;
        }
        if (this.writingTimer) clearTimeout(this.writingTimer);
        this.prompt = "";
        this.sending = true;
        if (this.selectedAgent === "all") {
          const thinkingMap = {};
          this.agentIds.forEach((aid) => {
            thinkingMap[aid] = "thinking";
          });
          this.localAgentStates = thinkingMap;
        } else if (this.selectedAgent === "auto") {
          this.localAgentStates = { general_assistant: "thinking" };
        } else {
          this.localAgentStates = { [this.selectedAgent]: "thinking" };
        }
        this.messages.push({ role: "user", content: text, agent: "You" });
        this.$nextTick(() => {
          const box = document.getElementById("chat-messages");
          if (box) box.scrollTop = box.scrollHeight;
        });

        try {
          const resp = await fetch("/api/v1/ai/meeting/ask", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify({
              message: text,
              mode: this.selectedAgent || "auto",
              session_thread_id: this.threadId || "",
              last_agent_id: this.lastAgentId || "",
            }),
          });
          const data = await resp.json();
          if (!resp.ok) {
            throw new Error(data?.error?.message || data?.detail || `HTTP ${resp.status}`);
          }
          this.liveStatus = data.reason || "Routed";
          const dispatches = data.dispatches || [];
          const resolvedTid =
            data.session_thread_id || dispatches[0]?.thread_id || this.threadId || "";
          if (resolvedTid) {
            this.threadId = resolvedTid;
          }
          if (dispatches.length === 1) {
            this.lastAgentId = dispatches[0].agent_id;
          }
          const writingMap = {};
          dispatches.forEach((d) => {
            if (d.agent_id) writingMap[d.agent_id] = "writing";
          });
          this.localAgentStates = writingMap;
          for (const d of dispatches) {
            const replyText = d.reply || "No response received.";
            this.messages.push({
              role: "assistant",
              content: replyText,
              agent: `${d.agent_name} · ${d.role}`,
            });
            if (dispatches.length === 1) {
              await this.speakReply(replyText, d.voice || "", d.agent_id || "");
            }
          }
          this.refreshConversationsPanel();
          if (!(this.voiceEnabled && this.ttsEnabled && dispatches.length === 1)) {
            this.writingTimer = setTimeout(() => {
              this.localAgentStates = {};
            }, 1100);
          }
        } catch (err) {
          this.localAgentStates = {};
          this.messages.push({ role: "assistant", content: err?.message || String(err), agent: "System" });
        } finally {
          this.sending = false;
          this.$nextTick(() => {
            const box = document.getElementById("chat-messages");
            if (box) box.scrollTop = box.scrollHeight;
          });
        }
      },
    };
  };

  window.copyText = async function (elementId, btn) {
    const el = document.getElementById(elementId);
    if (!el) return;
    const value = (el.textContent || "").trim();
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      window.showToast("Copied to clipboard", value, "ok");
      if (btn) {
        const orig = btn.innerHTML;
        btn.innerHTML = '<i class="fa-solid fa-check text-[11px]"></i> Copied';
        setTimeout(() => {
          btn.innerHTML = orig;
        }, 1500);
      }
    } catch (_) {
      window.showToast("Copy failed", "Select and copy manually.", "bad");
    }
  };

  window.refreshHubAiStatus = async function () {
    const panel = document.getElementById("hub-ai-status-panel");
    if (!panel) return;
    try {
      const resp = await fetch("/api/v1/ai/console/system-status?probe=true", {
        credentials: "same-origin",
      });
      if (!resp.ok) return;
      const data = await resp.json();
      const comps = data.components || {};
      const badgeCls = {
        online: "cred-chip shrink-0 cred-chip--success",
        offline: "cred-chip shrink-0 cred-chip--danger",
        needs_config: "cred-chip shrink-0 cred-chip--neutral",
        configured: "cred-chip shrink-0 cred-chip--neutral",
        off: "cred-chip shrink-0 cred-chip--neutral",
      };
      Object.entries(comps).forEach(([key, info]) => {
        const card = panel.querySelector(`[data-ai-comp="${key}"]`);
        if (!card || !info) return;
        const pill = card.querySelector("[data-comp-pill]");
        const detail = card.querySelector("[data-comp-detail]");
        if (pill) {
          const st = String(info.status || "configured");
          pill.className = badgeCls[st] || badgeCls.configured;
          pill.textContent = st.replace(/_/g, " ").toLowerCase();
        }
        if (detail && info.detail) {
          detail.textContent = String(info.detail);
        }
      });
    } catch (_) {}
  };

  function restoreSettingsTab() {
    if (!document.querySelector("[data-settings-tab]")) return;
    try {
      const saved = sessionStorage.getItem("hg_settings_tab");
      if (saved && document.querySelector(`[data-settings-tab="${saved}"]`)) {
        window.filterSettingsTab(saved);
      }
    } catch (_) {}
  }

  function countUpOnce() {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    try {
      if (sessionStorage.getItem("hg_cred_counted")) return;
      sessionStorage.setItem("hg_cred_counted", "1");
    } catch (_) {}
    document.querySelectorAll("[data-countup]").forEach((el) => {
      const target = Number(el.getAttribute("data-countup"));
      if (!Number.isFinite(target) || target <= 0) return;
      const start = performance.now();
      const dur = 220;
      const step = (now) => {
        const p = Math.min(1, (now - start) / dur);
        const eased = 1 - Math.pow(1 - p, 3);
        el.textContent = String(Math.round(target * eased));
        if (p < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    applyDisplay();
    initCharts();
    countUpOnce();
    startNotificationsSse();
    restoreSettingsTab();
    window.refreshHubAiStatus();
  });
  // Busy state for an hx form/button while its request runs: blocks double submits, shows a spinner.
  function markBusy(elt) {
    const btns = elt.tagName === "FORM"
      ? [...elt.querySelectorAll('button[type="submit"], button:not([type])')]
      : [elt.closest("button")].filter(Boolean);
    btns.forEach((b) => { b.disabled = true; b.classList.add("is-loading"); b.setAttribute("aria-busy", "true"); });
    return () => btns.forEach((b) => { b.disabled = false; b.classList.remove("is-loading"); b.removeAttribute("aria-busy"); });
  }
})();
