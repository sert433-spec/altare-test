"""Private web video player: link paste karo, quality chuno, browser me dekho."""
import ipaddress
import os
import re
import secrets
import socket
from urllib.parse import urljoin, urlparse

import requests
import yt_dlp
from flask import Flask, Response, jsonify, redirect, render_template_string, request, session
from itsdangerous import BadData, URLSafeTimedSerializer

PASSWORD = os.environ.get("APP_PASSWORD")
PROXY = os.environ.get("YT_PROXY") or None

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
signer = URLSafeTimedSerializer(app.secret_key)


def is_public_url(url):
    """Sirf public http(s) address allow (server ka internal network safe rahe)."""
    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return False
        return all(ipaddress.ip_address(a[4][0]).is_global
                   for a in socket.getaddrinfo(p.hostname, None))
    except (OSError, ValueError):
        return False


def proxied(url, headers):
    keep = {k: v for k, v in headers.items() if k.lower() in ("user-agent", "referer", "cookie")}
    return "/stream?t=" + signer.dumps({"u": url, "h": keep})


def extract(url):
    opts = {
        "noplaylist": True, "quiet": True, "no_warnings": True,
        "socket_timeout": 30, "retries": 5, "extractor_retries": 3,
        "allowed_extractors": ["default", "-generic"],
    }
    if PROXY:
        opts["proxy"] = PROXY
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)


def qualities(info, page_url):
    """Har resolution ka ek playable (video+audio) stream."""
    best = {}
    for f in info.get("formats") or [info]:
        proto = f.get("protocol", "")
        if not f.get("url") or proto not in ("http", "https", "m3u8", "m3u8_native"):
            continue
        if f.get("vcodec") == "none" or f.get("acodec") == "none":
            continue
        if f.get("ext") not in ("mp4", "webm"):
            continue
        height = f.get("height") or 0
        hls = proto.startswith("m3u8")
        # same height par direct MP4 ko HLS se upar rakho
        if height in best and (hls or not best[height]["hls"]):
            continue
        headers = dict(f.get("http_headers") or {})
        headers.setdefault("Referer", page_url)
        best[height] = {"label": f"{height}p" if height else "Default",
                        "hls": hls, "src": proxied(f["url"], headers)}
    return [best[h] for h in sorted(best, reverse=True)]


@app.route("/", methods=["GET", "POST"])
def home():
    error = ""
    if request.method == "POST":
        given = request.form.get("password", "").encode()
        if PASSWORD and secrets.compare_digest(given, PASSWORD.encode()):
            session["ok"] = True
            return redirect("/")
        error = "Galat password." if PASSWORD else "Server par APP_PASSWORD set karo."
    return render_template_string(PAGE, ok=session.get("ok"), error=error)


@app.post("/logout")
def logout():
    session.clear()
    return redirect("/")


@app.post("/api/video")
def video():
    if not session.get("ok"):
        return jsonify(error="Pehle login karo."), 401
    url = str((request.get_json(silent=True) or {}).get("url", "")).strip()
    if not is_public_url(url):
        return jsonify(error="Sahi video link daalo (http/https)."), 400
    try:
        info = extract(url)
        items = qualities(info, url)
    except yt_dlp.utils.DownloadError as e:
        app.logger.warning("yt-dlp: %s", e)
        return jsonify(error="Video fetch nahi hua. Link check karo ya yt-dlp update karo."), 502
    if not items:
        return jsonify(error="Is link me browser par chalne wali quality nahi mili."), 404
    return jsonify(title=info.get("title", "Video"), qualities=items)


def fetch(url, headers):
    """Redirects khud follow karta hai taaki har step check ho."""
    for _ in range(5):
        if not is_public_url(url):
            return None, url
        r = requests.get(url, headers=headers, stream=True, timeout=30, allow_redirects=False,
                         proxies={"http": PROXY, "https": PROXY} if PROXY else None)
        if not r.is_redirect:
            return r, url
        url = urljoin(url, r.headers["Location"])
        r.close()
    return None, url


