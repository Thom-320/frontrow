export const ICON_SVG = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#15803d"/><rect x="24" y="12" width="16" height="26" rx="8" fill="#fff"/><path d="M17 31a15 15 0 0 0 30 0" fill="none" stroke="#fff" stroke-width="4" stroke-linecap="round"/><path d="M32 46v7" stroke="#fff" stroke-width="4" stroke-linecap="round"/></svg>`;

export const MANIFEST_JSON = JSON.stringify(
  {
    name: "Frontrow",
    short_name: "Frontrow",
    start_url: "./",
    scope: "./",
    display: "standalone",
    background_color: "#f6f7f5",
    theme_color: "#14532d",
    lang: "en",
    icons: [{ src: "icon.svg", sizes: "any", type: "image/svg+xml" }],
  },
  null,
  2
);

export const INDEX_HTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Frontrow">
<meta name="theme-color" content="#14532d">
<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" href="icon.svg">
<link rel="apple-touch-icon" href="icon.svg">
<title>Frontrow Edge</title>
<style>
:root{--bg:#f6f7f5;--fg:#1b1f1c;--muted:#5b635d;--border:#d6dbd5;--card:#fff;
  --green:#15803d;--red:#b91c1c;--warn:#92400e;--warnbg:#fef3c7}
@media (prefers-color-scheme:dark){:root{--bg:#101411;--fg:#e8ece8;--muted:#9aa39c;
  --border:#2c342e;--card:#181e1a;--green:#22c55e;--red:#f87171;--warn:#fcd34d;--warnbg:#3a2f0b}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.45 -apple-system,system-ui,sans-serif;
  padding:max(16px,env(safe-area-inset-top)) 16px max(16px,env(safe-area-inset-bottom))}
main{max-width:680px;margin:0 auto;display:flex;flex-direction:column;gap:12px}
h1{font-size:22px;margin:4px 0 0}
label{font-size:14px;color:var(--muted);display:block;margin-bottom:4px}
input,textarea{width:100%;font:inherit;padding:11px 12px;border-radius:12px;border:1px solid var(--border);
  background:var(--card);color:var(--fg)}
textarea{min-height:84px;resize:vertical;font-size:15px}
button{font:inherit;font-weight:700;border:0;border-radius:16px;padding:16px;width:100%;cursor:pointer}
#btn-record{background:var(--green);color:#fff;font-size:20px;box-shadow:0 4px 0 rgba(0,0,0,.25)}
#btn-record.recording{background:var(--red)}
#btn-resume{background:var(--card);color:var(--fg);border:1px solid var(--border)}
.actions{display:flex;gap:8px;flex-wrap:wrap}
.actions button{flex:1 1 130px;padding:11px;font-size:15px;background:var(--card);color:var(--fg);border:1px solid var(--border)}
.actions button:disabled{opacity:.45;cursor:default}
.toggle{display:flex;align-items:center;gap:8px;font-size:14px;color:var(--muted)}
.toggle input{width:auto;margin:0}
.status{display:flex;flex-wrap:wrap;gap:8px 14px;font-size:14px;color:var(--muted)}
.status b{color:var(--fg);font-variant-numeric:tabular-nums}
#notice{background:var(--warnbg);color:var(--warn);border-radius:12px;padding:10px 12px;font-size:15px}
#notice:empty{display:none}
#transcript,#summary-box{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:12px;
  min-height:140px;max-height:46vh;overflow-y:auto;font-size:16px}
#transcript p{margin:0 0 8px}#transcript time{color:var(--muted);font-size:13px;margin-right:6px;font-variant-numeric:tabular-nums}
#summary-text{white-space:pre-wrap;font-size:14px;margin:0;font-family:ui-monospace,SFMono-Regular,monospace}
.meter{height:8px;border-radius:4px;background:var(--border);overflow:hidden}
.meter i{display:block;height:100%;width:0;background:var(--green);transition:width .1s}
[hidden]{display:none!important}
</style>
</head>
<body>
<main>
  <h1>Frontrow <small style="font-size:13px;color:var(--muted)">Cloudflare Edge</small></h1>
  <div>
    <label for="title">Session title (blank = date &amp; time)</label>
    <input id="title" list="recent-titles" autocomplete="off" placeholder="Systems architecture lecture">
    <datalist id="recent-titles"></datalist>
  </div>
  <button id="btn-record" type="button">Start recording</button>
  <button id="btn-resume" type="button" hidden></button>
  <div class="actions">
    <button id="btn-photo" type="button" disabled>Snap board</button>
    <button id="btn-copy" type="button">Copy transcript</button>
    <button id="btn-summary" type="button" disabled>Summarize</button>
  </div>
  <label class="toggle"><input id="chk-keepalive" type="checkbox" checked> Keep-alive audio (helps mobile Safari resist pause)</label>
  <input id="camera" type="file" accept="image/*" capture="environment" hidden>
  <div class="meter" aria-hidden="true"><i id="level"></i></div>
  <div class="status">
    <span>Time <b id="elapsed">0:00</b></span>
    <span>Sent <b id="sent">0</b></span>
    <span>Queued <b id="pending">0</b></span>
    <span>Photos <b id="photos">0</b></span>
  </div>
  <div id="notice" role="status"></div>
  <div>
    <label for="notes">Scratchpad bullets (Granola-style anchors — autosaved &amp; used in Summary)</label>
    <textarea id="notes" placeholder="- Key theorem / decision&#10;- Question for later..." disabled></textarea>
  </div>
  <div id="transcript" aria-live="polite"><p style="color:var(--muted)">Live speech and board snapshots appear here.</p></div>
  <div id="summary-box" hidden>
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <strong>Enhanced Notes</strong>
      <button id="btn-copy-summary" type="button" style="width:auto;padding:6px 12px;font-size:13px;border:1px solid var(--border);background:var(--bg);color:var(--fg)">Copy summary</button>
    </div>
    <pre id="summary-text"></pre>
  </div>
</main>
<script>
"use strict";
const $ = (id) => document.getElementById(id);
const RATE = 16000, CHUNK_SAMPLES = 6 * RATE, SILENCE_MS = 3000, PREROLL_MS = 340;
const SILENT_WAV = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";
const S = {session: null, lastId: null, ctx: null, stream: null, node: null, wake: null, startedMs: 0,
  base: 0, samples: 0, acc: [], accN: 0, accT: 0, floor: 0.01, quietMs: 0,
  pend: [], posting: false, sent: 0, photos: 0, clockTimer: null, pollTimer: null,
  rem: new Float32Array(0), preroll: [], notesTimer: null, keepAudio: null};
const saveLS = (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };
const readLS = (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch (e) { return null; } };
const notify = (t) => { $("notice").textContent = t || ""; };

(function ingestUrlToken() {
  const params = new URLSearchParams(location.search);
  const tok = params.get("token");
  if (tok && tok.trim()) {
    saveLS("frontrow_token", tok.trim());
    params.delete("token");
    history.replaceState(null, "", location.pathname + (params.toString() ? "?" + params.toString() : "") + location.hash);
  }
})();

async function api(path, opts = {}) {
  const tok = readLS("frontrow_token");
  const hdrs = {"X-Frontrow": "1", ...(opts.headers || {})};
  if (tok) hdrs["Authorization"] = "Bearer " + tok;
  const r = await fetch(path, {...opts, headers: hdrs});
  if (r.status === 401) {
    const entered = window.prompt("Enter access token (FRONTROW_TOKEN):");
    if (entered && entered.trim()) {
      saveLS("frontrow_token", entered.trim());
      return api(path, opts);
    }
  }
  if (!r.ok) throw new Error(path + " -> " + r.status);
  return r.headers.get("content-type")?.includes("json") ? r.json() : r.text();
}

async function loadStatus() {
  try {
    const st = await api("api/status");
    $("recent-titles").innerHTML = st.recent.map((t) => \`<option value="\${t.replace(/[&<>"]/g, "")}">\`).join("");
  } catch (e) { notify("Cannot reach Edge Worker."); }
  const prev = readLS("frontrow_session");
  if (prev && Date.now() / 1000 - prev.started_at < 3 * 3600) {
    $("btn-resume").hidden = false;
    $("btn-resume").textContent = "Resume «" + prev.title + "»";
  }
}

const WORKLET_SRC = \`class P extends AudioWorkletProcessor{constructor(){super();this.b=new Float32Array(4096);this.n=0}
process(i){const c=i[0]&&i[0][0];if(c){if(this.n+c.length>this.b.length){this.port.postMessage(this.b.slice(0,this.n));this.n=0}
this.b.set(c,this.n);this.n+=c.length}return true}}registerProcessor("p",P)\`;

function downsample(input, rate) {
  const data = new Float32Array(S.rem.length + input.length);
  data.set(S.rem); data.set(input, S.rem.length);
  const step = rate / RATE, n = Math.floor(data.length / step), out = new Int16Array(n);
  for (let i = 0; i < n; i++) {
    const a = Math.floor(i * step), b = Math.floor((i + 1) * step);
    let sum = 0; for (let j = a; j < b; j++) sum += data[j];
    out[i] = Math.max(-32768, Math.min(32767, (sum / Math.max(1, b - a)) * 32767));
  }
  S.rem = data.slice(Math.floor(n * step));
  return out;
}

function rmsEnergy(m) {
  let s = 0; for (let i = 0; i < m.length; i++) { const v = m[i] / 32768; s += v * v; }
  const rms = Math.sqrt(s / Math.max(1, m.length));
  S.floor = rms < S.floor ? rms : S.floor * 0.995 + rms * 0.005;
  $("level").style.width = Math.min(100, rms * 600) + "%";
  return rms;
}

function onBlock(m) {
  if (!S.session) return;
  const now = Date.now(), dur = m.length / 16, e = rmsEnergy(m);
  if (!S.base || now - (S.base + S.samples / 16 + dur) > 1500) { flushAcc(); S.base = now - dur; S.samples = 0; }
  const t = S.base + S.samples / 16; S.samples += m.length;
  S.quietMs = e < Math.max(0.004, S.floor * 2) ? S.quietMs + dur : 0;
  if (S.quietMs > SILENCE_MS) {
    flushAcc(); S.preroll.push({t, m});
    while (S.preroll.length && t - S.preroll[0].t > PREROLL_MS) S.preroll.shift();
    return;
  }
  if (S.preroll.length) { S.accT = S.preroll[0].t; for (const b of S.preroll) { S.acc.push(b.m); S.accN += b.m.length; } S.preroll = []; }
  if (!S.accN) S.accT = t;
  S.acc.push(m); S.accN += m.length;
  if (S.accN >= CHUNK_SAMPLES) flushAcc();
}

function flushAcc() {
  if (!S.accN) return;
  const pcm = new Int16Array(S.accN); let o = 0;
  for (const b of S.acc) { pcm.set(b, o); o += b.length; }
  S.pend.push({start: S.accT, pcm});
  S.acc = []; S.accN = 0;
  sendPost();
}

async function sendPost() {
  if (S.posting) return; S.posting = true;
  while (S.pend.length && S.session) {
    const chunk = S.pend[0];
    try {
      await api(\`api/sessions/\${S.session.id}/audio\`, {
        method: "POST", body: encodeWav(chunk.pcm),
        headers: {"Content-Type": "audio/wav", "X-Start-Ms": String(Math.round(chunk.start))}
      });
      S.pend.shift(); S.sent++; notify(""); renderCounters(); poll();
    } catch (e) { notify("Network error; retrying audio chunk…"); await new Promise((r) => setTimeout(r, 2500)); }
  }
  S.posting = false;
}

function encodeWav(pcm) {
  const b = new ArrayBuffer(44 + pcm.length * 2), v = new DataView(b);
  const w = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  w(0, "RIFF"); v.setUint32(4, 36 + pcm.length * 2, true); w(8, "WAVE"); w(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, RATE, true); v.setUint32(28, RATE * 2, true); v.setUint16(32, 2, true);
  v.setUint16(34, 16, true); w(36, "data"); v.setUint32(40, pcm.length * 2, true);
  new Int16Array(b, 44).set(pcm);
  return new Blob([b], {type: "audio/wav"});
}

async function start(prev) {
  try {
    S.stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: false, noiseSuppression: true, autoGainControl: true, channelCount: 1}});
  } catch (e) { return notify("Microphone permission denied: " + e.message); }
  S.ctx = new (window.AudioContext || window.webkitAudioContext)();
  await S.ctx.resume();
  const src = S.ctx.createMediaStreamSource(S.stream), rate = S.ctx.sampleRate;
  await S.ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET_SRC], {type: "text/javascript"})));
  S.node = new AudioWorkletNode(S.ctx, "p");
  S.node.port.onmessage = (e) => onBlock(downsample(e.data, rate));
  src.connect(S.node); S.node.connect(S.ctx.destination);
  try {
    S.session = prev || await api("api/sessions", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({title: $("title").value.trim()})});
  } catch (e) { return stop(false); }
  saveLS("frontrow_session", S.session); S.lastId = S.session.id; S.photos = 0;
  $("title").value = S.session.title; $("title").disabled = true; $("btn-resume").hidden = true;
  $("btn-record").textContent = "End session"; $("btn-record").classList.add("recording");
  $("btn-photo").disabled = false; $("btn-summary").disabled = false; $("notes").disabled = false;
  try { const n = await api(\`api/sessions/\${S.session.id}/notes\`); $("notes").value = n.notes || ""; } catch (e) {}
  S.startedMs = Date.now();
  S.clockTimer = setInterval(renderCounters, 1000);
  S.pollTimer = setInterval(poll, 3000);
  if ($("chk-keepalive").checked) {
    if (!S.keepAudio) { S.keepAudio = new Audio(SILENT_WAV); S.keepAudio.loop = true; S.keepAudio.volume = 0.01; }
    S.keepAudio.play().catch(() => {});
  }
  try { if ("wakeLock" in navigator) S.wake = await navigator.wakeLock.request("screen"); } catch (e) {}
}

async function stop(endSession) {
  flushAcc();
  try { if (S.keepAudio) S.keepAudio.pause(); } catch (e) {}
  if (S.node) S.node.disconnect();
  if (S.stream) S.stream.getTracks().forEach((t) => t.stop());
  if (S.ctx) S.ctx.close();
  if (S.wake) S.wake.release().catch(() => {});
  clearInterval(S.clockTimer); clearInterval(S.pollTimer);
  while (S.posting) await new Promise((r) => setTimeout(r, 200));
  const sess = S.session;
  if (endSession && sess) {
    await saveNotesNow(sess.id);
    try { await api(\`api/sessions/\${sess.id}/end\`, {method: "POST"}); } catch (e) {}
    saveLS("frontrow_session", null);
  }
  Object.assign(S, {session: null, ctx: null, stream: null, node: null, wake: null, acc: [], accN: 0, pend: []});
  $("btn-record").textContent = "Start recording"; $("btn-record").classList.remove("recording");
  $("btn-photo").disabled = true; $("title").disabled = false; $("title").value = "";
}

async function saveNotesNow(id) {
  if (!id) return;
  try { await api(\`api/sessions/\${id}/notes\`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({notes: $("notes").value})}); } catch (e) {}
}
$("notes").addEventListener("input", () => {
  const id = (S.session && S.session.id) || S.lastId;
  clearTimeout(S.notesTimer); S.notesTimer = setTimeout(() => saveNotesNow(id), 700);
});

function renderCounters() {
  const s = Math.floor((Date.now() - S.startedMs) / 1000);
  if (S.session) $("elapsed").textContent = Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  $("sent").textContent = S.sent; $("pending").textContent = S.pend.length; $("photos").textContent = S.photos;
}

async function poll() {
  if (!S.session) return;
  try {
    const c = await api(\`api/tail?session=\${encodeURIComponent(S.session.id)}&minutes=5\`);
    $("transcript").replaceChildren(...c.phrases.slice(-30).map((f) => {
      const p = document.createElement("p"), t = document.createElement("time");
      t.textContent = new Date(f.t * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
      p.append(t, document.createTextNode((f.h ? \`(\${f.h}) \` : "") + f.x));
      return p;
    }));
    $("transcript").scrollTop = $("transcript").scrollHeight;
  } catch (e) {}
}

$("btn-record").onclick = () => (S.session ? stop(true) : start(null));
$("btn-resume").onclick = () => start(readLS("frontrow_session"));
$("btn-photo").onclick = () => { if (S.session) $("camera").click(); };
$("camera").onchange = async (ev) => {
  const file = ev.target.files && ev.target.files[0]; ev.target.value = "";
  if (!file || !S.session) return;
  try {
    notify("Uploading snapshot…");
    const bmp = await createImageBitmap(file);
    const esc = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
    const cv = document.createElement("canvas");
    cv.width = Math.max(1, Math.round(bmp.width * esc)); cv.height = Math.max(1, Math.round(bmp.height * esc));
    cv.getContext("2d").drawImage(bmp, 0, 0, cv.width, cv.height); if (bmp.close) bmp.close();
    const blob = await new Promise((res) => cv.toBlob(res, "image/jpeg", 0.82));
    await api(\`api/sessions/\${S.session.id}/photo\`, {method: "POST", body: blob, headers: {"Content-Type": "image/jpeg"}});
    S.photos++; renderCounters(); notify(""); poll();
  } catch (e) { notify("Photo failed: " + e.message); }
};
$("btn-copy").onclick = async () => {
  const id = (S.session && S.session.id) || S.lastId;
  try {
    const txt = await api(\`api/tail?\${id ? \`session=\${encodeURIComponent(id)}&\` : ""}minutes=240&format=text\`);
    await navigator.clipboard.writeText(txt); notify("Copied."); setTimeout(() => notify(""), 2000);
  } catch (e) { notify("Copy failed"); }
};
$("btn-summary").onclick = async () => {
  const id = (S.session && S.session.id) || S.lastId; if (!id) return;
  try {
    notify("Generating enhanced notes…"); await saveNotesNow(id);
    const res = await api(\`api/sessions/\${id}/summary\`, {method: "POST"});
    $("summary-box").hidden = false; $("summary-text").textContent = res.summary || ""; notify("");
  } catch (e) { notify("Summary failed: " + e.message); }
};
$("btn-copy-summary").onclick = async () => { try { await navigator.clipboard.writeText($("summary-text").textContent || ""); } catch (e) {} };
loadStatus();
</script>
</body>
</html>`;
