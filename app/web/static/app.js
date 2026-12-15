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
    const expanded = Boolean(d.sidebarExpanded);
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
    try {
      const [nRes, fRes] = await Promise.all([
        fetch("/api/v1/notifications?page_size=8", { credentials: "same-origin" }),
        fetch("/api/v1/follow-ups?status_filter=pending&page_size=8", { credentials: "same-origin" }),
      ]);
      const nData = await nRes.json();
      const fData = await fRes.json();

      if (nBox) {
        const items = nData.items || [];
        nBox.innerHTML = items.length
          ? items
              .map(
                (item) => `<a href="${escapeHtml(item.url || "/notifications")}" hx-boost="true" class="flex items-start justify-between gap-3 px-4 py-3 hover:bg-subtle/60 transition-colors ${item.is_read ? "" : "bg-accent/[0.04]"}">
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
                  <a href="${escapeHtml(fu.related_url || "/follow-ups")}" hx-boost="true" class="min-w-0 flex-1">
                    <div class="text-[13px] font-semibold text-ink truncate">${escapeHtml(fu.title)}</div>
                    <div class="text-[11.5px] text-muted truncate mt-0.5">${escapeHtml(fu.priority)} · ${escapeHtml(fu.source || "manual")}</div>
                  </a>
                  <button type="button" class="btn btn-ghost btn-sm shrink-0" onclick="bellFollowupDone(${fu.id})" aria-label="Complete follow-up"><i class="fa-solid fa-check text-[11px]"></i></button>
                </div>`,
              )
              .join("")
          : '<div class="px-4 py-6 text-center text-[13px] text-muted">No pending follow-ups.</div>';
      }
    } catch (_) {}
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
    el.className = "rounded-xl border border-line bg-surface px-4 py-3 shadow-card text-[13px]";
    const colorClass = tone === "bad" ? "text-bad" : tone === "ok" ? "text-ok" : "text-accent";
    el.innerHTML = `<div class="font-semibold ${colorClass}">${escapeHtml(title)}</div>${
      detail ? `<div class="text-[11.5px] text-muted mt-0.5">${escapeHtml(detail)}</div>` : ""
    }`;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 4200);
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

      if (window.Alpine && swappedRoot) {
        try {
          window.Alpine.initTree(swappedRoot);
        } catch (_) {}
      }
      applyDisplay();
      initCharts();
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
    executeHx(
      url,
      {
        method,
        target: btn.getAttribute("hx-target") || "#app-main",
        swap: btn.getAttribute("hx-swap") || "innerHTML",
        pushUrl: btn.getAttribute("hx-push-url"),
      },
      false,
    );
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

    executeHx(
      url,
      {
        method,
        body,
        target: form.getAttribute("hx-target") || "#app-main",
        swap: form.getAttribute("hx-swap") || "innerHTML",
        pushUrl: method === "GET" ? url : form.getAttribute("hx-push-url"),
      },
      false,
    );
  });

  window.addEventListener("popstate", () => {
    executeHx(window.location.href, { method: "GET", target: "#page-root" }, false);
  });

  // Cmd+K Search Modal
  window.openSearchModal = function () {
    const modal = document.getElementById("search-modal");
    const input = document.getElementById("search-modal-input");
    if (!modal) return;
    modal.classList.remove("hidden");
    modal.classList.add("flex");
    if (input) {
      input.value = "";
      setTimeout(() => input.focus(), 20);
    }
  };
  window.closeSearchModal = function () {
    const modal = document.getElementById("search-modal");
    if (!modal) return;
    modal.classList.add("hidden");
    modal.classList.remove("flex");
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
      } catch (_) {}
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
    if (!document.getElementById("bell-popover")) return;
    try {
      const es = new EventSource("/api/v1/notifications/stream", { withCredentials: true });
      es.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data || "{}");
          if (data.title) window.showToast("New Notification", data.title, "ok");
          const badge = document.getElementById("notif-badge-count");
          if (badge) {
            const next = (parseInt(badge.textContent || "0", 10) || 0) + 1;
            badge.textContent = String(next);
            badge.style.display = "inline-flex";
          }
        } catch (_) {}
      };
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
    f.querySelector('[name="stt_api_key"]').value = item.api_key || "local-mlx";
  };

  window.applyLocalWebRTCSelection = function (idxStr) {
    const cache = window._hgLocalCache;
    if (!cache || !Array.isArray(cache.webrtc_options)) return;
    const item = cache.webrtc_options[Number(idxStr)];
    const f = document.getElementById("calling-config-form");
    if (!item || !f) return;
    f.querySelector('[name="livekit_url"]').value = item.livekit_url || "";
    f.querySelector('[name="livekit_public_url"]').value = item.livekit_public_url || "";
    f.querySelector('[name="livekit_api_key"]').value = item.api_key || "devkey";
    f.querySelector('[name="livekit_api_secret"]').value = item.api_secret || "secret";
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
          ? '<span class="text-ok font-semibold">Local Whisper STT detected and running</span>'
          : '<span class="text-warn font-semibold">Server stopped · host preset loaded (start ./run-ai.sh)</span>';
        sel.innerHTML = opts
          .map((o, idx) => `<option value="${idx}">${escapeHtml(o.label)}</option>`)
          .join("");
        if (opts.length > 0) {
          sel.value = "0";
          window.applyLocalSTTSelection("0");
        }
      }
    }
    if (scope === "all" || scope === "webrtc") {
      const box = document.getElementById("local-webrtc-box");
      const statusEl = document.getElementById("local-webrtc-status");
      const sel = document.getElementById("local-webrtc-picker");
      if (box && statusEl && sel) {
        box.classList.remove("hidden");
        const opts = data.webrtc_options || [];
        const anyRunning = opts.some((x) => x.running);
        statusEl.innerHTML = anyRunning
          ? '<span class="text-ok font-semibold">LiveKit server reachable</span>'
          : '<span class="text-warn font-semibold">LiveKit stopped · preset loaded (start ./run.sh)</span>';
        sel.innerHTML = opts
          .map((o, idx) => `<option value="${idx}">${escapeHtml(o.label)}</option>`)
          .join("");
        if (opts.length > 0) {
          sel.value = "0";
          window.applyLocalWebRTCSelection("0");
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
          : scope === "webrtc"
            ? document.getElementById("local-webrtc-status")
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
          `${(data.llm_models || []).length} local LLM(s) found · STT & LiveKit updated`,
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
    f.querySelector('[name="stt_api_key"]').value = item.api_key || "local-mlx";
  };

  window.applyLocalWebRTCSelection = function (idxStr) {
    const cache = window._hgLocalCache;
    if (!cache || !Array.isArray(cache.webrtc_options)) return;
    const item = cache.webrtc_options[Number(idxStr)];
    const f = document.getElementById("calling-config-form");
    if (!item || !f) return;
    f.querySelector('[name="livekit_url"]').value = item.livekit_url || "";
    f.querySelector('[name="livekit_public_url"]').value = item.livekit_public_url || "";
    f.querySelector('[name="livekit_api_key"]').value = item.api_key || "devkey";
    f.querySelector('[name="livekit_api_secret"]').value = item.api_secret || "secret";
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
          ? '<span class="text-ok font-semibold">Local Whisper STT detected and running</span>'
          : '<span class="text-warn font-semibold">Server stopped · host preset loaded (start ./run-ai.sh)</span>';
        sel.innerHTML = opts
          .map((o, idx) => `<option value="${idx}">${escapeHtml(o.label)}</option>`)
          .join("");
        if (opts.length > 0) {
          sel.value = "0";
          window.applyLocalSTTSelection("0");
        }
      }
    }
    if (scope === "all" || scope === "webrtc") {
      const box = document.getElementById("local-webrtc-box");
      const statusEl = document.getElementById("local-webrtc-status");
      const sel = document.getElementById("local-webrtc-picker");
      if (box && statusEl && sel) {
        box.classList.remove("hidden");
        const opts = data.webrtc_options || [];
        const anyRunning = opts.some((x) => x.running);
        statusEl.innerHTML = anyRunning
          ? '<span class="text-ok font-semibold">LiveKit server reachable</span>'
          : '<span class="text-warn font-semibold">LiveKit stopped · preset loaded (start ./run.sh)</span>';
        sel.innerHTML = opts
          .map((o, idx) => `<option value="${idx}">${escapeHtml(o.label)}</option>`)
          .join("");
        if (opts.length > 0) {
          sel.value = "0";
          window.applyLocalWebRTCSelection("0");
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
          : scope === "webrtc"
            ? document.getElementById("local-webrtc-status")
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
          `${(data.llm_models || []).length} local LLM(s) found · STT & LiveKit updated`,
          "ok",
        );
      }
    } catch (err) {
      window.showToast("Local Detect Failed", err?.message || String(err), "bad");
      if (statusTarget) statusTarget.innerHTML = `<span class="text-bad">${escapeHtml(err?.message || String(err))}</span>`;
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
          { label: "WhatsApp", data: s.whatsapp || [], backgroundColor: "#1F9D6B", borderRadius: 4 },
          { label: "Instagram", data: s.instagram || [], backgroundColor: "#A855F7", borderRadius: 4 },
          { label: "Facebook", data: s.facebook || [], backgroundColor: "#3B82F6", borderRadius: 4 },
          { label: "Telegram", data: s.telegram || [], backgroundColor: "#38BDF8", borderRadius: 4 },
        ].filter((d) => d.data.some((v) => v > 0) || d.label === "WhatsApp" || d.label === "Instagram");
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
        out.innerHTML = `<div class="flex items-center justify-between gap-2"><strong class="text-[12px] text-ink">General Assistant</strong><a href="/ai/meeting?thread_id=${encodeURIComponent(thread.id)}" hx-boost="true" class="text-[12px] text-accent font-semibold hover:underline">Open Thread →</a></div><div class="text-[13px] text-ink mt-1 leading-relaxed break-words">${escapeHtml(answer)}</div>`;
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
      voiceEnabled: localStorage.getItem("hg-voice-mode") === "1",
      listening: false,
      ttsEnabled: true,
      elapsedSeconds: 0,
      timer: null,
      recognition: null,
      mediaRecorder: null,
      mediaChunks: [],
      mediaStream: null,
      activeAudio: null,
      liveActive: false,
      liveConnecting: false,
      liveMicEnabled: true,
      liveStatus: "Ask anything by voice or text. The right specialist answers.",
      liveSpeaker: "",
      liveUnsub: null,
      liveRenderedCount: 0,
      init() {
        this.timer = setInterval(() => {
          this.elapsedSeconds += 1;
        }, 1000);
        if (window.HGLiveMeeting) {
          this.liveUnsub = window.HGLiveMeeting.subscribe((st) => {
            this.liveActive = Boolean(st.active);
            this.liveConnecting = Boolean(st.connecting);
            this.liveMicEnabled = Boolean(st.micEnabled);
            this.liveSpeaker = st.speakerName || "";
            this.liveAgentStatuses = st.agentStatuses ? { ...st.agentStatuses } : {};
            if (st.routeText) this.liveStatus = st.routeText;
            if (Array.isArray(st.transcript) && st.transcript.length > this.liveRenderedCount) {
              for (let i = this.liveRenderedCount; i < st.transcript.length; i += 1) {
                const item = st.transcript[i];
                this.messages.push({
                  role: item.isUser ? "user" : "assistant",
                  content: item.text || "",
                  agent: item.isUser ? "You (Voice)" : `${item.name} · ${item.role || ""}`.trim(),
                });
              }
              this.liveRenderedCount = st.transcript.length;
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
        if (this.mediaRecorder && this.listening) {
          try {
            this.mediaRecorder.stop();
          } catch (_) {}
        }
        if (this.recognition) {
          try {
            this.recognition.stop();
          } catch (_) {}
        }
      },
      stopPlayback() {
        if (this.activeAudio) {
          try {
            this.activeAudio.pause();
          } catch (_) {}
          this.activeAudio = null;
        }
        if (typeof window.speechSynthesis !== "undefined") {
          window.speechSynthesis.cancel();
        }
      },
      async toggleLiveCall() {
        if (!window.HGLiveMeeting) {
          window.showToast("LiveKit Client Missing", "Live meeting manager failed to load.", "bad");
          return;
        }
        if (window.HGLiveMeeting.isActive()) {
          await window.HGLiveMeeting.disconnect();
          return;
        }
        this.stopPlayback();
        try {
          await window.HGLiveMeeting.connect();
        } catch (err) {
          window.showToast("LiveKit Connection Failed", err?.message || String(err), "bad");
        }
      },
      toggleLiveMic() {
        window.HGLiveMeeting?.toggleMic();
      },
      toggleVoiceMode() {
        this.voiceEnabled = !this.voiceEnabled;
        localStorage.setItem("hg-voice-mode", this.voiceEnabled ? "1" : "0");
        if (!this.voiceEnabled) this.stopPlayback();
        window.showToast(
          this.voiceEnabled ? "Voice / Meeting Mode Enabled" : "Default Chat Mode Active",
          this.voiceEnabled ? "Microphone input and Edge TTS replies enabled." : "Switched to silent text chat mode.",
          "ok",
        );
      },
      formattedTime() {
        const m = String(Math.floor(this.elapsedSeconds / 60)).padStart(2, "0");
        const s = String(this.elapsedSeconds % 60).padStart(2, "0");
        return `${m}:${s}`;
      },
      selectAgent(agentId) {
        this.selectedAgent = agentId;
        if (agentId !== "auto") {
          this.threadId = this.threadMap[agentId] || null;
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
        if (this.liveActive) return "Hands-free Live Voice active · Speak naturally";
        return "Text chat ready · Click Start Live Call for hands-free voice";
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
            const audio = new Audio(url);
            this.activeAudio = audio;
            const clearSpeaking = () => {
              URL.revokeObjectURL(url);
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
      async toggleMic() {
        if (this.listening && this.mediaRecorder) {
          this.mediaRecorder.stop();
          this.listening = false;
          return;
        }
        if (navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined") {
          try {
            this.stopPlayback();
            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            this.mediaStream = stream;
            this.mediaChunks = [];
            const rec = new MediaRecorder(stream);
            this.mediaRecorder = rec;
            rec.ondataavailable = (ev) => {
              if (ev.data && ev.data.size > 0) this.mediaChunks.push(ev.data);
            };
            rec.onstop = async () => {
              stream.getTracks().forEach((t) => t.stop());
              const blob = new Blob(this.mediaChunks, { type: rec.mimeType || "audio/webm" });
              if (blob.size < 400) return;
              this.liveStatus = "Transcribing voice…";
              const fd = new FormData();
              fd.append("file", blob, "recording.webm");
              try {
                const res = await fetch("/api/v1/ai/voice/transcribe", {
                  method: "POST",
                  credentials: "same-origin",
                  body: fd,
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data?.error?.message || "Transcription failed");
                if (data.text) {
                  this.prompt = (this.prompt ? `${this.prompt} ` : "") + data.text;
                  await this.sendMessage();
                }
              } catch (err) {
                window.showToast("Voice Transcription Error", err?.message || String(err), "bad");
              } finally {
                this.liveStatus = "Ready";
              }
            };
            rec.start();
            this.listening = true;
            this.liveStatus = "Listening… click Stop when done.";
            return;
          } catch (_) {}
        }

        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!SR) {
          window.showToast("Voice Input Unavailable", "Allow microphone access or use Chrome/Edge.", "bad");
          return;
        }
        if (this.listening && this.recognition) {
          this.recognition.stop();
          this.listening = false;
          return;
        }
        const rec = new SR();
        rec.lang = "en-US";
        rec.interimResults = false;
        rec.onresult = (ev) => {
          const text = ev.results?.[0]?.[0]?.transcript || "";
          if (text) {
            this.prompt = (this.prompt ? `${this.prompt} ` : "") + text;
            this.sendMessage();
          }
        };
        rec.onend = () => {
          this.listening = false;
        };
        this.recognition = rec;
        this.listening = true;
        rec.start();
      },
      async sendMessage() {
        const text = (this.prompt || "").trim();
        if (!text || this.sending) return;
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
          if (this.selectedAgent === "auto" || (!this.threadId && this.selectedAgent === "all")) {
            const resp = await fetch("/api/v1/ai/meeting/ask", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              credentials: "same-origin",
              body: JSON.stringify({
                message: text,
                mode: this.selectedAgent,
                thread_map: this.threadMap,
                last_agent_id: this.lastAgentId,
              }),
            });
            const data = await resp.json();
            if (!resp.ok) {
              throw new Error(data?.error?.message || data?.detail || `HTTP ${resp.status}`);
            }
            this.liveStatus = data.reason || "Routed";
            const dispatches = data.dispatches || [];
            if (dispatches.length === 1) {
              this.lastAgentId = dispatches[0].agent_id;
            }
            const writingMap = {};
            dispatches.forEach((d) => {
              if (d.agent_id) writingMap[d.agent_id] = "writing";
            });
            this.localAgentStates = writingMap;
            for (const d of dispatches) {
              this.threadMap[d.agent_id] = d.thread_id;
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
            if (!(this.voiceEnabled && this.ttsEnabled && dispatches.length === 1)) {
              this.writingTimer = setTimeout(() => {
                this.localAgentStates = {};
              }, 1100);
            }
            return;
          }

          if (!this.threadId) {
            const tRes = await fetch("/api/v1/ai/threads", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              credentials: "same-origin",
              body: JSON.stringify({ agent_id: this.selectedAgent, title: text.slice(0, 48) }),
            });
            const tData = await tRes.json();
            this.threadId = tData.id;
            this.threadMap[this.selectedAgent] = tData.id;
          }
          const mRes = await fetch(`/api/v1/ai/threads/${encodeURIComponent(this.threadId)}/messages`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify({ content: text }),
          });
          const mData = await mRes.json();
          const reply = mData?.reply?.content || mData?.error?.message || "No response received.";
          this.lastAgentId = this.selectedAgent;
          this.localAgentStates = { [this.selectedAgent]: "writing" };
          this.messages.push({ role: "assistant", content: reply, agent: this.selectedAgent });
          if (this.voiceEnabled && this.ttsEnabled) {
            await this.speakReply(reply, "", this.selectedAgent);
          } else {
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
  document.addEventListener("htmx:afterSwap", () => {
    restoreSettingsTab();
    window.refreshHubAiStatus();
  });
})();
