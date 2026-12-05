import io
import json
import mimetypes
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine  # noqa: E402
from flask import Flask, abort, jsonify, request, send_file, send_from_directory  # noqa: E402

PORTS = (80, 8765)
DATA = engine.ROOT / "data"
STATIC = Path(__file__).resolve().parent / "static"
DONE = ("done", "error")
EXPORTS = {
    "txt": (engine.to_txt, ".txt"),
    "horaires": (engine.to_timed, " (horaires).txt"),
    "srt": (engine.to_srt, ".srt"),
}

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

app = Flask(__name__, static_folder=None)
lock = threading.Lock()
jobs = {}
words = {}
todo = queue.Queue()
state = {"ping": time.time(), "busy": False, "port": PORTS[-1]}


def save_meta(m):
    # Écriture atomique : une coupure de courant ne laisse jamais un fichier à moitié écrit
    f = DATA / m["id"] / "meta.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)


def update(jid, save=True, **kw):
    with lock:
        m = jobs.get(jid)
        if m:
            m.update(kw)
            if save:
                save_meta(m)


def get_words(jid):
    with lock:
        if jid not in words:
            f = DATA / jid / "words.jsonl"
            words[jid] = []
            for line in f.read_text(encoding="utf-8").splitlines() if f.exists() else []:
                try:
                    words[jid].extend(json.loads(line))
                except ValueError:
                    pass
        return words[jid]


def export_words(jid):
    f = DATA / jid / "edited.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return get_words(jid)


def remove_dir(jid):
    d = DATA / jid
    (d / "meta.json").unlink(missing_ok=True)
    for _ in range(20):
        shutil.rmtree(d, ignore_errors=True)
        if not d.exists():
            return
        time.sleep(0.5)


def load_all():
    DATA.mkdir(exist_ok=True)
    pending = []
    for d in DATA.iterdir():
        if not d.is_dir():
            continue
        f = d / "meta.json"
        if not f.exists() and (d / "meta.tmp").exists():
            (d / "meta.tmp").replace(f)
        if not f.exists():
            if not any(d.glob("*.json*")) and not (d / "edited.html").exists():
                shutil.rmtree(d, ignore_errors=True)
            continue
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        jobs[m["id"]] = m
        if m["status"] not in DONE:
            (d / "words.jsonl").unlink(missing_ok=True)
            m.update(status="queued", progress=0, paused=False)
            save_meta(m)
            pending.append(m)
    for m in sorted(pending, key=lambda m: m["created"]):
        todo.put(m["id"])


def check_alive(jid):
    if jid not in jobs:
        raise InterruptedError


def run_job(jid, cache):
    d = DATA / jid
    src = next((p for p in d.glob("source.*") if p.suffix not in (".part", ".ytdl", ".tmp")), None)
    if src is None:
        update(jid, status="downloading", progress=0)

        def progress(p):
            check_alive(jid)
            update(jid, save=False, progress=p)

        src, title = engine.download(jobs[jid]["source"], d, progress)
        update(jid, title=title)

    # L'audio du lecteur est préparé en parallèle : la transcription démarre tout de suite
    audio = d / "audio.m4a"
    conv = None
    if audio.exists():
        update(jid, audio=True)
    else:
        def convert():
            try:
                engine.to_m4a(src, audio, lambda p: check_alive(jid))
                update(jid, audio=True, audio_error=None)
            except Exception as e:
                update(jid, audio_error=str(e) or e.__class__.__name__)

        conv = threading.Thread(target=convert, daemon=True)
        conv.start()
    update(jid, status="transcribing", progress=0)

    for force_cpu in (False, True):
        hw = engine.hardware(force_cpu)
        try:
            key = (hw["device"], hw["compute_type"])
            if cache.get("key") != key:
                cache.clear()
                cache.update(key=key, pipe=engine.load_model(hw))
            segments, duration = engine.transcribe(cache["pipe"], src, hw)
            update(jid, duration=duration, device=hw["label"])
            with lock:
                words[jid] = []
            para = engine.Paragraphs()
            with open(d / "words.jsonl", "w", encoding="utf-8") as f:
                for seg in segments:
                    while jobs.get(jid, {}).get("paused"):
                        time.sleep(0.5)
                    check_alive(jid)
                    new = para.words(seg)
                    if new:
                        f.write(json.dumps(new, ensure_ascii=False) + "\n")
                        f.flush()
                        words[jid].extend(new)
                    update(jid, save=False, progress=min(seg.end / (duration or 1), 1))
                os.fsync(f.fileno())
            break
        except InterruptedError:
            raise
        except Exception:
            cache.clear()
            if hw["device"] == "cpu":
                raise

    if conv:
        conv.join()
    src.unlink(missing_ok=True)
    update(jid, status="done", progress=1, paused=False)


