"""
Direct video link player
Setup: pip install flask gunicorn
Local: python app.py
Host:  gunicorn app:app
"""
import os

from flask import Flask

app = Flask(__name__)

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Video Player</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/hls.js/1.5.15/hls.min.js"></script>
<style>
*{box-sizing:border-box}
body{margin:0;background:#0f1117;color:#edeff5;font:16px/1.5 system-ui,sans-serif;padding:20px 12px}
main{max-width:900px;margin:auto}
h1{font-size:1.5rem;margin:0 0 12px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
input{flex:1 1 220px;min-width:0}
input,button,select{font:inherit;padding:10px 14px;border-radius:8px;border:1px solid #343a4d;background:#1a1e2a;color:inherit}
button{cursor:pointer}
button.main{background:#4657e8;border-color:#4657e8;font-weight:600}
video{display:block;width:100%;aspect-ratio:16/9;max-height:75vh;background:#000;border-radius:10px;margin:16px 0 10px}
#msg{color:#ffb4b4}
[hidden]{display:none!important}
</style></head><body><main>
<h1>Video player</h1>
<form class="row" id="form">
  <input id="url" type="url" placeholder="Direct .mp4, .webm or .m3u8 link" aria-label="Video link" required>
  <button class="main">Play</button>
</form>
<p id="msg" role="status"></p>
<section id="box" hidden>
  <video id="v" controls muted playsinline></video>
  <div class="row">
    <button type="button" id="mute">Unmute</button>
    <button type="button" id="back">-10 s</button>
    <button type="button" id="fwd">+10 s</button>
    <label id="qwrap" hidden>Quality <select id="q"></select></label>
    <label>Speed <select id="speed"><option>0.5</option><option selected>1</option><option>1.25</option><option>1.5</option><option>2</option></select></label>
    <button type="button" id="full">Fullscreen</button>
  </div>
</section>
</main>
<script>
const $ = id => document.getElementById(id), v = $('v');
let hls;
const fail = () => $('msg').textContent = 'Could not play this link. Use a direct video link from a site that allows playback.';

$('form').onsubmit = e => {
  e.preventDefault();
  const url = $('url').value.trim();
  if (!/^https?:\/\//i.test(url)) return fail();
  if (hls) { hls.destroy(); hls = null; }
  $('msg').textContent = '';
  $('qwrap').hidden = true;
  $('box').hidden = false;
  v.muted = true;
  if (new URL(url).pathname.endsWith('.m3u8') && window.Hls && Hls.isSupported()) {
    v.removeAttribute('src');
    hls = new Hls();
    hls.on(Hls.Events.MANIFEST_PARSED, () => {
      $('q').replaceChildren(new Option('Auto', -1), ...hls.levels.map((l, i) => new Option(l.height ? l.height + 'p' : 'Level ' + (i + 1), i)));
      $('qwrap').hidden = hls.levels.length < 2;
      v.play().catch(() => {});
    });
    hls.on(Hls.Events.ERROR, (_, d) => { if (d.fatal) fail(); });
    hls.loadSource(url);
    hls.attachMedia(v);
  } else {
    v.src = url;
    v.play().catch(() => {});
  }
  $('url').value = '';
};
v.onerror = () => { if (v.getAttribute('src')) fail(); };
v.onloadedmetadata = () => v.playbackRate = +$('speed').value;
$('q').onchange = () => hls.currentLevel = +$('q').value;
$('speed').onchange = () => v.playbackRate = +$('speed').value;
$('mute').onclick = () => v.muted = !v.muted;
v.onvolumechange = () => $('mute').textContent = v.muted ? 'Unmute' : 'Mute';
$('back').onclick = () => v.currentTime -= 10;
$('fwd').onclick = () => v.currentTime += 10;
$('full').onclick = () => v.requestFullscreen ? v.requestFullscreen() : v.webkitEnterFullscreen();
</script></body></html>
"""


@app.get("/")
def home():
    return PAGE


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5001)))