@app.get("/stream")
def stream():
    if not session.get("ok"):
        return "Login required", 401
    try:
        data = signer.loads(request.args.get("t", ""), max_age=6 * 3600)
    except BadData:
        return "Link expire ho gaya", 403
    headers = dict(data["h"])
    if request.headers.get("Range"):
        headers["Range"] = request.headers["Range"]
    try:
        r, final_url = fetch(data["u"], headers)
    except requests.RequestException:
        return "Source se connection fail", 502
    if r is None:
        return "Blocked address", 403

    ctype = r.headers.get("Content-Type", "application/octet-stream")
    if "mpegurl" in ctype.lower() or urlparse(final_url).path.endswith(".m3u8"):
        # HLS playlist: andar ke saare links bhi is server se guzarne chahiye
        link = lambda u: proxied(urljoin(final_url, u), data["h"])
        lines = []
        for line in r.text.splitlines():
            if line.startswith("#"):
                line = re.sub(r'URI="([^"]+)"', lambda m: f'URI="{link(m[1])}"', line)
            elif line.strip():
                line = link(line.strip())
            lines.append(line)
        return Response("\n".join(lines), r.status_code, mimetype="application/vnd.apple.mpegurl")

    out = {k: r.headers[k] for k in ("Content-Length", "Content-Range", "Accept-Ranges") if k in r.headers}
    resp = Response(r.iter_content(64 * 1024), r.status_code, out, content_type=ctype)
    resp.call_on_close(r.close)
    return resp


PAGE = """<!doctype html>
<html lang="hi-Latn">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Link Player</title>
<style>
:root{--bg:#f3f5f8;--ink:#152033;--box:#fff;--line:#c9d1de;--go:#1f5eff}
@media(prefers-color-scheme:dark){:root{--bg:#10182a;--ink:#e8edf7;--box:#1a2439;--line:#35425e;--go:#6f96ff;color-scheme:dark}}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:860px;margin:auto;padding:24px 16px}
video{width:100%;aspect-ratio:16/9;background:#000;border-radius:6px}
form{display:flex;gap:8px;margin:12px 0}
input,button,select{font:inherit;padding:10px 12px;border:1px solid var(--line);border-radius:6px;background:var(--box);color:var(--ink)}
input{flex:1;min-width:0}
button{cursor:pointer}
.go{background:var(--go);border-color:var(--go);color:#fff}
</style>
</head>
<body><main>
<h1>Link Player</h1>
{% if not ok %}
<form method="post">
  <input type="password" name="password" placeholder="Password" aria-label="Password" required autofocus>
  <button class="go">Login</button>
</form>
<p role="alert">{{ error }}</p>
{% else %}
<video id="v" controls muted playsinline></video>
<form id="f">
  <input id="url" type="url" placeholder="Video link paste karo" aria-label="Video link" required>
  <button class="go" id="play">Play</button>
</form>
<label>Quality <select id="q" disabled></select></label>
<p id="msg" role="status"></p>
<form method="post" action="/logout"><button>Logout</button></form>
<script src="https://cdnjs.cloudflare.com/ajax/libs/hls.js/1.5.13/hls.min.js"></script>
<script>
const $ = id => document.getElementById(id), v = $("v");
let list = [], hls = null;
function load(i, at = 0) {
  const q = list[i];
  if (hls) { hls.destroy(); hls = null; }
  if (q.hls && window.Hls && Hls.isSupported()) {
    hls = new Hls({ startPosition: at || -1 });
    hls.loadSource(q.src); hls.attachMedia(v);
  } else {
    v.src = q.src;
    v.onloadedmetadata = () => { v.currentTime = at; };
  }
  v.play().catch(() => {});
}
$("f").onsubmit = async e => {
  e.preventDefault();
  $("play").disabled = true; $("msg").textContent = "Link fetch ho raha hai...";
  try {
    const r = await fetch("/api/video", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: $("url").value }) });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error);
    list = d.qualities;
    $("q").replaceChildren(...list.map((q, i) => new Option(q.label, i)));
    $("q").disabled = false; $("msg").textContent = d.title;
    load(0);
  } catch (err) { $("msg").textContent = err.message; }
  $("play").disabled = false;
};
$("q").onchange = () => load($("q").value, v.currentTime);
v.onerror = () => { $("msg").textContent = "Video play nahi hua. Doosri quality try karo."; };
</script>
{% endif %}
</main></body></html>"""


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), threaded=True)
