import io, subprocess, tempfile
from pathlib import Path
from flask import Flask, request, send_file
import imageio_ffmpeg

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB

PAGE = """<!doctype html>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Video to MP3</title>
<style>
  body { font-family: system-ui; background: #0f172a; color: #fff; padding: 16px; }
  form { max-width: 420px; margin: 40px auto; background: #1e293b;
         padding: 24px; border-radius: 16px; }
  input, button { box-sizing: border-box; width: 100%; padding: 12px; margin-top: 12px; }
  button { background: #22c55e; border: 0; border-radius: 8px; font-weight: bold; }
</style>
<form method="post" enctype="multipart/form-data">
  <h2>Video to MP3</h2>
  <input type="file" name="video" accept="video/*" required>
  <button>Convert</button>
  <p>Max 50 MB. Dabane ke baad ruko.</p>
</form>
"""

@app.route("/", methods=["GET", "POST"])
def home():
    if request.method != "POST":
        return PAGE

    file = request.files["video"]
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "input"
        output = Path(folder) / "output.mp3"
        file.save(source)
        result = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-i", str(source),
                                 "-vn", "-b:a", "128k", str(output)])
        if result.returncode != 0:
            return PAGE + "<p>Convert nahi hua. Audio wali video try karo.</p>"
        data = io.BytesIO(output.read_bytes())

    name = Path(file.filename).stem + ".mp3"
    return send_file(data, as_attachment=True, download_name=name)