def worker():
    cache = {}
    while True:
        try:
            jid = todo.get(timeout=5)
        except queue.Empty:
            cache.clear()
            state["busy"] = False
            continue
        if jid not in jobs:
            remove_dir(jid)
            continue
        state["busy"] = True
        try:
            run_job(jid, cache)
        except Exception as e:
            update(jid, status="error", paused=False, error=str(e) or e.__class__.__name__)
            for p in (DATA / jid).glob("source.*"):
                try:
                    p.unlink()
                except OSError:
                    pass
        if jid not in jobs:
            remove_dir(jid)


def watchdog():
    while True:
        time.sleep(30)
        if not state["busy"] and todo.empty() and time.time() - state["ping"] > 300:
            os._exit(0)


def update_ytdlp():
    stamp = DATA / ".ytdlp-maj"
    if stamp.exists() and time.time() - stamp.stat().st_mtime < 3 * 86400:
        return
    r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "yt-dlp[default]"],
                       capture_output=True, creationflags=engine.NO_WINDOW)
    if r.returncode == 0:
        stamp.touch()


def new_job(title, source):
    jid = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    (DATA / jid).mkdir(parents=True)
    m = {"id": jid, "title": title, "source": source, "created": time.time(), "status": "queued",
         "progress": 0, "duration": None, "audio": False, "device": None, "error": None, "paused": False}
    with lock:
        jobs[jid] = m
        words[jid] = []
        save_meta(m)
    return m


@app.before_request
def local_only():
    if request.host.split(":")[0] not in ("127.0.0.1", "localhost", "transcript.localhost"):
        abort(403)


def public_url(port):
    return "http://transcript.localhost" + ("" if port == 80 else f":{port}") + "/"


@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html", max_age=0)


@app.get("/static/<path:name>")
def static_files(name):
    return send_from_directory(STATIC, name, max_age=0)


@app.get("/api/ping")
def ping():
    state["ping"] = time.time()
    return jsonify(ok=True, app="transcript")


@app.get("/api/list")
def list_jobs():
    with lock:
        items = sorted(jobs.values(), key=lambda m: m["created"], reverse=True)
    return jsonify(items)


