"""
YouTube to MP3 / Video downloader

Setup (once):
    pip install -U flask "yt-dlp[default,deno]" imageio-ffmpeg
Run:
    python app.py      ->  http://127.0.0.1:5000

Only download your own content or content you have permission to use.
"""
import os, re, shutil, tempfile, threading, time, uuid
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from flask import Flask, jsonify, request, send_file
import yt_dlp

app = Flask(__name__)
ROOT = Path(tempfile.gettempdir()) / "ytdl_app"
ROOT.mkdir(exist_ok=True)
JOBS = {}
SITES = ("youtube.com", "youtu.be", "pinterest.com", "instagram.com",
         "facebook.com", "fb.watch", "x.com", "twitter.com", "reddit.com", "vimeo.com")
MP3_QUALITIES = [320, 256, 192, 128]
MAX_MINUTES = int(os.environ.get("MAX_MINUTES", "60"))
MAX_JOBS = int(os.environ.get("MAX_JOBS", "2"))


def ffmpeg_path():
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def expand_pin(url):
    """Turn a pin.it short link into the full Pinterest pin link."""
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=15) as r:
        found = re.search(r"pinterest\.[a-z.]+/pin/(?:[^/?]*--)?(\d+)", r.geturl())
    if not found:
        raise ValueError("Could not open this pin.it link.")
    return f"https://www.pinterest.com/pin/{found.group(1)}/"


def check_url(url):
    p = urlparse(url)
    if p.scheme in ("http", "https") and p.hostname == "pin.it":
        return expand_pin(url)
    if p.scheme not in ("http", "https") or not any((p.hostname or "") == d or (p.hostname or "").endswith("." + d) for d in SITES):
        raise ValueError("Unsupported link. Use a full link from: " + ", ".join(SITES))
    return url


def clean_error(e):
    return str(e).replace("\x1b[0;31mERROR:\x1b[0m", "").replace("ERROR:", "").strip()[:250]


def cleanup():
    """Delete files older than 1 hour."""
    for d in ROOT.iterdir():
        if time.time() - d.stat().st_mtime > 3600:
            shutil.rmtree(d, ignore_errors=True)
            JOBS.pop(d.name, None)


@app.post("/api/info")
def info():
    try:
        url = check_url(request.json.get("url", "").strip())
        with yt_dlp.YoutubeDL({"quiet": True, "noplaylist": True, "playlist_items": "1"}) as y:
            v = y.extract_info(url, download=False)
        if v.get("entries") is not None:
            v = next((e for e in v["entries"] if e), None)
            if not v:
                raise ValueError("No video found at this link.")
    except Exception as e:
        return jsonify(error=clean_error(e)), 400

    dur = v.get("duration") or 0
    size = lambda f: f.get("filesize") or f.get("filesize_approx") or 0
    formats = v.get("formats", [])
    audio = max((size(f) for f in formats
                 if f.get("vcodec") == "none" and f.get("acodec") != "none"), default=0)
    heights = {}
    for f in formats:
        h = f.get("height")
        if h and h >= 144 and f.get("vcodec") != "none":
            heights[h] = max(heights.get(h, 0), size(f))
    if not heights:
        heights[4320] = 0  # site gives no resolution: offer best available
    return jsonify(
        title=v.get("title"), channel=v.get("uploader"), thumb=v.get("thumbnail"),
        duration=dur,
        video=[{"q": h, "size": s + audio if s else 0}
               for h, s in sorted(heights.items(), reverse=True)],
        audio=[{"q": k, "size": k * 125 * dur} for k in MP3_QUALITIES],
    )


