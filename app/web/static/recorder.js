/* Records a meeting in the browser and uploads it to that meeting.
   The recorder lives outside #page-root, so it keeps running while you move around the app. */
(function () {
  "use strict";
  const MAX_BYTES = 24 * 1024 * 1024; // server limit is 25 MB
  let active = null;

  const toast = (title, detail, tone) => window.showToast?.(title, detail, tone);
  const clock = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

  function pill() {
    const el = document.createElement("div");
    el.className = "fixed left-1/2 bottom-5 z-[90] card px-4 py-3 flex items-center gap-3 text-[13px]";
    el.style.transform = "translateX(-50%)";
    el.setAttribute("role", "status");
    el.innerHTML =
      '<span class="cred-chip cred-chip--danger">Recording</span>' +
      '<span class="tabular-nums text-ink" aria-hidden="true">0:00</span>' +
      '<button type="button" class="btn btn-primary btn-sm">Stop &amp; save</button>';
    el.querySelector("button").onclick = stop;
    document.body.appendChild(el);
    return el;
  }

  async function start(meetingId, withTab) {
    if (active) return toast("Already recording", "Stop the current recording first.", "bad");
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      return toast("Cannot record here", "Recording needs HTTPS (or localhost) and a current browser.", "bad");
    }
    active = { starting: true };
    const streams = [];
    const release = () => streams.forEach((s) => s.getTracks().forEach((t) => t.stop()));
    let audio;
    try {
      if (withTab) {
        // Asked first: browsers only allow the tab picker right after a click.
        const tab = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
        streams.push(tab);
        if (!tab.getAudioTracks().length) throw new Error("no-tab-audio");
      }
      streams.push(await navigator.mediaDevices.getUserMedia({ audio: true }));
      audio = new AudioContext();
      await audio.resume();
    } catch (err) {
      release();
      active = null;
      return err.message === "no-tab-audio"
        ? toast("The other side cannot be heard", 'Choose the Meet tab and turn on "share tab audio".', "bad")
        : toast("Recording did not start", "Allow the microphone and try again.", "bad");
    }
    const mix = audio.createMediaStreamDestination();
    streams.forEach((s) => audio.createMediaStreamSource(new MediaStream(s.getAudioTracks())).connect(mix));

    const type = ["audio/webm;codecs=opus", "audio/mp4"].find((t) => MediaRecorder.isTypeSupported(t)) || "";
    const recorder = new MediaRecorder(mix.stream, { mimeType: type, audioBitsPerSecond: 24000 });
    const chunks = [];
    let size = 0;
    const el = pill();
    const began = Date.now();
    const timer = setInterval(() => {
      el.children[1].textContent = clock(Math.floor((Date.now() - began) / 1000));
    }, 1000);
    recorder.ondataavailable = (e) => {
      if (!e.data.size) return;
      chunks.push(e.data);
      size += e.data.size;
      if (size > MAX_BYTES && recorder.state === "recording") {
        toast("Recording is full", "It was stopped and is being saved.", "ok");
        recorder.stop();
      }
    };
    recorder.onstop = () => {
      clearInterval(timer);
      release();
      audio.close();
      const mp4 = recorder.mimeType.includes("mp4");
      save(meetingId, new Blob(chunks, { type: recorder.mimeType }), mp4 ? "recording.m4a" : "recording.webm", el);
    };
    // "Stop sharing" in the browser's own bar ends the recording too.
    streams[0].getTracks().forEach((t) => (t.onended = () => recorder.state === "recording" && recorder.stop()));
    recorder.start(5000);
    active = { recorder };
  }

  function stop() {
    if (active?.recorder?.state === "recording") active.recorder.stop();
  }

  async function save(meetingId, blob, name, el) {
    const button = el.querySelector("button");
    el.children[0].textContent = "Saving";
    button.disabled = true;
    try {
      const body = new FormData();
      body.append("file", blob, name);
      const resp = await fetch(`/web/crm/meetings/${meetingId}/recordings`, {
        method: "POST", body, headers: { "HX-Request": "true" }, credentials: "same-origin",
      });
      const next = resp.headers.get("hx-redirect") || "";
      if (!resp.ok || !next.startsWith("/google/meetings/")) throw new Error(`HTTP ${resp.status}`);
      el.remove();
      active = null;
      toast("Recording saved", "", "ok");
      if (window.location.pathname === next) window.location.reload();
    } catch (_err) {
      // Keep the audio: the person can try again or download it.
      el.children[0].textContent = "Not saved";
      button.disabled = false;
      button.textContent = "Try again";
      button.onclick = () => save(meetingId, blob, name, el);
      if (!el.querySelector("a")) {
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = name;
        link.className = "btn btn-ghost btn-sm";
        link.textContent = "Download";
        el.appendChild(link);
      }
      toast("Recording was not saved", "Check your connection and try again.", "bad");
    }
  }

  window.addEventListener("beforeunload", (e) => {
    if (active) e.preventDefault();
  });
  window.HGRecorder = { start, stop };
})();
