"""
Link video player (runs only on your own computer)

Setup:  pip install -U flask requests "yt-dlp[default,deno]"
Run:    python app.py     ->  http://127.0.0.1:5001
"""
import re, uuid
from urllib.parse import urljoin, urlparse

import requests
import yt_dlp
from flask import Flask, Response, abort, jsonify, request, stream_with_context

app = Flask(__name__)
app.config["TRUSTED_HOSTS"] = ["127.0.0.1", "localhost"]
SESSIONS = {}  # one entry per loaded video


def register(sid, url, headers):
    """Only URLs registered here can be fetched through /stream."""
    s = SESSIONS[sid]
    if url not in s["ids"]:
        s["ids"][url] = str(len(s["urls"]))
        s["urls"].append((url, headers))
    return f"/stream/{sid}/{s['ids'][url]}"


@app.post("/api/load")
def load():
    url = (request.get_json(silent=True) or {}).get("url", "").strip()
    if urlparse(url).scheme not in ("http", "https"):
        return jsonify(error="Enter a valid video link."), 400
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "socket_timeout": 30, "retries": 5, "extractor_retries": 3}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            jar = ydl.cookiejar
    except Exception as e:
        return jsonify(error=re.sub(r"\x1b\[[0-9;]*m", "", str(e))[:300]), 400

    best = {}  # height -> (score, format)
    for f in info.get("formats") or [info]:
        proto = f.get("protocol") or ""
        hls = proto.startswith("m3u8")
        if not f.get("url") or not (hls or proto in ("http", "https")):
            continue
        if f.get("vcodec") == "none" or f.get("acodec") == "none":
            continue  # browser needs video and audio together
        if not hls and f.get("ext") not in ("mp4", "webm"):
            continue
        h = f.get("height") or 0
        score = (not hls, f.get("tbr") or 0)
        if h not in best or score > best[h][0]:
            best[h] = (score, f)
    if not best:
        return jsonify(error="No browser-playable format found for this link."), 400

    if len(SESSIONS) >= 10:
        SESSIONS.pop(next(iter(SESSIONS)))
    sid = uuid.uuid4().hex
    http = requests.Session()
    http.cookies = jar
    SESSIONS[sid] = {"http": http, "urls": [], "ids": {}}

    qualities = []
    for h, (_, f) in sorted(best.items(), reverse=True):
        headers = dict(f.get("http_headers") or {})
        headers.setdefault("Referer", url)
        qualities.append({
            "label": f"{h}p" if h else "Auto",
            "src": register(sid, f["url"], headers),
            "hls": (f.get("protocol") or "").startswith("m3u8"),
        })
    return jsonify(title=info.get("title") or "Video", qualities=qualities)


@app.get("/stream/<sid>/<int:n>")
def stream(sid, n):
    s = SESSIONS.get(sid)
    if not s or n >= len(s["urls"]):
        abort(404)
    url, headers = s["urls"][n]
    send = dict(headers)
    send["Accept-Encoding"] = "identity"
    if "Range" in request.headers:
        send["Range"] = request.headers["Range"]
    try:
        r = s["http"].get(url, headers=send, stream=True, timeout=30)
    except requests.RequestException:
        abort(502)

    kind = r.headers.get("Content-Type", "")
    if r.ok and ("mpegurl" in kind.lower() or urlparse(r.url).path.endswith(".m3u8")):
        local = lambda u: register(sid, urljoin(r.url, u), headers)
        out = []
        for line in r.text.splitlines():
            if line.startswith("#"):
                line = re.sub(r'URI="([^"]+)"', lambda m: f'URI="{local(m[1])}"', line)
            elif line.strip():
                line = local(line.strip())
            out.append(line)
        return Response("\n".join(out), mimetype="application/vnd.apple.mpegurl")

    keep = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges")
    return Response(stream_with_context(r.iter_content(64 * 1024)), r.status_code,
                    {k: r.headers[k] for k in keep if k in r.headers})


@app.get("/")
def home():
    return PAGE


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
h2{font-size:1.1rem;overflow-wrap:anywhere}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
input{flex:1 1 220px;min-width:0}
input,button,select{font:inherit;padding:10px 14px;border-radius:8px;border:1px solid #343a4d;background:#1a1e2a;color:inherit}
button{cursor:pointer}
button.main{background:#4657e8;border-color:#4657e8;font-weight:600}
button:disabled{opacity:.5}
video{display:block;width:100%;aspect-ratio:16/9;max-height:75vh;background:#000;border-radius:10px;margin:16px 0 10px}
#msg{color:#ffb4b4;overflow-wrap:anywhere}
[hidden]{display:none!important}
</style></head><body><main>
<h1>Video player</h1>
<form class="row" id="form">
  <input id="url" type="url" placeholder="Paste a video link" aria-label="Video link" required>
  <button class="main" id="play">Play</button>
</form>
<p id="msg" role="status"></p>
<section id="box" hidden>
  <video id="v" controls muted playsinline></video>
  <div class="row">
    <button type="button" id="mute">Unmute</button>
    <button type="button" id="back">-10 s</button>
    <button type="button" id="fwd">+10 s</button>
    <label>Quality <select id="q"></select></label>
    <label>Speed <select id="speed"><option>0.5</option><option selected>1</option><option>1.25</option><option>1.5</option><option>2</option></select></label>
    <button type="button" id="full">Fullscreen</button>
  </div>
  <h2 id="title"></h2>
</section>
</main>
<script>
const $ = id => document.getElementById(id), v = $('v');
let list = [], hls;

function stop() {
  if (hls) { hls.destroy(); hls = null; }
  v.pause(); v.removeAttribute('src'); v.load();
}
function start(i, time = 0) {
  const q = list[i];
  stop();
  $('msg').textContent = '';
  const ready = () => {
    v.currentTime = time;
    v.playbackRate = +$('speed').value;
    v.play().catch(() => {});
  };
  v.addEventListener('loadedmetadata', ready, {once: true});
  if (q.hls && window.Hls && Hls.isSupported()) {
    hls = new Hls();
    hls.on(Hls.Events.ERROR, (_, d) => { if (d.fatal) $('msg').textContent = 'Stream failed. Try another quality or load the link again.'; });
    hls.loadSource(q.src);
    hls.attachMedia(v);
  } else {
    v.src = q.src;
  }
}
v.onerror = () => { if (v.getAttribute('src')) $('msg').textContent = 'This quality could not play. Try another one.'; };
$('form').onsubmit = async e => {
  e.preventDefault();
  stop(); $('box').hidden = true;
  $('play').disabled = true; $('msg').textContent = 'Loading...';
  try {
    const r = await fetch('/api/load', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({url: $('url').value})});
    const d = await r.json();
    if (!r.ok) throw new Error(d.error);
    list = d.qualities;
    $('title').textContent = d.title;
    $('q').replaceChildren(...list.map((q, i) => new Option(q.label, i)));
    v.muted = true;
    $('box').hidden = false;
    $('url').value = '';
    start(0);
  } catch (err) { $('msg').textContent = err.message; }
  $('play').disabled = false;
};
$('q').onchange = () => start(+$('q').value, v.currentTime);
$('speed').onchange = () => v.playbackRate = +$('speed').value;
$('mute').onclick = () => v.muted = !v.muted;
v.onvolumechange = () => $('mute').textContent = v.muted ? 'Unmute' : 'Mute';
$('back').onclick = () => v.currentTime -= 10;
$('fwd').onclick = () => v.currentTime += 10;
$('full').onclick = () => v.requestFullscreen ? v.requestFullscreen() : v.webkitEnterFullscreen();
</script></body></html>"""

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, threaded=True)
