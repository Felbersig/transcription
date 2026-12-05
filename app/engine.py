import os
import re
import shutil
import site
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"
MODEL_ID = "bofenghuang/whisper-large-v3-french-distil-dec16"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# pythonw : pas de console, les bibliothèques qui écrivent dans stdout/stderr planteraient
for _name in ("stdout", "stderr"):
    if getattr(sys, _name) is None:
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

if os.name == "nt":
    for _sp in site.getsitepackages():
        for _bin in (Path(_sp) / "nvidia").glob("*/bin"):
            os.add_dll_directory(str(_bin))
            os.environ["PATH"] = f"{_bin}{os.pathsep}{os.environ['PATH']}"


def _vram_gb():
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW,
        ).stdout.split()
        return int(out[0]) / 1024
    except Exception:
        return 4


def hardware(force_cpu=False):
    import ctranslate2

    if not force_cpu and ctranslate2.get_cuda_device_count() > 0:
        vram = _vram_gb()
        supported = ctranslate2.get_supported_compute_types("cuda")
        for ct in (["float16"] if vram >= 6 else []) + ["int8_float16", "int8", "float32"]:
            if ct in supported:
                batch = 16 if vram >= 10 else 8 if vram >= 6 else 4
                return {"device": "cuda", "compute_type": ct, "batch_size": batch,
                        "label": f"carte graphique {vram:.0f} Go"}
    return {"device": "cpu", "compute_type": "int8", "batch_size": 4, "label": "processeur"}


