/* Global Persistent LiveKit Meeting Manager + Header Pill + Soft Navigation.
 * Keeps the WebRTC voice call alive while navigating across Django pages.
 */
(function () {
  "use strict";

  const STORAGE_KEY = "hg_live_meeting_v1";
  const listeners = new Set();
  const state = {
    active: false,
    connecting: false,
    micEnabled: true,
    roomName: "",
    startedAt: 0,
    speakerName: "",
    speakerRole: "",
    speakerStatus: "", // "thinking" | "speaking" | ""
    routeText: "",
    transcript: [], // { isUser, name, role, accent, text, time }
  };

  let lkRoom = null;
  const audioEls = [];
  let speakTimer = null;

  function saveSession() {
    try {
      if (!state.active) return;
      sessionStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          active: true,
          roomName: state.roomName,
          startedAt: state.startedAt,
          transcript: state.transcript.slice(-50),
        })
      );
    } catch {}
  }

  function clearSession() {
    try { sessionStorage.removeItem(STORAGE_KEY); } catch {}
  }

  function csrfToken() {
    const row = document.cookie.split("; ").find((c) => c.startsWith("csrftoken="));
    return row ? decodeURIComponent(row.split("=")[1]) : "";
  }

  function emit() {
    saveSession();
    renderHeaderPill();
    listeners.forEach((fn) => {
      try { fn({ ...state }); } catch {}
    });
  }

  function addTranscript(entry) {
    const now = Date.now();
    const last = state.transcript[state.transcript.length - 1];
    if (last && last.isUser === entry.isUser && last.name === entry.name && last.text === entry.text && now - (last._ts || 0) < 3000) {
      return;
    }
    state.transcript.push({
      ...entry,
      _ts: now,
      time: entry.time || new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    });
    if (state.transcript.length > 100) state.transcript.shift();
  }

  function renderHeaderPill() {
    const pill = document.getElementById("hg-live-pill");
    const startBtn = document.getElementById("hg-live-start");
    if (!pill) return;
    if (!state.active && !state.connecting) {
      pill.hidden = true;
      if (startBtn) {
        startBtn.hidden = false;
        startBtn.disabled = false;
      }
      return;
    }
    if (startBtn) startBtn.hidden = true;
    pill.hidden = false;
    const label = document.getElementById("hg-live-pill-text");
    const micBtn = document.getElementById("hg-live-pill-mic");
    if (label) {
      if (state.connecting) {
        label.textContent = "Connecting…";
      } else if (state.speakerName && state.speakerStatus === "speaking") {
        label.textContent = `${state.speakerName} speaking…`;
      } else if (state.speakerName && state.speakerStatus === "thinking") {
        label.textContent = `${state.speakerName} thinking…`;
      } else {
        label.textContent = state.micEnabled ? "Live Meeting · Mic ON" : "Live Meeting · Muted";
      }
    }
    if (micBtn) {
      micBtn.title = state.micEnabled ? "Mute mic" : "Unmute mic";
      micBtn.innerHTML = state.micEnabled
        ? '<i class="fa-solid fa-microphone text-[11px]"></i>'
        : '<i class="fa-solid fa-microphone-slash text-[11px] text-bad"></i>';
    }
  }

  async function disconnect({ keepSession = false } = {}) {
    clearTimeout(speakTimer);
    if (!keepSession) clearSession();
    if (lkRoom) {
      try { await lkRoom.disconnect(); } catch {}
      lkRoom = null;
    }
    audioEls.forEach((el) => el.remove());
    audioEls.length = 0;
    state.active = false;
    state.connecting = false;
    state.micEnabled = true;
    state.roomName = "";
    state.startedAt = 0;
    state.speakerName = "";
    state.speakerRole = "";
    state.speakerStatus = "";
    state.routeText = "Live call ended.";
    emit();
  }

  async function connect(resumeRoom = "") {
    if (state.active || state.connecting) return;
    if (!window.LivekitClient) {
      throw new Error("LiveKit client library is not loaded.");
    }
    state.connecting = true;
    state.routeText = resumeRoom ? "Reconnecting to live meeting…" : "Connecting to LiveKit room…";
    emit();

    try {
      const tokenUrl = resumeRoom
        ? `/api/ai/meeting/token?room=${encodeURIComponent(resumeRoom)}`
        : "/api/ai/meeting/token";
      const res = await fetch(tokenUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.message || "Could not get LiveKit token.");

      const { Room, RoomEvent } = window.LivekitClient;
      const room = new Room({ adaptiveStream: true, dynacast: true });

      room.on(RoomEvent.TrackSubscribed, (track) => {
        if (track.kind === "audio") {
          const el = track.attach();
          el.autoplay = true;
          document.body.appendChild(el);
          audioEls.push(el);
        }
      });

      room.on(RoomEvent.DataReceived, (payload) => {
        try {
          const ev = JSON.parse(new TextDecoder().decode(payload));
          if (ev.type === "user_transcript" && ev.text) {
            addTranscript({ isUser: true, name: "You", text: ev.text });
            emit();
          } else if (ev.type === "route_info") {
            state.routeText = `${ev.reason} → ${ev.agents}`;
            emit();
          } else if (ev.type === "agent_status") {
            state.speakerName = ev.agent_name || "";
            state.speakerRole = ev.role || "";
            state.speakerStatus = ev.status || "thinking";
            emit();
          } else if (ev.type === "agent_reply") {
            clearTimeout(speakTimer);
            state.speakerName = ev.agent_name || "";
            state.speakerRole = ev.role || "";
            state.speakerStatus = "speaking";
            addTranscript({
              isUser: false,
              name: ev.agent_name,
              role: ev.role,
              accent: ev.accent,
              text: ev.text || "",
            });
            emit();
            speakTimer = setTimeout(() => {
              if (state.speakerStatus === "speaking") {
                state.speakerStatus = "";
                state.speakerName = "";
                emit();
              }
            }, 8000);
          }
        } catch {
          // Ignore non-JSON data packets
        }
      });

      room.on(RoomEvent.Disconnected, () => {
        disconnect();
      });

      await room.connect(data.url, data.token);
      await room.localParticipant.setMicrophoneEnabled(true);

      lkRoom = room;
      state.active = true;
      state.connecting = false;
      state.micEnabled = true;
      state.roomName = data.room;
      state.startedAt = state.startedAt || Date.now();
      state.routeText = `Connected (${data.room}) · Speak naturally anytime`;
      emit();
    } catch (err) {
      await disconnect();
      throw err;
    }
  }

  async function toggleMic() {
    if (!lkRoom || !state.active) return;
    const next = !state.micEnabled;
    await lkRoom.localParticipant.setMicrophoneEnabled(next);
    state.micEnabled = next;
    emit();
  }

  // ---- Soft Navigation (keeps WebRTC call alive across pages) -------------------------
  let navigating = false;

  async function softNavigate(url, push = true) {
    if (navigating) return;
    navigating = true;
    try {
      const res = await fetch(url, { credentials: "same-origin", headers: { "X-Requested-With": "HGLiveNav" } });
      if (!res.ok || !res.headers.get("content-type")?.includes("text/html")) {
        window.location.href = url;
        return;
      }
      const html = await res.text();
      const doc = new DOMParser().parseFromString(html, "text/html");
      const newMain = doc.querySelector("main");
      const curMain = document.querySelector("main");
      if (!newMain || !curMain) {
        window.location.href = url;
        return;
      }

      document.title = doc.title;
      curMain.replaceWith(newMain);

      const newSide = doc.querySelector("#sidebar");
      const curSide = document.querySelector("#sidebar");
      if (newSide && curSide) curSide.replaceWith(newSide);

      const newNav = doc.querySelector("header .hidden.sm\\:flex");
      const curNav = document.querySelector("header .hidden.sm\\:flex");
      if (newNav && curNav) curNav.replaceWith(newNav);

      if (push) history.pushState({ hgSoft: true }, "", url);

      // Re-run inline/external scripts inside the newly swapped <main>
      const scripts = Array.from(newMain.querySelectorAll("script"));
      for (const oldScript of scripts) {
        const s = document.createElement("script");
        for (const attr of oldScript.attributes) s.setAttribute(attr.name, attr.value);
        if (!oldScript.src) s.textContent = oldScript.textContent;
        await new Promise((resolve) => {
          if (s.src) {
            s.onload = resolve;
            s.onerror = resolve;
          }
          oldScript.replaceWith(s);
          if (!s.src) resolve();
        });
      }

      if (window.Alpine && typeof window.Alpine.initTree === "function") {
        window.Alpine.initTree(newMain);
      }
      window.scrollTo(0, 0);
      renderHeaderPill();
    } catch {
      window.location.href = url;
    } finally {
      navigating = false;
    }
  }

  document.addEventListener("click", (e) => {
    if (!state.active) return;
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = e.target.closest("a[href]");
    if (!a) return;
    if (a.target && a.target !== "_self") return;
    if (a.hasAttribute("download")) return;
    const href = a.getAttribute("href") || "";
    if (!href || href.startsWith("#") || href.startsWith("mailto:") || href.startsWith("tel:")) return;
    let url;
    try { url = new URL(href, location.origin); } catch { return; }
    if (url.origin !== location.origin) return;
    if (url.pathname.startsWith("/admin/") || url.pathname.startsWith("/accounts/logout")) return;
    e.preventDefault();
    softNavigate(url.pathname + url.search + url.hash, true);
  });

  window.addEventListener("popstate", () => {
    if (state.active) softNavigate(location.pathname + location.search + location.hash, false);
  });

  document.addEventListener("DOMContentLoaded", () => {
    renderHeaderPill();
    const startBtn = document.getElementById("hg-live-start");
    const micBtn = document.getElementById("hg-live-pill-mic");
    const endBtn = document.getElementById("hg-live-pill-end");
    if (startBtn) {
      startBtn.onclick = async (e) => {
        e.preventDefault();
        startBtn.disabled = true;
        try {
          await connect();
        } catch (err) {
          startBtn.disabled = false;
          const msg = err?.message || "Could not start live meeting.";
          if (window.Alpine && window.showToast) window.showToast(msg, "error");
          else alert(msg);
        }
      };
    }
    if (micBtn) micBtn.onclick = (e) => { e.preventDefault(); e.stopPropagation(); toggleMic(); };
    if (endBtn) endBtn.onclick = (e) => { e.preventDefault(); e.stopPropagation(); disconnect(); };

    // Auto-reconnect after a manual browser refresh (Cmd+R / F5)
    try {
      const raw = sessionStorage.getItem(STORAGE_KEY);
      if (raw) {
        const saved = JSON.parse(raw);
        if (saved && saved.active && saved.roomName) {
          if (Array.isArray(saved.transcript)) state.transcript = saved.transcript;
          if (saved.startedAt) state.startedAt = saved.startedAt;
          connect(saved.roomName).catch(() => clearSession());
        }
      }
    } catch {}
  });

  window.HGLiveMeeting = {
    connect,
    disconnect,
    toggleMic,
    isActive: () => state.active,
    getState: () => ({ ...state }),
    subscribe(fn) {
      listeners.add(fn);
      fn({ ...state });
      return () => listeners.delete(fn);
    },
  };
})();
