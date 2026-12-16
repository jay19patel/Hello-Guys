/* Global Persistent Realtime AI Voice Call Manager (FastAPI WebSocket + Browser VAD).
 * Keeps hands-free voice call with instant barge-in alive across HTMX page navigation.
 */
(function () {
  "use strict";

  const STORAGE_KEY = "hg_live_meeting_v1";
  const TARGET_SAMPLE_RATE = 16000;
  const PREROLL_MS = 350;
  const ONSET_IDLE_MS = 95;
  const ONSET_BARGE_MS = 185;
  const SILENCE_HANGOVER_MS = 680;
  const MIN_SPEECH_MS = 260;
  const MAX_UTTERANCE_MS = 20000;
  const PING_INTERVAL_MS = 20000;

  const listeners = new Set();
  const state = {
    active: false,
    connecting: false,
    micEnabled: true,
    callId: "",
    mode: "auto",
    threadId: "",
    startedAt: 0,
    callPhase: "", // "listening" | "transcribing" | "thinking" | "speaking" | "muted" | ""
    micLevel: 0,
    speakerAgentId: "",
    speakerName: "",
    speakerRole: "",
    speakerStatus: "",
    agentStatuses: {},
    routeText: "",
    transcript: [], // { isUser, name, role, accent, text, time }
  };

  let ws = null;
  let audioCtx = null;
  let mediaStream = null;
  let micSource = null;
  let processorNode = null;
  let silentGain = null;
  let pingTimer = null;

  // Turn & playback synchronization
  let minAcceptedTurnId = 0;
  let currentBackendTurnId = 0;
  let audioEndTurnId = -1;
  let playbackChain = Promise.resolve();
  let activeBufferSource = null;
  let isPlayingAudio = false;
  let queuedAudioCount = 0;

  // Browser fallback SpeechRecognition (used only when server Whisper STT is unavailable)
  let fallbackRecognition = null;
  let usingBrowserSttFallback = false;
  let fallbackCooldownUntil = 0;

  // VAD state (16kHz mono float samples)
  let vadSpeaking = false;
  let speechChunks = [];
  let speechSampleCount = 0;
  let voicedMs = 0;
  let onsetMs = 0;
  let lastVoiceTs = 0;
  let prerollSamples = new Float32Array(0);
  let noiseFloor = 0.008;
  let calibrationSamples = 0;
  let calibrationAccum = 0;

  function saveSession() {
    try {
      if (!state.active) return;
      sessionStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          active: true,
          mode: state.mode,
          threadId: state.threadId || "",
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
      } else if (state.callPhase === "transcribing") {
        label.textContent = "Listening…";
      } else {
        label.textContent = state.micEnabled ? "Live · Speak Anytime" : "Live · Muted";
      }
    }
    if (micBtn) {
      micBtn.title = state.micEnabled ? "Mute mic" : "Unmute mic";
      micBtn.innerHTML = state.micEnabled
        ? '<i class="fa-solid fa-microphone text-[11px]"></i>'
        : '<i class="fa-solid fa-microphone-slash text-[11px] text-bad"></i>';
    }
  }

  function playCallTone(kind) {
    if (!audioCtx || audioCtx.state === "closed") return;
    try {
      const now = audioCtx.currentTime;
      const freqs = kind === "connect" ? [440, 587.33] : [480, 320];
      freqs.forEach((hz, idx) => {
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.type = "sine";
        osc.frequency.value = hz;
        const start = now + idx * 0.1;
        gain.gain.setValueAtTime(0.0001, start);
        gain.gain.exponentialRampToValueAtTime(0.035, start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.11);
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(start);
        osc.stop(start + 0.12);
      });
    } catch (_) {}
  }

  function stopAudioPlayback() {
    queuedAudioCount = 0;
    isPlayingAudio = false;
    if (activeBufferSource) {
      try {
        activeBufferSource.onended = null;
        activeBufferSource.stop();
        activeBufferSource.disconnect();
      } catch (_) {}
      activeBufferSource = null;
    }
    playbackChain = Promise.resolve();
  }

  function interrupt({ sendSignal = true } = {}) {
    minAcceptedTurnId = Math.max(minAcceptedTurnId, currentBackendTurnId + 1);
    stopAudioPlayback();
    state.speakerStatus = "";
    state.speakerName = "";
    state.speakerAgentId = "";
    state.agentStatuses = {};
    state.callPhase = state.micEnabled ? "listening" : "muted";
    state.routeText = state.micEnabled ? "Listening… speak naturally." : "Microphone muted.";
    if (sendSignal && ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(JSON.stringify({ type: "interrupt" }));
      } catch (_) {}
    }
    emit();
  }

  function base64ToArrayBuffer(b64) {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) {
      bytes[i] = bin.charCodeAt(i);
    }
    return bytes.buffer;
  }

  function enqueueAudioChunk(msg) {
    const turnId = Number(msg.turn_id || 0);
    if (turnId < minAcceptedTurnId || !msg.b64 || !audioCtx) return;

    queuedAudioCount += 1;
    const rawBuf = base64ToArrayBuffer(msg.b64);
    const decodePromise = audioCtx.decodeAudioData(rawBuf.slice(0));

    playbackChain = playbackChain
      .then(async () => {
        if (!state.active || turnId < minAcceptedTurnId || !audioCtx) return;
        if (audioCtx.state === "suspended") {
          await audioCtx.resume();
        }
        const decoded = await decodePromise;
        if (!state.active || turnId < minAcceptedTurnId || !audioCtx) return;

        await new Promise((resolve) => {
          const src = audioCtx.createBufferSource();
          src.buffer = decoded;
          src.connect(audioCtx.destination);
          activeBufferSource = src;
          isPlayingAudio = true;
          if (usingBrowserSttFallback && fallbackRecognition) {
            try {
              fallbackRecognition.abort();
            } catch (_) {}
          }
          state.callPhase = "speaking";
          state.speakerAgentId = msg.agent_id || state.speakerAgentId;
          state.speakerName = msg.agent_name || state.speakerName;
          state.speakerStatus = "speaking";
          if (state.speakerAgentId) {
            state.agentStatuses = { [state.speakerAgentId]: "speaking" };
          }
          emit();

          src.onended = () => {
            if (activeBufferSource === src) activeBufferSource = null;
            resolve();
          };
          try {
            src.start(0);
          } catch (_) {
            resolve();
          }
        });
      })
      .catch(() => {})
      .finally(() => {
        queuedAudioCount = Math.max(0, queuedAudioCount - 1);
        if (queuedAudioCount === 0 && !activeBufferSource && audioEndTurnId >= turnId) {
          isPlayingAudio = false;
          if (usingBrowserSttFallback) {
            fallbackCooldownUntil = performance.now() + 500;
            setTimeout(() => {
              if (usingBrowserSttFallback && fallbackRecognition && state.active && state.micEnabled && !isPlayingAudio) {
                try {
                  fallbackRecognition.start();
                } catch (_) {}
              }
            }, 520);
          }
          state.speakerStatus = "";
          state.speakerName = "";
          state.speakerAgentId = "";
          state.agentStatuses = {};
          state.callPhase = state.micEnabled ? "listening" : "muted";
          state.routeText = state.micEnabled
            ? "Hands-free live · Speak anytime."
            : "Microphone muted.";
          emit();
        }
      });
  }

  function downsampleTo16k(float32, srcRate) {
    if (srcRate === TARGET_SAMPLE_RATE) return new Float32Array(float32);
    const ratio = srcRate / TARGET_SAMPLE_RATE;
    const outLen = Math.max(1, Math.round(float32.length / ratio));
    const out = new Float32Array(outLen);
    for (let i = 0; i < outLen; i += 1) {
      const idx = i * ratio;
      const i0 = Math.floor(idx);
      const i1 = Math.min(float32.length - 1, i0 + 1);
      const frac = idx - i0;
      out[i] = float32[i0] * (1 - frac) + float32[i1] * frac;
    }
    return out;
  }

  function encodeWav16k(chunks, totalSamples) {
    const wavBuf = new ArrayBuffer(44 + totalSamples * 2);
    const view = new DataView(wavBuf);
    const writeStr = (offset, s) => {
      for (let i = 0; i < s.length; i += 1) view.setUint8(offset + i, s.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + totalSamples * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true); // PCM chunk size
    view.setUint16(20, 1, true); // PCM format
    view.setUint16(22, 1, true); // mono
    view.setUint32(24, TARGET_SAMPLE_RATE, true);
    view.setUint32(28, TARGET_SAMPLE_RATE * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, totalSamples * 2, true);

    let offset = 44;
    for (const chunk of chunks) {
      for (let i = 0; i < chunk.length; i += 1) {
        const clamped = Math.max(-1, Math.min(1, chunk[i]));
        view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
        offset += 2;
      }
    }
    return wavBuf;
  }

  function appendPreroll(samples) {
    const maxLen = Math.round((TARGET_SAMPLE_RATE * PREROLL_MS) / 1000);
    const combined = new Float32Array(prerollSamples.length + samples.length);
    combined.set(prerollSamples, 0);
    combined.set(samples, prerollSamples.length);
    prerollSamples =
      combined.length > maxLen ? combined.slice(combined.length - maxLen) : combined;
  }

  function resetVadCapture() {
    vadSpeaking = false;
    speechChunks = [];
    speechSampleCount = 0;
    voicedMs = 0;
    onsetMs = 0;
    lastVoiceTs = 0;
  }

  function flushSpeechTurn() {
    const capturedMs = voicedMs;
    const chunks = speechChunks;
    const count = speechSampleCount;
    resetVadCapture();

    if (capturedMs < MIN_SPEECH_MS || count < 1600) return;
    if (!ws || ws.readyState !== WebSocket.OPEN || usingBrowserSttFallback) return;

    const wav = encodeWav16k(chunks, count);
    try {
      ws.send(wav);
      state.callPhase = "transcribing";
      state.routeText = "Understanding your voice…";
      emit();
    } catch (_) {}
  }

  function processMicFrame(inputFloat32, srcRate) {
    if (!state.active || !state.micEnabled || usingBrowserSttFallback) {
      state.micLevel = 0;
      return;
    }
    const pcm16k = downsampleTo16k(inputFloat32, srcRate);
    let sumSq = 0;
    for (let i = 0; i < pcm16k.length; i += 1) {
      sumSq += pcm16k[i] * pcm16k[i];
    }
    const rms = Math.sqrt(sumSq / pcm16k.length);
    const frameMs = (pcm16k.length / TARGET_SAMPLE_RATE) * 1000;

    // Normalized visual meter 0..1
    const level = Math.min(1, rms * 14);
    if (Math.abs(level - state.micLevel) > 0.06) {
      state.micLevel = level;
      listeners.forEach((fn) => {
        try {
          fn({ ...state });
        } catch (_) {}
      });
    }

    // Calibrate room noise during first ~350ms
    if (calibrationSamples < 10 && !isPlayingAudio) {
      calibrationAccum += rms;
      calibrationSamples += 1;
      noiseFloor = Math.max(0.004, (calibrationAccum / calibrationSamples) * 1.1);
    } else if (!vadSpeaking && !isPlayingAudio && rms < noiseFloor * 2.0) {
      noiseFloor = noiseFloor * 0.96 + rms * 0.04;
    }

    const baseThreshold = Math.min(0.065, Math.max(0.015, noiseFloor * 2.8));
    const aiSpeaking = isPlayingAudio || state.speakerStatus === "speaking";
    const activeThreshold = aiSpeaking ? Math.max(0.032, baseThreshold * 1.55) : baseThreshold;
    const neededOnsetMs = aiSpeaking ? ONSET_BARGE_MS : ONSET_IDLE_MS;
    const isVoice = rms >= activeThreshold;
    const now = performance.now();

    if (!vadSpeaking) {
      appendPreroll(pcm16k);
      if (isVoice) {
        onsetMs += frameMs;
        if (onsetMs >= neededOnsetMs) {
          vadSpeaking = true;
          speechChunks = prerollSamples.length ? [prerollSamples, pcm16k] : [pcm16k];
          speechSampleCount = prerollSamples.length + pcm16k.length;
          voicedMs = onsetMs;
          lastVoiceTs = now;
          prerollSamples = new Float32Array(0);
          if (aiSpeaking) {
            interrupt({ sendSignal: true });
          } else if (state.callPhase === "listening" || !state.callPhase) {
            state.routeText = "Listening…";
            emit();
          }
        }
      } else {
        onsetMs = 0;
      }
      return;
    }

    speechChunks.push(pcm16k);
    speechSampleCount += pcm16k.length;
    if (isVoice) {
      voicedMs += frameMs;
      lastVoiceTs = now;
    }

    const totalMs = (speechSampleCount / TARGET_SAMPLE_RATE) * 1000;
    if (now - lastVoiceTs >= SILENCE_HANGOVER_MS || totalMs >= MAX_UTTERANCE_MS) {
      flushSpeechTurn();
    }
  }

  function startBrowserSttFallback() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) return false;
    usingBrowserSttFallback = true;
    try {
      const rec = new SR();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = "en-IN";
      rec.onresult = (ev) => {
        if (
          !state.active ||
          !state.micEnabled ||
          isPlayingAudio ||
          state.speakerStatus === "speaking" ||
          performance.now() < fallbackCooldownUntil
        ) {
          return;
        }
        let finalText = "";
        for (let i = ev.resultIndex; i < ev.results.length; i += 1) {
          const res = ev.results[i];
          if (res.isFinal) finalText += " " + (res[0]?.transcript || "");
        }
        const cleaned = finalText.trim();
        if (cleaned) sendText(cleaned);
      };
      rec.onend = () => {
        if (state.active && usingBrowserSttFallback && state.micEnabled && !isPlayingAudio) {
          setTimeout(() => {
            if (state.active && usingBrowserSttFallback && state.micEnabled && !isPlayingAudio) {
              try {
                rec.start();
              } catch (_) {}
            }
          }, 250);
        }
      };
      rec.start();
      fallbackRecognition = rec;
      return true;
    } catch (_) {
      usingBrowserSttFallback = false;
      return false;
    }
  }

  function stopMicCapture() {
    resetVadCapture();
    prerollSamples = new Float32Array(0);
    if (fallbackRecognition) {
      try {
        fallbackRecognition.onend = null;
        fallbackRecognition.stop();
      } catch (_) {}
      fallbackRecognition = null;
    }
    usingBrowserSttFallback = false;
    if (processorNode) {
      try {
        processorNode.onaudioprocess = null;
        processorNode.disconnect();
      } catch (_) {}
      processorNode = null;
    }
    if (micSource) {
      try {
        micSource.disconnect();
      } catch (_) {}
      micSource = null;
    }
    if (silentGain) {
      try {
        silentGain.disconnect();
      } catch (_) {}
      silentGain = null;
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
    }
  }

  async function disconnect({ keepSession = false } = {}) {
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
    }
    if (!keepSession) clearSession();
    const wasActive = state.active;
    stopAudioPlayback();
    stopMicCapture();
    if (ws) {
      try {
        ws.onopen = null;
        ws.onmessage = null;
        ws.onerror = null;
        ws.onclose = null;
        if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
          ws.close();
        }
      } catch (_) {}
      ws = null;
    }
    if (wasActive && audioCtx) playCallTone("end");
    const closingCtx = audioCtx;
    audioCtx = null;
    if (closingCtx && closingCtx.state !== "closed") {
      const delay = wasActive ? 220 : 0;
      setTimeout(() => {
        if (closingCtx.state !== "closed") {
          closingCtx.close().catch(() => {});
        }
      }, delay);
    }

    state.active = false;
    state.connecting = false;
    state.micEnabled = true;
    state.callId = "";
    state.threadId = "";
    state.startedAt = 0;
    state.callPhase = "";
    state.micLevel = 0;
    state.speakerAgentId = "";
    state.speakerName = "";
    state.speakerRole = "";
    state.speakerStatus = "";
    state.agentStatuses = {};
    state.routeText = "Call ended.";
    emit();
  }

  function handleServerEvent(msg) {
    if (!msg || typeof msg !== "object") return;
    const turnId = Number(msg.turn_id || 0);
    if (turnId > currentBackendTurnId) currentBackendTurnId = turnId;

    if (msg.type === "ready") {
      state.callId = msg.call_id || state.callId;
      state.callPhase = "listening";
      state.routeText = "Live call connected. Speak naturally anytime.";
      emit();
      return;
    }

    if (msg.type === "interrupted") {
      stopAudioPlayback();
      state.speakerStatus = "";
      state.speakerName = "";
      state.speakerAgentId = "";
      state.agentStatuses = {};
      state.callPhase = state.micEnabled ? "listening" : "muted";
      state.routeText = "Listening…";
      emit();
      return;
    }

    if (turnId && turnId < minAcceptedTurnId && msg.type !== "error") {
      return;
    }

    if (msg.type === "status") {
      state.callPhase = msg.status || "listening";
      if (msg.agent_id) {
        state.speakerAgentId = msg.agent_id;
        state.speakerName = msg.agent_name || msg.agent_id;
        state.speakerRole = msg.role || "";
        state.speakerStatus = msg.status || "";
        state.agentStatuses = { [msg.agent_id]: msg.status || "thinking" };
      } else {
        state.speakerStatus = "";
        state.speakerName = "";
        state.speakerAgentId = "";
        state.agentStatuses = {};
      }
      if (msg.text) state.routeText = msg.text;
      emit();
      return;
    }

    if (msg.type === "route_info") {
      state.routeText = `${msg.reason || "Routed"} -> ${msg.agents || ""}`;
      emit();
      return;
    }

    if (msg.type === "transcript" && msg.text) {
      if (msg.thread_id) state.threadId = msg.thread_id;
      addTranscript({
        isUser: msg.role === "user",
        name: msg.agent_name || (msg.role === "user" ? "You (Voice)" : "Assistant"),
        role: msg.role_label || "",
        accent: msg.accent || "#3B3F9E",
        text: msg.text,
        threadId: msg.thread_id || state.threadId || "",
      });
      emit();
      return;
    }

    if (msg.type === "audio") {
      enqueueAudioChunk(msg);
      return;
    }

    if (msg.type === "audio_end") {
      audioEndTurnId = Math.max(audioEndTurnId, turnId);
      if (queuedAudioCount === 0 && !activeBufferSource) {
        isPlayingAudio = false;
        state.speakerStatus = "";
        state.speakerName = "";
        state.speakerAgentId = "";
        state.agentStatuses = {};
        state.callPhase = state.micEnabled ? "listening" : "muted";
        state.routeText = "Hands-free live · Speak anytime.";
        emit();
      }
      return;
    }

    if (msg.type === "stt_unavailable") {
      const startedFallback = !usingBrowserSttFallback && startBrowserSttFallback();
      const note = startedFallback
        ? "Server Whisper STT offline — switched to browser speech input."
        : "Whisper STT is offline. Configure Groq STT in Settings or run ./run-ai.sh.";
      state.callPhase = "listening";
      state.routeText = note;
      if (window.showToast) {
        window.showToast(
          startedFallback ? "Browser Speech Fallback" : "Whisper STT Offline",
          note,
          startedFallback ? "warn" : "bad",
        );
      }
      emit();
      return;
    }

    if (msg.type === "error") {
      state.callPhase = state.micEnabled ? "listening" : "muted";
      state.speakerStatus = "";
      state.agentStatuses = {};
      state.routeText = msg.message || "Voice error occurred.";
      if (window.showToast) window.showToast("Voice Call Notice", state.routeText, "bad");
      emit();
    }
  }

  async function connect({ mode = "auto", threadId = "" } = {}) {
    if (state.active || state.connecting) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("Microphone access is not available in this browser.");
    }

    state.connecting = true;
    state.mode = mode || "auto";
    state.threadId = threadId || "";
    state.routeText = "Starting microphone & voice call…";
    minAcceptedTurnId = 0;
    currentBackendTurnId = 0;
    audioEndTurnId = -1;
    calibrationSamples = 0;
    calibrationAccum = 0;
    emit();

    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      audioCtx = new AudioCtx();
      if (audioCtx.state === "suspended") {
        await audioCtx.resume();
      }

      mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });

      micSource = audioCtx.createMediaStreamSource(mediaStream);
      processorNode = audioCtx.createScriptProcessor(2048, 1, 1);
      silentGain = audioCtx.createGain();
      silentGain.gain.value = 0;
      processorNode.onaudioprocess = (ev) => {
        const channel = ev.inputBuffer.getChannelData(0);
        processMicFrame(channel, audioCtx.sampleRate);
      };
      micSource.connect(processorNode);
      processorNode.connect(silentGain);
      silentGain.connect(audioCtx.destination);

      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      const tidPart = state.threadId
        ? `&thread_id=${encodeURIComponent(state.threadId)}`
        : "";
      const url = `${proto}//${window.location.host}/api/v1/ai/meeting/call?mode=${encodeURIComponent(
        state.mode,
      )}${tidPart}`;
      ws = new WebSocket(url);
      ws.binaryType = "arraybuffer";

      await new Promise((resolve, reject) => {
        let settled = false;
        ws.onopen = () => {
          settled = true;
          resolve();
        };
        ws.onerror = () => {
          if (!settled) {
            settled = true;
            reject(new Error("Could not open realtime voice WebSocket."));
          }
        };
        ws.onclose = (ev) => {
          const reason = ev.reason || (ev.code === 4503 ? "AI mode is OFF." : "Call closed.");
          if (!settled) {
            settled = true;
            reject(new Error(reason));
          } else if (state.active) {
            disconnect({ keepSession: false });
          }
        };
      });

      ws.onmessage = (ev) => {
        if (typeof ev.data !== "string") return;
        try {
          handleServerEvent(JSON.parse(ev.data));
        } catch (_) {}
      };
      ws.onclose = () => {
        if (state.active) disconnect({ keepSession: false });
      };

      pingTimer = setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ type: "ping" }));
          } catch (_) {}
        }
      }, PING_INTERVAL_MS);

      state.active = true;
      state.connecting = false;
      state.micEnabled = true;
      state.callPhase = "listening";
      state.startedAt = state.startedAt || Date.now();
      state.routeText = "Live call connected. Speak naturally anytime.";
      playCallTone("connect");
      emit();
    } catch (err) {
      clearSession();
      await disconnect({ keepSession: false });
      throw err;
    }
  }

  function toggleMic() {
    if (!state.active) return;
    const next = !state.micEnabled;
    state.micEnabled = next;
    if (mediaStream) {
      mediaStream.getAudioTracks().forEach((t) => {
        t.enabled = next;
      });
    }
    if (!next) {
      resetVadCapture();
      state.micLevel = 0;
      state.callPhase = isPlayingAudio ? "speaking" : "muted";
      state.routeText = "Live · Microphone muted";
    } else {
      state.callPhase = isPlayingAudio ? "speaking" : "listening";
      state.routeText = "Live · Microphone active";
    }
    emit();
  }

  function setMode(mode) {
    state.mode = mode || "auto";
    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(JSON.stringify({ type: "set_mode", mode: state.mode }));
      } catch (_) {}
    }
    emit();
  }

  function sendText(message, modeOverride = "") {
    if (!ws || ws.readyState !== WebSocket.OPEN || !message) return false;
    stopAudioPlayback();
    try {
      ws.send(
        JSON.stringify({
          type: "text",
          message: String(message),
          mode: modeOverride || state.mode,
        }),
      );
      return true;
    } catch (_) {
      return false;
    }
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
          const msg = err?.message || "Could not start voice call.";
          if (window.showToast) window.showToast("Voice Call Unavailable", msg, "bad");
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
    clearSession();
  });

  window.addEventListener("beforeunload", () => {
    if (state.active || state.connecting) {
      disconnect({ keepSession: false });
    }
  });

  window.HGLiveMeeting = {
    connect,
    disconnect,
    interrupt,
    toggleMic,
    setMode,
    sendText,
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