@app.post("/api/link")
def add_link():
    url = ((request.get_json(silent=True) or {}).get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return jsonify(error="Ce lien n'est pas valide."), 400
    m = new_job(url, url)
    todo.put(m["id"])
    return jsonify(m)


@app.post("/api/upload")
def upload():
    name = unquote(request.headers.get("X-Filename", "fichier"))
    m = new_job(Path(name).stem, name)
    ext = Path(name).suffix.lower() or ".bin"
    with open(DATA / m["id"] / f"source{ext}", "wb") as f:
        shutil.copyfileobj(request.stream, f, 1 << 20)
    todo.put(m["id"])
    return jsonify(m)


@app.get("/api/t/<jid>")
def detail(jid):
    m = jobs.get(jid) or abort(404)
    audio = DATA / jid / "audio.m4a"
    size = audio.stat().st_size if m["audio"] and audio.exists() else 0
    since = request.args.get("since", 0, type=int)
    edited = (DATA / jid / "edited.html").exists()
    return jsonify(meta={**m, "audio_size": size, "edited": edited}, words=get_words(jid)[since:])


@app.get("/api/t/<jid>/edit")
def get_edit(jid):
    f = DATA / jid / "edited.html"
    if jid not in jobs or not f.exists():
        abort(404)
    return jsonify(html=f.read_text(encoding="utf-8"))


@app.put("/api/t/<jid>/edit")
def save_edit(jid):
    if jid not in jobs:
        abort(404)
    body = request.get_json(silent=True) or {}
    d = DATA / jid
    for name, content in (("edited.html", body.get("html", "")),
                          ("edited.json", json.dumps(body.get("words", []), ensure_ascii=False))):
        (d / f"{name}.tmp").write_text(content, encoding="utf-8")
        (d / f"{name}.tmp").replace(d / name)
    return jsonify(ok=True)


@app.delete("/api/t/<jid>/edit")
def reset_edit(jid):
    if jid not in jobs:
        abort(404)
    for name in ("edited.html", "edited.json"):
        (DATA / jid / name).unlink(missing_ok=True)
    return jsonify(ok=True)


@app.get("/api/t/<jid>/audio")
def audio(jid):
    f = DATA / jid / "audio.m4a"
    if jid not in jobs or not f.exists():
        abort(404)
    return send_file(f, mimetype="audio/mp4", conditional=True)


@app.post("/api/t/<jid>/pause")
def pause(jid):
    if jid not in jobs:
        abort(404)
    update(jid, paused=request.args.get("on", "1") == "1")
    return jsonify(ok=True)


@app.get("/api/t/<jid>/download/pdf")
def download_pdf(jid):
    if jid not in jobs:
        abort(404)
    out = DATA / jid / "export.pdf"
    out.unlink(missing_ok=True)
    if not engine.html_to_pdf(f"http://127.0.0.1:{state['port']}/#t/{jid}", str(out)):
        return jsonify(error="Aucun navigateur compatible pour créer le PDF."), 500
    body = out.read_bytes()
    out.unlink(missing_ok=True)
    name = engine.safe_name(jobs[jid]["title"]) + ".pdf"
    return send_file(io.BytesIO(body), mimetype="application/pdf", as_attachment=True, download_name=name)


@app.get("/api/t/<jid>/download/<fmt>")
def download(jid, fmt):
    if jid not in jobs or fmt not in EXPORTS:
        abort(404)
    build, suffix = EXPORTS[fmt]
    body = build(export_words(jid)).encode("utf-8")
    name = engine.safe_name(jobs[jid]["title"]) + suffix
    return send_file(io.BytesIO(body), mimetype="text/plain; charset=utf-8", as_attachment=True, download_name=name)


@app.delete("/api/t/<jid>/audio")
def delete_audio(jid):
    if jid not in jobs:
        abort(404)
    f = DATA / jid / "audio.m4a"
    for _ in range(20):
        try:
            f.unlink(missing_ok=True)
            break
        except PermissionError:
            time.sleep(0.3)
    update(jid, audio=f.exists())
    return jsonify(ok=not f.exists())


@app.delete("/api/t/<jid>")
def delete_job(jid):
    with lock:
        m = jobs.pop(jid, None)
        words.pop(jid, None)
    if not m:
        abort(404)
    if m["status"] in DONE:
        remove_dir(jid)
    return jsonify(ok=True)


def port_free(port):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def main():
    browser = "--no-browser" not in sys.argv
    for port in PORTS:
        try:
            if json.load(urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1)).get("app") == "transcript":
                if browser:
                    webbrowser.open(public_url(port))
                return
        except (OSError, ValueError):
            pass
    state["port"] = next((p for p in PORTS if port_free(p)), PORTS[-1])
    load_all()
    for target in (worker, watchdog, update_ytdlp):
        threading.Thread(target=target, daemon=True).start()
    if browser:
        threading.Timer(1.0, webbrowser.open, [public_url(state["port"])]).start()
    app.run(host="127.0.0.1", port=state["port"], threaded=True)


if __name__ == "__main__":
    main()
