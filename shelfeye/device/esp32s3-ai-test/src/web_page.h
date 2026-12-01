// The live view page served at http://<board>/ (kept in flash).
#pragma once

static const char PAGE_HTML[] = R"HTML(<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ShelfEye AI test</title>
<style>
  :root {
    --bg: #f6f6f4; --panel: #ffffff; --text: #1d1d1b; --muted: #6b6b66; --line: #e2e2dc;
    --accent: #1f6feb; --accent-text: #ffffff;
  }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #151514; --panel: #1f1f1d; --text: #ececea; --muted: #9a9a94; --line: #33332f;
            --accent: #4c8dff; --accent-text: #0b0b0a; }
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--text);
         font: 15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  main { max-width: 720px; margin: 0 auto; padding: 16px; display: grid; gap: 14px; }
  header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
  h1 { font-size: 18px; margin: 0; }
  .muted { color: var(--muted); font-size: 13px; }
  .panel { background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 14px; }
  .view { position: relative; border-radius: 10px; overflow: hidden; background: #000; aspect-ratio: 4 / 3; }
  .view img, .view canvas { position: absolute; inset: 0; width: 100%; height: 100%; display: block; }
  .view img { object-fit: contain; }
  .view .note { position: absolute; inset: 0; display: grid; place-items: center; color: #aaa; font-size: 14px; }
  .result { display: flex; align-items: center; gap: 16px; }
  .count { font-size: 56px; font-weight: 700; line-height: 1; min-width: 1.2ch; font-variant-numeric: tabular-nums; }
  .sentence { font-size: 16px; }
  .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  button { font: inherit; padding: 9px 14px; border-radius: 9px; border: 1px solid var(--line);
           background: var(--panel); color: var(--text); cursor: pointer; }
  button:hover { border-color: var(--muted); }
  button.primary { background: var(--accent); border-color: var(--accent); color: var(--accent-text); font-weight: 600; }
  button:disabled { opacity: .5; cursor: default; }
  .seg { display: inline-flex; border: 1px solid var(--line); border-radius: 9px; overflow: hidden; }
  .seg button { border: 0; border-radius: 0; }
  .seg button.on { background: var(--accent); color: var(--accent-text); }
  label { display: flex; align-items: center; gap: 8px; }
  .settings { display: grid; grid-template-columns: auto 1fr 3.5ch; gap: 8px 12px; align-items: center; }
  .settings output { text-align: right; font-variant-numeric: tabular-nums; }
  input[type=range] { width: 100%; }
  .hint { font-size: 13px; color: var(--muted); margin: 6px 0 0; }
</style>
</head>
<body>
<main>
  <header>
    <h1>ShelfEye AI test</h1>
    <span class="muted" id="info">connecting…</span>
  </header>

  <div class="view">
    <div class="note" id="note">Starting live view…</div>
    <img id="live" alt="Live camera view">
    <canvas id="overlay" width="320" height="240"></canvas>
  </div>

  <section class="panel result">
    <div class="count" id="count">–</div>
    <div>
      <div class="sentence" id="sentence">Press Count to start.</div>
      <div class="muted" id="detail"></div>
    </div>
  </section>

  <section class="panel">
    <div class="row">
      <div class="seg" id="modes">
        <button data-mode="objects">Objects</button>
        <button data-mode="faces">Faces</button>
        <button data-mode="colour">Colour</button>
      </div>
      <button class="primary" id="countBtn" onclick="send('c')">Count</button>
      <button data-for="objects" onclick="send('b')">Take background</button>
      <button data-for="objects" onclick="send('u')">Learn one object's size</button>
      <button data-for="colour" onclick="send('r')">Learn colour</button>
    </div>
    <p class="hint" id="hint"></p>
    <div class="row" style="margin-top:10px">
      <label><input type="checkbox" id="showBoxes" checked> Boxes</label>
      <label data-for="objects"><input type="checkbox" id="showMask"> What it saw</label>
    </div>
  </section>

  <section class="panel settings">
    <span data-for="objects">Difference needed</span>
    <input data-for="objects" type="range" id="threshold" min="5" max="120" step="1">
    <output data-for="objects" id="thresholdOut"></output>

    <span data-for="objects">Smallest object (px)</span>
    <input data-for="objects" type="range" id="minArea" min="5" max="400" step="5">
    <output data-for="objects" id="minAreaOut"></output>

    <span>Volume</span>
    <input type="range" id="volume" min="0" max="100" step="5">
    <output id="volumeOut"></output>

    <span data-for="objects">Split touching objects</span>
    <label data-for="objects"><input type="checkbox" id="split"></label><span data-for="objects"></span>

    <span id="irLabel">Infrared lights</span>
    <label id="irBox"><input type="checkbox" id="ir"></label><span></span>
  </section>
</main>

<script>
const $ = id => document.getElementById(id);
const canvas = $('overlay'), ctx = canvas.getContext('2d');
let status = null, lastId = -1, mask = null, editing = null, lastUptime = null, uptimeSeenAt = Date.now();

async function send(line) {
  try {
    const r = await (await fetch('/cmd?line=' + encodeURIComponent(line))).json();
    if (!r.queued) $('info').textContent = '⚠ the board is busy and skipped that button, try again';
  } catch (e) {
    $('info').textContent = '⚠ couldn\'t reach the board';
  }
  setTimeout(poll, 300);
}

// Live picture from port 81; retry if it drops.
function startStream() {
  const img = $('live');
  img.onload = () => { $('note').style.display = 'none'; };
  img.onerror = () => { $('note').style.display = ''; $('note').textContent = 'Live view lost, retrying…';
                        setTimeout(startStream, 2000); };
  img.src = 'http://' + location.hostname + ':81/stream?t=' + Date.now();
}

const HINTS = {
  objects: 'Point the camera at the empty shelf and press Take background. Then add products and press Count.',
  faces: 'Counts faces looking at the camera, using Espressif\'s face-detection model.',
  colour: 'Hold one product inside the dashed square and press Learn colour. Then press Count.',
};

function render() {
  const s = status;
  if (!s) return;
  // The board refreshes `uptime` every 2 s; if it stops changing, the board isn't taking commands.
  if (s.uptime !== lastUptime) { lastUptime = s.uptime; uptimeSeenAt = Date.now(); }
  const stuck = Date.now() - uptimeSeenAt > 8000;
  $('info').textContent = stuck ? '⚠ board not responding to buttons (live view still works)'
    : s.sensor + (s.speaker ? ' · speaker on' : ' · no speaker') + (s.busy ? ' · counting…' : '');
  document.querySelectorAll('#modes button').forEach(b => b.classList.toggle('on', b.dataset.mode === s.mode));
  document.querySelectorAll('[data-for]').forEach(el => el.style.display = el.dataset.for === s.mode ? '' : 'none');
  $('hint').textContent = HINTS[s.mode] || '';
  $('countBtn').disabled = s.busy;
  for (const k of ['threshold', 'minArea', 'volume']) {
    if (editing !== k) $(k).value = s[k];
    $(k + 'Out').textContent = $(k).value;
  }
  $('split').checked = s.split;
  $('ir').checked = s.ir;
  $('irLabel').style.display = $('irBox').style.display = s.hasIr ? '' : 'none';

  const l = s.last;
  if (l && l.id > 0) {
    $('count').textContent = l.problem ? '!' : l.count;
    $('sentence').textContent = l.problem || l.sentence;
    $('detail').textContent = l.problem ? '' : l.mode + ' mode · ' + l.ms + ' ms on the ESP32';
  }
  draw();
}

function draw() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const s = status;
  if (!s) return;
  const l = s.last;
  if ($('showMask').checked && s.mode === 'objects' && mask) {
    const img = ctx.createImageData(160, 120);
    for (let i = 0; i < mask.length; i++) {
      if (mask[i]) img.data.set([239, 68, 68, 120], i * 4);  // translucent red
    }
    const tmp = document.createElement('canvas');
    tmp.width = 160; tmp.height = 120;
    tmp.getContext('2d').putImageData(img, 0, 0);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(tmp, 0, 0, 320, 240);
  }
  if ($('showBoxes').checked && l && l.boxes && l.mode === s.mode) {
    ctx.lineWidth = 2;
    ctx.font = 'bold 13px system-ui, sans-serif';
    l.boxes.forEach(([x0, y0, x1, y1, units], i) => {
      ctx.strokeStyle = '#22c55e';
      ctx.strokeRect(x0 + .5, y0 + .5, x1 - x0, y1 - y0);
      const label = units > 1 ? '×' + units : String(i + 1);
      const w = ctx.measureText(label).width + 8;
      ctx.fillStyle = '#22c55e';
      ctx.fillRect(x0, Math.max(0, y0 - 17), w, 17);
      ctx.fillStyle = '#04210f';
      ctx.fillText(label, x0 + 4, Math.max(13, y0 - 4));
    });
  }
  if (s.mode === 'colour') {  // where to hold the product when learning a colour
    ctx.setLineDash([5, 4]);
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 1.5;
    ctx.strokeRect(140, 100, 40, 40);
    ctx.setLineDash([]);
  }
}

async function poll() {
  try {
    status = await (await fetch('/status')).json();
    if (status.last && status.last.id !== lastId) {
      lastId = status.last.id;
      mask = status.last.mask ? new Uint8Array(await (await fetch('/mask')).arrayBuffer()) : null;
    }
    render();
  } catch (e) {
    $('info').textContent = 'board not answering…';
  }
}

document.querySelectorAll('#modes button').forEach(b => b.onclick = () => send('mode ' + b.dataset.mode));
const CMD = { threshold: 't', minArea: 'a', volume: 'v' };
for (const k of Object.keys(CMD)) {
  $(k).oninput = () => { editing = k; $(k + 'Out').textContent = $(k).value; };
  $(k).onchange = () => { editing = null; send(CMD[k] + ' ' + $(k).value); };
}
$('split').onchange = e => send('split ' + (e.target.checked ? 'on' : 'off'));
$('ir').onchange = e => send('ir ' + (e.target.checked ? 'on' : 'off'));
$('showBoxes').onchange = draw;
$('showMask').onchange = draw;

startStream();
poll();
setInterval(poll, 700);
</script>
</body>
</html>
)HTML";