def load_model(hw):
    from faster_whisper import BatchedInferencePipeline, WhisperModel

    local = MODELS_DIR / MODEL_ID.split("/")[1]
    if not (local / "ctranslate2" / "model.bin").exists():
        from huggingface_hub import snapshot_download
        snapshot_download(MODEL_ID, allow_patterns=["ctranslate2/*"], local_dir=local)
    model = WhisperModel(str(local / "ctranslate2"), device=hw["device"], compute_type=hw["compute_type"],
                         cpu_threads=max(1, (os.cpu_count() or 4) // 2))
    return BatchedInferencePipeline(model=model)


def transcribe(pipe, path, hw):
    segments, info = pipe.transcribe(
        str(path), language="fr", batch_size=hw["batch_size"], beam_size=5,
        word_timestamps=True, vad_filter=True,
    )
    return segments, info.duration


def _deno():
    try:
        import deno
        p = deno.find_deno_bin()
        if Path(p).exists():
            return str(p)
    except Exception:
        pass
    for sp in site.getsitepackages():
        for c in (Path(sp) / "bin" / "deno.exe", Path(sp) / "deno" / "bin" / "deno.exe"):
            if c.exists():
                return str(c)
    return shutil.which("deno")


STATS = re.compile(r"^[\d\s.,]+\s*[kKmM]?\s*(vues?|views?|r[ée]actions?|j.aime|likes?|commentaires?|comments?"
                   r"|partages?|shares?|lectures?|plays?)\b", re.I)


def clean_title(info):
    """Retire les statistiques (« 112k vues · 895 réactions | ... ») et le nom de la page."""
    parts = []
    for part in (info.get("title") or "").split("|"):
        bits = [b.strip() for b in part.split("·") if b.strip() and not STATS.match(b.strip())]
        if bits:
            parts.append(" · ".join(bits))
    uploader = (info.get("uploader") or "").strip()
    if len(parts) > 1 and parts[-1] == uploader:
        parts.pop()
    title = " | ".join(parts).strip()
    if not title:
        title = (info.get("description") or "").strip().split("\n")[0][:80]
    return title or "Vidéo"


def download(url, folder, on_progress):
    import yt_dlp

    def hook(d):
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if d["status"] == "downloading" and total:
            on_progress(d["downloaded_bytes"] / total)

    opts = {
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": str(Path(folder) / "source.%(ext)s"),
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "progress_hooks": [hook],
        "concurrent_fragment_downloads": 8,
        "http_chunk_size": 10 * 1024 * 1024,
        "retries": 10, "fragment_retries": 10, "socket_timeout": 20,
    }
    deno = _deno()
    if deno:
        opts["js_runtimes"] = {"deno": {"path": deno}}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        return Path(ydl.prepare_filename(info)), clean_title(info)


def to_m4a(src, dst, on_progress):
    """Audio pour le lecteur : AAC copié tel quel si possible (instantané), sinon réencodé en mono."""
    import av

    tmp = Path(dst).with_suffix(".tmp")
    try:
        with av.open(str(src)) as inp, av.open(str(tmp), "w", format="mp4", options={"movflags": "faststart"}) as out:
            ist = inp.streams.audio[0]
            if ist.codec_context.name != "aac":
                raise ValueError
            ost = out.add_stream_from_template(ist)
            for packet in inp.demux(ist):
                if packet.dts is None:
                    continue
                packet.stream = ost
                out.mux(packet)
        tmp.replace(dst)
        return
    except Exception:
        tmp.unlink(missing_ok=True)

    with av.open(str(src)) as inp, av.open(str(tmp), "w", format="mp4", options={"movflags": "faststart"}) as out:
        ist = inp.streams.audio[0]
        total = (inp.duration or 0) / 1_000_000
        ost = out.add_stream("aac", rate=44100, layout="mono")
        ost.bit_rate = 96000
        for i, packet in enumerate(inp.demux(ist)):
            try:
                frames = packet.decode()
            except av.error.InvalidDataError:
                continue  # morceau abîmé dans le fichier : on le saute
            for frame in frames:
                frame.pts = None
                for p in ost.encode(frame):
                    out.mux(p)
            if i % 500 == 0 and total and packet.pts is not None and packet.time_base:
                on_progress(min(float(packet.pts * packet.time_base) / total, 1))
        for p in ost.encode(None):
            out.mux(p)
    tmp.replace(dst)


def _browser():
    import winreg

    for exe in ("msedge.exe", "chrome.exe", "brave.exe"):
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                    path = winreg.QueryValue(k, None).strip('"')
                    if Path(path).exists():
                        return path
            except OSError:
                pass
    return None


def html_to_pdf(url, out):
    """PDF via le navigateur installé (Edge/Chrome) en mode invisible, sans en-têtes ni pieds de page."""
    exe = _browser()
    if not exe:
        return False
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        subprocess.run(
            [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
             "--no-pdf-header-footer", "--virtual-time-budget=15000", f"--user-data-dir={profile}",
             f"--print-to-pdf={out}", url],
            capture_output=True, timeout=180, creationflags=NO_WINDOW,
        )
    return Path(out).exists() and Path(out).stat().st_size > 0


class Paragraphs:
    """Découpe en paragraphes : pause marquée ou fin de phrase après ~500 caractères."""

    def __init__(self):
        self.prev = None
        self.size = 0

    def words(self, segment):
        out = []
        for i, w in enumerate(segment.words or []):
            text = w.word
            if i == 0 and not text[:1].isspace() and text[:1] not in ",.;:!?)…":
                text = " " + text
            item = [round(w.start, 2), round(w.end, 2), text, 0, round(w.probability, 2)]
            p = self.prev
            if (p is None
                    or (w.start - p[1] >= 1.8 and self.size >= 150)
                    or (self.size >= 500 and p[2].rstrip()[-1:] in ".?!…")):
                item[3] = 1
                self.size = 0
            self.size += len(text)
            self.prev = item
            out.append(item)
        return out


def _ts(t, ms_sep=None):
    h, r = divmod(int(t), 3600)
    m, s = divmod(r, 60)
    base = f"{h:02d}:{m:02d}:{s:02d}"
    return f"{base}{ms_sep}{int(t % 1 * 1000):03d}" if ms_sep else base


def _paragraphs(words):
    paras = []
    for w in words:
        if (len(w) > 3 and w[3]) or not paras:
            paras.append([w[0], ""])
        paras[-1][1] += w[2]
    return [(s, t.strip()) for s, t in paras]


def to_txt(words):
    return "\n\n".join(t for _, t in _paragraphs(words)) + "\n"


def to_timed(words):
    return "\n\n".join(f"[{_ts(s)}] {t}" for s, t in _paragraphs(words)) + "\n"


def to_srt(words):
    cues, cur = [], []
    for w in words:
        text = "".join(x[2] for x in cur) + w[2]
        new_word = w[2][:1].isspace() or (len(w) > 3 and w[3])
        if cur and new_word and (w[0] - cur[-1][1] > 1.0 or w[1] - cur[0][0] > 6 or len(text.strip()) > 84):
            cues.append(cur)
            cur = []
        cur.append(w)
        if w[2].rstrip()[-1:] in ".?!…" and cur[-1][1] - cur[0][0] > 1.2:
            cues.append(cur)
            cur = []
    if cur:
        cues.append(cur)

    out = []
    for i, c in enumerate(cues, 1):
        text = "".join(x[2] for x in c).strip()
        if len(text) > 42:
            spaces = [j for j, ch in enumerate(text) if ch == " "]
            if spaces:
                cut = min(spaces, key=lambda j: abs(j - len(text) / 2))
                text = text[:cut] + "\n" + text[cut + 1:]
        out.append(f"{i}\n{_ts(c[0][0], ',')} --> {_ts(c[-1][1], ',')}\n{text}\n")
    return "\n".join(out)


def safe_name(title):
    name = "".join(c if c.isalnum() or c in " -_.'" else "_" for c in title).strip(" .")
    return (name or "transcription")[:80]