def run_job(jid, url, kind, quality):
    job, folder = JOBS[jid], ROOT / jid

    def progress(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                job["percent"] = min(100, d["downloaded_bytes"] * 100 / total)
            part = "Audio" if d["info_dict"].get("vcodec") == "none" else "Video"
            job["text"] = f"Downloading {part.lower()}"
        elif d["status"] == "finished":
            job["text"] = "Preparing your file, please wait"

    opts = {
        "quiet": True, "noprogress": True, "noplaylist": True, "playlist_items": "1",
        "outtmpl": str(folder / "%(title).80B.%(ext)s"),
        "progress_hooks": [progress], "ffmpeg_location": ffmpeg_path(),
        "match_filter": yt_dlp.utils.match_filter_func(
            f"!is_live & duration <=? {MAX_MINUTES * 60}"),
    }
    if kind == "mp3":
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [{"key": "FFmpegExtractAudio",
                                   "preferredcodec": "mp3",
                                   "preferredquality": str(quality)}]
    else:
        opts["format"] = f"bv*[height<={quality}]+ba/b[height<={quality}]/b"
        opts["format_sort"] = ["res", "vcodec:h264", "acodec:aac"]
        opts["merge_output_format"] = "mp4"
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            y.download([url])
        files = [f for f in folder.glob("*") if f.suffix not in (".part", ".ytdl")]
        if not files:
            raise ValueError(f"Live videos and videos over {MAX_MINUTES} minutes are not allowed.")
        job["file"] = str(max(files, key=lambda f: f.stat().st_size))
        job.update(state="done", percent=100, text="Done")
    except Exception as e:
        job.update(state="error", text=clean_error(e))


@app.post("/api/download")
def download():
    try:
        data = request.json
        url = check_url(data.get("url", "").strip())
        kind, quality = data.get("kind"), int(data.get("quality"))
        if kind not in ("mp3", "video"):
            raise ValueError("Invalid format.")
    except Exception as e:
        return jsonify(error=str(e)), 400
    cleanup()
    if sum(j["state"] == "running" for j in JOBS.values()) >= MAX_JOBS:
        return jsonify(error="Server is busy. Try again in a few minutes."), 429
    jid = uuid.uuid4().hex
    (ROOT / jid).mkdir()
    JOBS[jid] = {"state": "running", "percent": 0, "text": "Starting"}
    threading.Thread(target=run_job, args=(jid, url, kind, quality), daemon=True).start()
    return jsonify(id=jid)


@app.get("/api/status/<jid>")
def status(jid):
    job = JOBS.get(jid)
    if not job:
        return jsonify(state="error", text="Job not found. Please try again."), 404
    return jsonify({k: job[k] for k in ("state", "percent", "text")})


@app.get("/api/file/<jid>")
def get_file(jid):
    job = JOBS.get(jid)
    if not job or "file" not in job:
        return "File not found", 404
    return send_file(job["file"], as_attachment=True)


@app.get("/")
def home():
    return PAGE


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Video Downloader</title>
<style>
:root{--bg:#eef1f6;--card:#fff;--ink:#172033;--mute:#5d677b;--line:#d5dbe6;--accent:#3443d6;color-scheme:light dark}
@media(prefers-color-scheme:dark){:root{--bg:#10162a;--card:#19213a;--ink:#edf0fa;--mute:#a5aec6;--line:#313b5c;--accent:#7c89ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif;padding:32px 16px}
main{max-width:620px;margin:auto}
h1{font-size:2rem;line-height:1.2;margin:0 0 4px}
p{margin:0;color:var(--mute)}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px;margin-top:20px}
.row{display:flex;gap:8px;flex-wrap:wrap}
input{flex:1 1 240px;min-width:0;padding:12px;border:1px solid var(--line);border-radius:8px;background:transparent;color:inherit;font:inherit}
button,.save{padding:12px 18px;border:1px solid var(--accent);border-radius:8px;background:var(--accent);color:#fff;font:600 1rem system-ui,sans-serif;cursor:pointer;text-decoration:none;text-align:center}
button:disabled{opacity:.55;cursor:wait}
:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
img{width:100%;aspect-ratio:16/9;object-fit:cover;border-radius:8px}
h2{font-size:1.1rem;margin:10px 0 0;overflow-wrap:anywhere}
.tabs{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:16px 0}
.tabs button,.q button{background:transparent;color:var(--ink);border-color:var(--line)}
.tabs button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:#fff}
.q{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:8px;margin-bottom:16px}
.q button small{display:block;font-weight:400;color:var(--mute)}
.q button[aria-pressed=true]{border-color:var(--accent);box-shadow:inset 0 0 0 2px var(--accent)}
.wide{width:100%;display:block}
progress{width:100%;height:12px;accent-color:var(--accent)}
.err{color:#d9364c;margin-top:12px;overflow-wrap:anywhere}
[hidden]{display:none!important}
</style></head><body><main>
<h1>Video downloader</h1>
<p>Paste a link, pick a quality, and download.</p>

<div class="card">
  <form class="row" id="form">
    <input id="url" type="url" placeholder="Paste a video link" aria-label="Video link" required>
    <button id="find">Find video</button>
  </form>
  <div class="err" id="err" role="alert" hidden></div>
</div>

<div class="card" id="result" hidden>
  <img id="thumb" alt="">
  <h2 id="title"></h2><p id="meta"></p>
  <div class="tabs">
    <button type="button" data-kind="video">Video (MP4)</button>
    <button type="button" data-kind="mp3">Audio (MP3)</button>
  </div>
  <div class="q" id="quals"></div>
  <button type="button" class="wide" id="go">Download</button>
  <div id="status" hidden aria-live="polite">
    <progress id="bar" max="100" value="0"></progress>
    <p id="stext"></p>
  </div>
  <a class="save wide" id="save" hidden>Save file</a>
</div>
</main>
<script>
const $ = id => document.getElementById(id);
let data, url, kind = 'video', quality;

async function api(path, body) {
  const r = await fetch(path, body && {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || j.text);
  return j;
}
function fail(m) { $('err').textContent = m; $('err').hidden = !m; }
function mb(n) { return n ? '~' + (n / 1048576).toFixed(1) + ' MB' : 'size unknown'; }
function reset() { $('status').hidden = true; $('save').hidden = true; }
function lock(on) {
  document.querySelectorAll('button').forEach(b => b.disabled = on);
  $('url').disabled = on;
}
function render() {
  document.querySelectorAll('[data-kind]').forEach(b => b.setAttribute('aria-pressed', b.dataset.kind === kind));
  const list = kind === 'video' ? data.video : data.audio;
  if (!list.some(o => o.q === quality)) quality = list[0]?.q;
  $('quals').replaceChildren(...list.map(o => {
    const b = document.createElement('button'), s = document.createElement('small');
    b.type = 'button';
    b.textContent = kind !== 'video' ? o.q + ' kbps' : o.q === 4320 ? 'Best' : o.q + 'p';
    s.textContent = mb(o.size);
    b.append(s);
    b.setAttribute('aria-pressed', o.q === quality);
    b.onclick = () => { quality = o.q; reset(); render(); };
    return b;
  }));
  $('go').disabled = !quality;
}
document.querySelectorAll('[data-kind]').forEach(b => b.onclick = () => {
  kind = b.dataset.kind; quality = undefined; reset(); render();
});
$('form').onsubmit = async e => {
  e.preventDefault();
  url = $('url').value.trim();
  fail(''); reset(); $('result').hidden = true;
  lock(true); $('find').textContent = 'Searching...';
  try {
    data = await api('/api/info', {url});
    $('thumb').src = data.thumb || '';
    $('title').textContent = data.title;
    const d = data.duration;
    $('meta').textContent = (data.channel || '') + ', ' + Math.floor(d / 60) + ':' + String(d % 60 | 0).padStart(2, '0');
    lock(false); quality = undefined; render();
    $('result').hidden = false;
  } catch (e) { lock(false); fail(e.message); }
  $('find').textContent = 'Find video';
};
$('go').onclick = async () => {
  fail(''); reset(); lock(true);
  $('status').hidden = false; $('bar').value = 0; $('stext').textContent = 'Starting';
  try {
    const {id} = await api('/api/download', {url, kind, quality});
    while (true) {
      const s = await api('/api/status/' + id);
      $('bar').value = s.percent;
      $('stext').textContent = s.text + ' (' + Math.round(s.percent) + '%)';
      if (s.state === 'error') throw new Error(s.text);
      if (s.state === 'done') break;
      await new Promise(r => setTimeout(r, 800));
    }
    $('save').href = '/api/file/' + id;
    $('save').hidden = false;
    $('save').click();
  } catch (e) { $('status').hidden = true; fail(e.message); }
  lock(false);
};
</script></body></html>"""

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), threaded=True)
