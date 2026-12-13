/* Global Persistent LiveKit Meeting Manager + Header Pill + Soft Navigation.
 * Keeps the WebRTC voice call alive while navigating across FastAPI pages.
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
    speakerAgentId: "",
    speakerName: "",
    speakerRole: "",
    speakerStatus: "", // "thinking" | "writing" | "speaking" | "listening" | ""
    agentStatuses: {}, // { [agent_id]: "thinking" | "writing" | "speaking" }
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
        }),
      );
    } catch (_) {}
  }

  function clearSession() {
    try {
      sessionStorage.removeItem(STORAGE_KEY);
    } catch (_) {}
  }

  function emit() {
    saveSession();
    renderHeaderPill();
    listeners.forEach((fn) => {
      try {
        fn({ ...state });
      } catch (_) {}
    });
  }

  function addTranscript(entry) {
    const now = Date.now();
    const last = state.transcript[state.transcript.length - 1];
    if (
      last &&
      last.isUser === entry.isUser &&
      last.name === entry.name &&
      last.text === entry.text &&
      now - (last._ts || 0) < 3000
    ) {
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
        label.textContent = state.micEnabled ? "Live · Mic ON" : "Live · Muted";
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
      try {
        await lkRoom.disconnect();
      } catch (_) {}
      lkRoom = null;
    }
    audioEls.forEach((el) => el.remove());
    audioEls.length = 0;
    state.active = false;
    state.connecting = false;
    state.micEnabled = true;
    state.roomName = "";
    state.startedAt = 0;
    state.speakerAgentId = "";
    state.speakerName = "";
    state.speakerRole = "";
    state.speakerStatus = "";
    state.agentStatuses = {};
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
        ? `/api/v1/ai/meeting/token?room=${encodeURIComponent(resumeRoom)}`
        : "/api/v1/ai/meeting/token";
      const res = await fetch(tokenUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const msg = data?.error?.message || data?.detail || "Could not get LiveKit token.";
        throw new Error(msg);
      }

      const { Room, RoomEvent } = window.LivekitClient;
      const room = new Room({ adaptiveStream: true, dynacast: true });
      lkRoom = room;

      room.on(RoomEvent.TrackSubscribed, (track) => {
        if (track.kind === "audio") {
          const el = track.attach();
          el.autoplay = true;
          el.style.display = "none";
          document.body.appendChild(el);
          audioEls.push(el);
        }
      });

      room.on(RoomEvent.DataReceived, (payload) => {
        try {
          const msg = JSON.parse(new TextDecoder().decode(payload));
          if (msg.type === "user_transcript" && msg.text) {
            addTranscript({
              isUser: true,
              name: "You",
              role: "Voice",
              accent: "#111827",
              text: msg.text,
            });
          } else if (msg.type === "route_info") {
            state.routeText = `Live: ${msg.agents || ""} · ${msg.reason || ""}`;
          } else if (msg.type === "agent_status") {
            const nextStatus = msg.status || "thinking";
            state.speakerAgentId = msg.agent_id || "";
            if (msg.agent_name) state.speakerName = msg.agent_name;
            if (msg.role) state.speakerRole = msg.role;
            state.speakerStatus = nextStatus;
            if (nextStatus === "listening") {
              state.agentStatuses = {};
              state.speakerName = "";
              state.speakerAgentId = "";
            } else if (msg.agent_id) {
              state.agentStatuses = { [msg.agent_id]: nextStatus };
            }
          } else if (msg.type === "agent_reply") {
            state.speakerAgentId = msg.agent_id || "";
            state.speakerName = msg.agent_name || "";
            state.speakerRole = msg.role || "";
            state.speakerStatus = "speaking";
            if (msg.agent_id) {
              state.agentStatuses = { [msg.agent_id]: "speaking" };
            }
            addTranscript({
              isUser: false,
              name: msg.agent_name || "AI",
              role: msg.role || "Specialist",
              accent: msg.accent || "#4f46e5",
              text: msg.text || "",
            });
            clearTimeout(speakTimer);
            speakTimer = setTimeout(() => {
              state.speakerStatus = "";
              state.speakerName = "";
              state.speakerAgentId = "";
              state.agentStatuses = {};
              emit();
            }, 15000);
          }
          emit();
        } catch (_) {}
      });

      room.on(RoomEvent.Disconnected, () => {
        disconnect({ keepSession: false });
      });

      await room.connect(data.url, data.token);
      await room.localParticipant.setMicrophoneEnabled(true);

      state.active = true;
      state.connecting = false;
      state.micEnabled = true;
      state.roomName = data.room;
      state.startedAt = state.startedAt || Date.now();
      state.routeText = `Live call connected (${data.room}). Speak anytime.`;
      emit();
    } catch (err) {
      clearSession();
      await disconnect({ keepSession: false });
      throw err;
    }
  }

  async function toggleMic() {
    if (!lkRoom || !state.active) return;
    const next = !state.micEnabled;
    await lkRoom.localParticipant.setMicrophoneEnabled(next);
    state.micEnabled = next;
    state.routeText = next ? "Live · Microphone active" : "Live · Microphone muted";
    emit();
  }

  function wireHeaderControls() {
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
          if (window.showToast) window.showToast("LiveKit Unavailable", msg, "bad");
          else alert(msg);
        }
      };
    }
    if (micBtn) {
      micBtn.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        toggleMic();
      };
    }
    if (endBtn) {
      endBtn.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        disconnect();
      };
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    wireHeaderControls();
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
    } catch (_) {}
  });

  window.HGLiveMeeting = {
    connect,
    disconnect,
    toggleMic,
    wireHeaderControls,
    isActive: () => state.active,
    getState: () => ({ ...state }),
    subscribe(fn) {
      listeners.add(fn);
      fn({ ...state });
      return () => listeners.delete(fn);
    },
  };
})();
