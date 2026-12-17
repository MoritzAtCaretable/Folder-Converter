"""
converter_core — the Folder Converter's conversion logic, without any UI.

Formats and defaults, presets, the FFMPEG commands, background removal
(colour key, or AI via rembg), Real-ESRGAN upscaling and the batch run itself.
The UI (webui_api.py + webui/) only calls ConversionEngine.run() and the
preset helpers.

Presets describe the OUTPUT recipe only; the input is whatever you select.
Stored in ~/.folder_converter/presets.json
"""

import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

# Source for the rembg worker subprocess. rembg/onnxruntime can deadlock when
# imported on a background thread of a GUI process on macOS, so we run it in
# its own process and talk to it over stdin/stdout with one JSON request per line.
AI_WORKER_SRC = r'''
import sys, json
_out = sys.stdout            # keep the real stdout for our JSON protocol
sys.stdout = sys.stderr      # send any library chatter to stderr instead
def emit(o):
    _out.write(json.dumps(o) + "\n"); _out.flush()
try:
    from rembg import remove, new_session
    from PIL import Image, ImageFilter
    Image.MAX_IMAGE_PIXELS = None
    sess = new_session()
except BaseException as e:
    emit({"ready": False, "err": repr(e)}); sys.exit(1)
def clean_edges(img, erode, feather):
    if erode <= 0 and feather <= 0:
        return img
    a = img.getchannel("A")
    for _ in range(int(erode)):
        a = a.filter(ImageFilter.MinFilter(3))   # shrink mask ~1px, clips the fringe
    if feather > 0:
        a = a.filter(ImageFilter.GaussianBlur(feather))
    img.putalpha(a)
    return img
emit({"ready": True})
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        if req.get("cmd") == "quit":
            break
        img = Image.open(req["in"]).convert("RGBA")
        if req.get("matting"):
            out = remove(img, session=sess, alpha_matting=True,
                         alpha_matting_foreground_threshold=int(req.get("mat_fg", 240)),
                         alpha_matting_background_threshold=int(req.get("mat_bg", 10)),
                         alpha_matting_erode_size=int(req.get("mat_erode", 10)))
        else:
            out = remove(img, session=sess)
        out = clean_edges(out, req.get("erode", 0), req.get("feather", 0.0))
        out.save(req["out"])
        emit({"ok": True})
    except Exception as e:
        emit({"ok": False, "err": repr(e)})
'''

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

VIDEO_EXTS = {"mp4", "mov", "mkv", "avi", "webm", "flv", "wmv", "m4v", "mpg", "mpeg"}
AUDIO_EXTS = {"wav", "mp3", "flac", "aac", "ogg", "opus", "m4a", "wma"}
IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS

VIDEO_FORMATS = ["webm", "mov", "mp4"]
AUDIO_FORMATS = ["mp3", "opus", "wav"]
IMAGE_FORMATS = ["png", "jpg", "webp"]
TARGET_FORMATS = VIDEO_FORMATS + AUDIO_FORMATS + IMAGE_FORMATS

DEFAULT_CRF = {"webm": "30", "mov": "23", "mp4": "23"}
RESIZE_OPS = ["Crop", "Stretch", "Fit (pad)"]
IMG_OPS = ["Stretch", "Fit (keep aspect)", "Crop",
           "Width (keep aspect)", "Height (keep aspect)"]
SAMPLE_RATES = ["Keep", "48000", "44100", "96000"]
CHANNELS = ["Keep", "1", "2"]

OUTPUT_SUFFIX = " - converted"
TRIM_FOLDER = "trim" + OUTPUT_SUFFIX
# "Bilder verkleinern": its own target next to the formats (see image_shrink.py)
SHRINK_TARGET = "shrink"
SHRINK_FOLDER = "verkleinert" + OUTPUT_SUFFIX
SHRINK_LEVELS = ["lossless", "balanced", "strong"]
SHRINK_FORMATS = ["webp", "avif", "keep", "smallest"]
SHRINK_MAX_EDGES = ["0", "3840", "2560", "1920", "1280"]
PRESET_FILE = Path.home() / ".folder_converter" / "presets.json"

# When launched via pythonw (no console), child processes would otherwise flash
# a console window each time — this suppresses that on Windows.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# Large or 16-bit images can decode to multi-GB frames; ffmpeg's default single
# allocation cap (~2 GB) then rejects them with a "no packets" error. Raise it.
MAX_ALLOC = 8 * 1024 ** 3  # 8 GiB


def media_kind(ext):
    """'video' | 'audio' | 'image' for a file extension (without the dot)."""
    ext = ext.lower().lstrip(".")
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    return "image"


def fmt_time(seconds):
    """75.25 -> '1:15,25' (German decimal comma, hours only when needed)."""
    t = round(max(0.0, float(seconds)), 2)
    h, rest = divmod(t, 3600)
    m, s = divmod(rest, 60)
    sec = f"{s:05.2f}".replace(".", ",")
    return f"{int(h)}:{int(m):02d}:{sec}" if h else f"{int(m)}:{sec}"


def fmt_size(num):
    """1234567 -> '1,2 MB'."""
    units = ["B", "KB", "MB", "GB", "TB"]
    v, u = float(num), 0
    while v >= 1024 and u < len(units) - 1:
        v /= 1024
        u += 1
    text = f"{v:.0f}" if u == 0 or v >= 100 else f"{v:.1f}"
    return text.replace(".", ",") + " " + units[u]


def _app_dir():
    """The folder the app lives in (where this script sits)."""
    try:
        return Path(__file__).resolve().parent
    except NameError:
        return Path(os.path.abspath(sys.argv[0])).parent


def asset_path(name):
    """Locate a bundled file (icon, realesrgan/, …) sitting next to this script,
    regardless of how it was launched (`python converter.py` or the .app launcher)."""
    bases = []
    try:
        bases.append(Path(__file__).resolve().parent)
    except NameError:
        pass
    bases.append(Path(os.path.abspath(sys.argv[0])).parent)
    for base in bases:
        p = base / name
        if p.exists():
            return p
    return bases[0] / name


def resolve_ffmpeg():
    """Find ffmpeg even when PATH is minimal (e.g. launched from a Mac app icon)."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    for cand in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
                 "/usr/bin/ffmpeg", "/snap/bin/ffmpeg"):
        if os.path.exists(cand):
            return cand
    return None


CONFIG_FILE = Path.home() / ".folder_converter" / "config.json"


def load_config():
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_config(cfg):
    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except Exception:
        pass


def _realesrgan_binname():
    return "realesrgan-ncnn-vulkan.exe" if os.name == "nt" else "realesrgan-ncnn-vulkan"


def _realesrgan_os_subdir():
    if sys.platform == "darwin":
        return "macos"
    if os.name == "nt":
        return "windows"
    return "linux"


def resolve_realesrgan(configured=None):
    """Find the realesrgan-ncnn-vulkan binary. Order: user-set path (only if it
    really points at the binary), a bundled realesrgan/ folder next to the app
    (searched recursively, so an extra dated subfolder from the zip is fine),
    PATH, then common locations."""
    binname = _realesrgan_binname()
    if configured and os.path.exists(configured) and Path(configured).name == binname:
        return configured
    root = asset_path("realesrgan")
    direct = root / _realesrgan_os_subdir() / binname
    if direct.exists():
        return str(direct)
    if root.exists():
        try:
            for cand in root.rglob(binname):
                return str(cand)
        except Exception:
            pass
    found = shutil.which(binname)
    if found:
        return found
    cands = ["/opt/homebrew/bin/" + binname, "/usr/local/bin/" + binname]
    home = Path.home()
    for d in (home / "Downloads", home / "Desktop", home):
        cands.append(str(d / "realesrgan-ncnn-vulkan" / binname))
    for cand in cands:
        if os.path.exists(cand):
            return cand
    return None


# ---------------------------------------------------------------------------
# Form (= one output recipe) and presets
# ---------------------------------------------------------------------------

DEFAULT_FORM = {
    "target": "webm", "resize": False, "width": 1920, "height": 1080,
    "resize_op": "Crop", "crf": 30, "normalize": False, "target_db": 0.0,
    "bitrate": "128k", "samplerate": "Keep", "channels": "Keep",
    "trim": False, "trim_start": 0.0, "trim_end": 0.0,
    "img_resize": False, "img_width": 2500, "img_height": 2500,
    "img_op": "Stretch", "img_quality": 90,
    "img_trim": False, "img_trim_l": 0, "img_trim_r": 0,
    "img_trim_t": 0, "img_trim_b": 0,
    "img_bg_mode": "off", "img_bg_color": "#FFFFFF",
    "img_bg_similarity": 0.15, "img_bg_blend": 0.0,
    "img_ai_erode": 1, "img_ai_feather": 0.5,
    "img_ai_matting": False, "img_ai_fg": 240, "img_ai_bg": 10,
    "img_ai_mat_erode": 10,
    "img_upscale": False, "img_upscale_factor": "4", "img_upscale_mode": "Photo",
    # loudness normalization (EBU R128) as an alternative to peak normalization
    "norm_mode": "peak", "target_lufs": -16.0, "target_tp": -1.5,
    # cut silence at the start/end of audio files
    "silence": False, "silence_db": -50.0, "silence_pad": 0.1,
    # video targets: keep the audio track, drop it, or save it as its own file
    "audio_mode": "keep", "split_format": "mp3",
    # "Bilder verkleinern"
    "shrink_level": "balanced", "shrink_format": "webp", "shrink_max": "0",
    "shrink_strip": True,
}

NORM_MODES = ["peak", "loudness"]
AUDIO_MODES = ["keep", "remove", "split"]

INT_FIELDS = {"width", "height", "crf", "img_width", "img_height", "img_quality",
              "img_trim_l", "img_trim_r", "img_trim_t", "img_trim_b",
              "img_ai_erode", "img_ai_fg", "img_ai_bg", "img_ai_mat_erode"}
FLOAT_FIELDS = {"target_db", "trim_start", "trim_end",
                "img_bg_similarity", "img_bg_blend", "img_ai_feather",
                "target_lufs", "target_tp", "silence_db", "silence_pad"}
BOOL_FIELDS = {"resize", "normalize", "trim", "img_resize", "img_trim",
               "img_ai_matting", "img_upscale", "silence", "shrink_strip"}

DEFAULT_PRESETS = {
    "To Opus (peak normalize)": {
        "target": "opus", "resize": False, "width": 1920, "height": 1080,
        "resize_op": "Crop", "crf": 30, "normalize": True, "target_db": 0.0,
        "bitrate": "128k", "samplerate": "48000", "channels": "2",
    },
    "To WebM (crop 1800x1080)": {
        "target": "webm", "resize": True, "width": 1800, "height": 1080,
        "resize_op": "Crop", "crf": 30, "normalize": False, "target_db": 0.0,
        "bitrate": "128k", "samplerate": "Keep", "channels": "Keep",
    },
    "To PNG (resize 2500, stretch)": {
        "target": "png", "img_resize": True, "img_width": 2500,
        "img_height": 2500, "img_op": "Stretch", "img_quality": 90,
    },
}

RENAME_MAP = {
    "WAV -> Opus (peak normalize)": "To Opus (peak normalize)",
    "MOV -> WebM (crop 1800x1080)": "To WebM (crop 1800x1080)",
}


def coerce_form(values):
    """Turn raw form values (numbers may arrive as text) into a typed recipe.
    Raises ValueError if a numeric field isn't a number."""
    form = {}
    for key, default in DEFAULT_FORM.items():
        v = values.get(key, default)
        if key in INT_FIELDS:
            form[key] = int(str(v).strip())
        elif key in FLOAT_FIELDS:
            form[key] = float(str(v).strip().replace(",", "."))
        elif key in BOOL_FIELDS:
            form[key] = bool(v)
        else:
            form[key] = str(v).strip()
    if form["target"] not in TARGET_FORMATS + [SHRINK_TARGET]:
        raise ValueError(f"unknown target format: {form['target']}")
    for key, allowed in (("shrink_level", SHRINK_LEVELS), ("shrink_format", SHRINK_FORMATS),
                         ("shrink_max", SHRINK_MAX_EDGES)):
        if form[key] not in allowed:
            form[key] = DEFAULT_FORM[key]
    if form["norm_mode"] not in NORM_MODES:
        form["norm_mode"] = "peak"
    if form["audio_mode"] not in AUDIO_MODES:
        form["audio_mode"] = "keep"
    if form["split_format"] not in AUDIO_FORMATS:
        form["split_format"] = "mp3"
    return form


def conversion_opts(form):
    """The recipe as the conversion expects it ('Keep' → leave unchanged)."""
    opts = dict(form)
    opts["samplerate"] = None if form["samplerate"] == "Keep" else form["samplerate"]
    opts["channels"] = None if form["channels"] == "Keep" else form["channels"]
    return opts


def write_presets(presets):
    try:
        PRESET_FILE.parent.mkdir(parents=True, exist_ok=True)
        PRESET_FILE.write_text(json.dumps(presets, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


def load_presets():
    presets = None
    try:
        if PRESET_FILE.exists():
            presets = json.loads(PRESET_FILE.read_text(encoding="utf-8"))
    except Exception:
        presets = None
    seeded = presets is None
    if seeded:
        presets = {name: dict(p) for name, p in DEFAULT_PRESETS.items()}
    changed = False
    for old, new in RENAME_MAP.items():
        if old in presets and new not in presets:
            presets[new] = presets.pop(old)
            changed = True
    for p in presets.values():
        if "img_trim_px" in p:  # migrate old single-value trim to per-edge
            v = p.pop("img_trim_px")
            for k in ("img_trim_l", "img_trim_r", "img_trim_t", "img_trim_b"):
                p.setdefault(k, v)
            changed = True
        if "img_bg_remove" in p:  # migrate old single bg toggle to mode string
            p.setdefault("img_bg_mode", "color" if p.pop("img_bg_remove") else "off")
            changed = True
        for k, v in DEFAULT_FORM.items():
            if k not in p:
                p[k] = v
                changed = True
    if seeded or changed:
        write_presets(presets)
    return presets


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------

class ConversionEngine:
    """Runs a batch — without any UI.

    Feedback goes out through three callbacks, called from the worker thread
    (so they must be thread-safe):
      log(text), status(title, detail), progress(done, total)
    """

    def __init__(self, log=print, status=None, progress=None):
        self.log = log
        self.status = status or (lambda title, detail="": None)
        self.progress = progress or (lambda done, total: None)
        found = resolve_ffmpeg()
        self.ffmpeg_found = found is not None
        self.ffmpeg = found or "ffmpeg"
        self.cancel_event = threading.Event()
        self._lock = threading.Lock()          # shared state of a running batch
        self._procs = set()                    # running child processes (for cancel)
        self._claimed = set()                  # output names handed out in this batch
        self._active = {}                      # file number -> name, while it runs
        self._workers, self._verb, self._total, self._done = 1, "", 0, 0
        self._ai_lock = threading.Lock()       # one rembg worker process
        self._gpu_lock = threading.Lock()      # one Real-ESRGAN run at a time
        self._ai_proc = None
        self._ai_q = None
        self._ai_err = None
        self._upscaler_prepared = False
        self._encoder_list = None
        atexit.register(self.shutdown_ai_worker)

    def has_encoder(self, name):
        """True if this ffmpeg build ships the encoder (Homebrew's lacks libvorbis)."""
        if self._encoder_list is None:
            try:
                out = subprocess.run([self.ffmpeg, "-hide_banner", "-encoders"],
                                     capture_output=True, text=True, errors="replace",
                                     creationflags=NO_WINDOW).stdout
            except Exception:
                out = ""
            self._encoder_list = {line.split()[1] for line in out.splitlines()
                                  if len(line.split()) > 1 and len(line.split()[0]) == 6}
        return name in self._encoder_list

    def cancel(self):
        self.cancel_event.set()
        with self._lock:
            procs = list(self._procs)
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass

    def _ffmpeg_error(self, err):
        """Pull the meaningful cause out of ffmpeg's stderr, not the generic tail."""
        lines = [l.strip() for l in (err or "").splitlines() if l.strip()]
        keys = ("error", "cannot", "invalid", "unsupported", "no such",
                "permission", "exceeds", "too large", "allocate", "get_buffer",
                "not found", "no space")
        hits = [l for l in lines
                if any(k in l.lower() for k in keys)
                and "received no packets" not in l.lower()
                and "conversion failed" not in l.lower()]
        if hits:
            return " | ".join(hits[:2])
        return lines[-1] if lines else "unbekannter Fehler"

    def detect_max_volume(self, src):
        result = subprocess.run(
            [self.ffmpeg, "-hide_banner", "-i", str(src),
             "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, creationflags=NO_WINDOW)
        m = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?) dB", result.stderr)
        return float(m.group(1)) if m else None

    def detect_duration(self, src):
        """Read the media duration in seconds from ffmpeg's info output."""
        result = subprocess.run(
            [self.ffmpeg, "-hide_banner", "-i", str(src)],
            capture_output=True, text=True, creationflags=NO_WINDOW)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
        if not m:
            return None
        h, mnt, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
        return h * 3600 + mnt * 60 + s

    def detect_dimensions(self, src):
        """Read the first video/image stream's pixel dimensions (w, h)."""
        result = subprocess.run(
            [self.ffmpeg, "-hide_banner", "-i", str(src)],
            capture_output=True, text=True, creationflags=NO_WINDOW)
        for line in result.stderr.splitlines():
            if "Video:" in line:
                m = re.search(r"\b(\d+)x(\d+)\b", line)
                if m:
                    return int(m.group(1)), int(m.group(2))
        return None

    def detect_has_alpha(self, src):
        """True if the source's video stream uses an alpha-bearing pixel format."""
        result = subprocess.run(
            [self.ffmpeg, "-hide_banner", "-i", str(src)],
            capture_output=True, text=True, creationflags=NO_WINDOW)
        tokens = ("yuva", "rgba", "argb", "abgr", "bgra", "ya8", "ya16",
                  "gbrap", "rgba64")
        for line in result.stderr.splitlines():
            if "Video:" in line:
                low = line.lower()
                return any(tok in low for tok in tokens)
        return False

    def probe_media(self, src):
        """Duration and streams of a video/audio file, from ffmpeg's info output:
        {"duration", "video", "audio", "width", "height", "acodec"}."""
        result = subprocess.run(
            [self.ffmpeg, "-hide_banner", "-i", str(src)],
            capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
        info = {"duration": None, "video": False, "audio": False,
                "width": None, "height": None, "acodec": "", "rate": None}
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
        if m:
            info["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        for line in result.stderr.splitlines():
            if "Video:" in line and "attached pic" not in line and not info["video"]:
                info["video"] = True
                d = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
                if d:
                    info["width"], info["height"] = int(d.group(1)), int(d.group(2))
            elif "Audio:" in line and not info["audio"]:
                info["audio"] = True
                c = re.search(r"Audio:\s*([\w-]+)", line)
                info["acodec"] = c.group(1) if c else ""
                r = re.search(r"(\d+) Hz", line)
                info["rate"] = int(r.group(1)) if r else None
        return info

    @staticmethod
    def _window_filter(window):
        if window is None:
            return ""
        return f"atrim=start={window[0]:.3f}:end={window[1]:.3f},asetpts=PTS-STARTPTS,"

    def measure_loudness(self, src, target_lufs, target_tp, window=None):
        """First loudnorm pass (EBU R128). Returns {"filter", "input_i"} for a
        linear second pass, or None if the audio is silent/unreadable."""
        af = (self._window_filter(window)
              + f"loudnorm=I={target_lufs}:TP={target_tp}:LRA=11:print_format=json")
        result = subprocess.run(
            [self.ffmpeg, "-hide_banner", "-i", str(src), "-vn", "-af", af, "-f", "null", "-"],
            capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
        blocks = re.findall(r"\{[^{}]*\}", result.stderr)
        try:
            m = json.loads(blocks[-1])
            measured = {k: float(m[k]) for k in
                        ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
        except (IndexError, KeyError, ValueError):
            return None
        if not all(abs(v) < 1e6 for v in measured.values()):   # -inf: digital silence
            return None
        # linear (pure gain) mode needs a target range at least as wide as the source's
        lra = min(20, max(11, int(measured["input_lra"]) + 1))
        return {"input_i": measured["input_i"], "filter": (
            f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={lra}"
            f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
            f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
            f":offset={measured['target_offset']}:linear=true")}

    def detect_silence_window(self, src, window, threshold_db, pad):
        """Shrink `window` (start, end) by the silence at its start and end.
        Returns (start, end) or None when everything in it is silent."""
        a, b = window
        af = self._window_filter(window) + f"silencedetect=noise={threshold_db}dB:d=0.05"
        result = subprocess.run(
            [self.ffmpeg, "-hide_banner", "-i", str(src), "-vn", "-af", af, "-f", "null", "-"],
            capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
        silences = []                       # [start, end] relative to the window
        for line in result.stderr.splitlines():
            m = re.search(r"silence_start:\s*(-?[\d.]+)", line)
            if m:
                silences.append([max(0.0, float(m.group(1))), None])
            m = re.search(r"silence_end:\s*(-?[\d.]+)", line)
            if m and silences:
                silences[-1][1] = float(m.group(1))
        length = b - a
        lead, tail = 0.0, length
        if silences and silences[0][0] <= 0.02:
            lead = silences[0][1] if silences[0][1] is not None else length
        if silences and (silences[-1][1] is None or silences[-1][1] >= length - 0.02):
            tail = silences[-1][0]
        if tail - lead <= 0.05:
            return None
        return (a + max(0.0, lead - pad), a + min(length, tail + pad))

    def build_trim_command(self, src, dst, start, end, info, fast=False, has_alpha=False):
        """Cut [start, end] seconds out of src into dst (same format).
        fast=True copies the streams (no re-encode, cuts snap to keyframes);
        otherwise the cut is frame-accurate and re-encoded at high quality."""
        ext = Path(dst).suffix.lower().lstrip(".")
        cmd = [self.ffmpeg, "-hide_banner", "-y", "-ss", f"{start:.3f}", "-i", str(src),
               "-t", f"{max(0.0, end - start):.3f}", "-map_metadata", "0"]
        if fast:
            cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
        elif media_kind(ext) == "audio":
            acodec = info.get("acodec", "")
            cmd += ["-vn"] + {
                "mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
                "opus": ["-c:a", "libopus", "-b:a", "160k"],
                "ogg": (["-c:a", "libvorbis", "-q:a", "6"]
                        if acodec == "vorbis" and self.has_encoder("libvorbis")
                        else ["-c:a", "libopus", "-b:a", "160k"]),
                "m4a": ["-c:a", "aac", "-b:a", "192k"],
                "aac": ["-c:a", "aac", "-b:a", "192k"],
                "flac": ["-c:a", "flac"],
                # keep the bit depth of the source (pcm_s24le stays 24 bit)
                "wav": ["-c:a", acodec if acodec.startswith("pcm_") else "pcm_s16le"],
                "wma": ["-c:a", "wmav2", "-b:a", "192k"],
            }.get(ext, [])
        elif ext in ("mp4", "mov", "m4v", "mkv"):
            cmd += ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k"]
        elif ext == "webm" and has_alpha:
            cmd += ["-c:v", "libvpx", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0",
                    "-crf", "20", "-b:v", "4M", "-c:a", "libopus", "-b:a", "160k"]
        elif ext == "webm":
            cmd += ["-c:v", "libvpx-vp9", "-crf", "24", "-b:v", "0", "-row-mt", "1",
                    "-c:a", "libopus", "-b:a", "160k"]
        else:  # avi / wmv / flv / mpg: the container's default codecs at high quality
            cmd += ["-q:v", "2", "-q:a", "2"]
        if ext in ("mp4", "mov", "m4v", "m4a"):
            cmd += ["-movflags", "+faststart"]
        cmd.append(str(dst))
        return cmd

    def _ensure_rembg_model(self):
        """Pre-download the u2net model with visible progress in the app log.
        rembg's own download is silent (it writes to the terminal, not our log),
        which makes the first run look frozen. Downloading it ourselves to the
        location rembg expects (~/.u2net/u2net.onnx) gives the user feedback."""
        import urllib.request
        model_dir = Path.home() / ".u2net"
        model_path = model_dir / "u2net.onnx"
        if model_path.exists() and model_path.stat().st_size > 50_000_000:
            return  # already present
        model_dir.mkdir(parents=True, exist_ok=True)
        url = ("https://github.com/danielgatis/rembg/releases/download/"
               "v0.0.0/u2net.onnx")
        self.log("   Erster KI-Lauf: Modell wird geladen (ca. 170 MB, einmalig) …")
        tmp = model_path.with_name("u2net.onnx.part")
        last = [-5]

        def hook(blocks, bsize, total):
            if total > 0:
                pct = min(100, int(blocks * bsize * 100 / total))
                if pct >= last[0] + 5:
                    last[0] = pct
                    self.log(f"      Modell-Download: {pct} %")

        try:
            urllib.request.urlretrieve(url, tmp, reporthook=hook)
            tmp.replace(model_path)
            self.log("   Modell geladen.")
        except Exception as e:
            try:
                tmp.unlink()
            except Exception:
                pass
            self.log(f"   (Vorab-Download fehlgeschlagen: {e} — rembg lädt es selbst)")

    def _ai_readline(self, timeout):
        """Read one line from the AI worker, honouring cancel; None on timeout."""
        import queue
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.cancel_event.is_set():
                return "__CANCEL__"
            try:
                return self._ai_q.get(timeout=0.5)
            except queue.Empty:
                continue
        return None

    def _ai_read_json(self, timeout):
        """Read lines until a JSON object arrives. Returns (msg | '__CANCEL__' | None, noise)."""
        noise = []
        for _ in range(100):
            line = self._ai_readline(timeout)
            if line == "__CANCEL__":
                return "__CANCEL__", noise
            if line is None:
                return None, noise
            line = line.strip()
            if not line:
                continue
            try:
                return json.loads(line), noise
            except Exception:
                noise.append(line)
        return None, noise

    def shutdown_ai_worker(self):
        proc = self._ai_proc
        self._ai_proc = None
        if proc and proc.poll() is None:
            try:
                proc.stdin.write('{"cmd": "quit"}\n')
                proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.terminate()
            except Exception:
                pass

    def _ai_stderr_tail(self):
        try:
            return " | ".join(list(self._ai_err)[-4:]) if self._ai_err else ""
        except Exception:
            return ""

    def _ensure_ai_worker(self):
        """Start the rembg worker process if needed. Returns None or an error string."""
        if self._ai_proc is not None and self._ai_proc.poll() is None:
            return None
        # make sure the model is present first (visible download), so the worker
        # doesn't have to fetch it silently
        self._ensure_rembg_model()
        self.log("   KI-Engine wird in einem eigenen Prozess gestartet (einmalig) …")
        import queue
        from collections import deque
        self._ai_q = queue.Queue()
        self._ai_err = deque(maxlen=50)
        try:
            self._ai_proc = subprocess.Popen(
                [sys.executable, "-u", "-c", AI_WORKER_SRC],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, creationflags=NO_WINDOW)
        except Exception as e:
            return f"KI-Prozess konnte nicht gestartet werden: {e}"

        def out_reader(p, q):
            try:
                for ln in p.stdout:
                    q.put(ln)
            except Exception:
                pass
            q.put(None)

        def err_reader(p, buf):
            try:
                for ln in p.stderr:
                    buf.append(ln.rstrip())
            except Exception:
                pass

        threading.Thread(target=out_reader, args=(self._ai_proc, self._ai_q),
                         daemon=True).start()
        threading.Thread(target=err_reader, args=(self._ai_proc, self._ai_err),
                         daemon=True).start()

        msg, noise = self._ai_read_json(300)  # generous: import + model load
        if msg == "__CANCEL__":
            return "cancelled"
        if msg is None:
            tail = self._ai_stderr_tail() or " | ".join(noise[-4:])
            self.shutdown_ai_worker()
            return ("KI-Engine ist nicht gestartet: "
                    + (tail or "keine Antwort innerhalb von 5 Minuten "
                               "(Problem mit onnxruntime/Umgebung)."))
        if not msg.get("ready"):
            tail = self._ai_stderr_tail() or " | ".join(noise[-4:])
            self.shutdown_ai_worker()
            return (f"KI-Engine konnte nicht starten: {msg.get('err', 'unbekannt')}"
                    + (f" | {tail}" if tail else ""))
        self.log("   KI-Engine bereit.")
        return None

    def _upscale_image(self, src, out_png, factor, mode):
        """Upscale an image with realesrgan-ncnn-vulkan. Returns None or an error.
        Runs one image at a time even in parallel batches (it fills the GPU)."""
        with self._gpu_lock:
            return self._upscale_image_locked(src, out_png, factor, mode)

    def _upscale_image_locked(self, src, out_png, factor, mode):
        exe = resolve_realesrgan(load_config().get("realesrgan_path"))
        if not exe:
            return ("Real-ESRGAN nicht gefunden — den Ordner realesrgan-ncnn-vulkan "
                    "unter 'realesrgan/' neben die App legen oder so installieren, "
                    "dass er im PATH liegt.")
        if not self._upscaler_prepared:
            folder = str(Path(exe).parent)
            if os.name != "nt":
                try:  # explicitly make the BINARY executable (u+rwX alone won't add
                      # the x-bit if the zip extracted it without one)
                    os.chmod(exe, os.stat(exe).st_mode | 0o755)
                except Exception:
                    pass
                try:  # readable models + executable subdirs
                    subprocess.run(["chmod", "-R", "u+rwX", folder],
                                   capture_output=True)
                except Exception:
                    pass
            if sys.platform == "darwin":  # clear Gatekeeper quarantine
                try:
                    subprocess.run(["xattr", "-dr", "com.apple.quarantine", folder],
                                   capture_output=True)
                except Exception:
                    pass
            self._upscaler_prepared = True
        model = "realesrgan-x4plus-anime" if mode == "Illustration" else "realesrgan-x4plus"
        cmd = [exe, "-i", str(src), "-o", str(out_png),
               "-n", model, "-s", str(factor), "-f", "png"]
        models_dir = Path(exe).parent / "models"
        if models_dir.exists():
            cmd += ["-m", str(models_dir)]
        try:
            rc, err = self._run_proc(cmd)
        except PermissionError:
            return ("Real-ESRGAN darf nicht ausgeführt werden. Einmalig im Terminal beheben:\n"
                    f'      chmod +x "{exe}"\n'
                    f'      xattr -dr com.apple.quarantine "{Path(exe).parent}"')
        except Exception as e:
            return f"Real-ESRGAN konnte nicht gestartet werden: {e}"
        if rc != 0 or not Path(out_png).exists():
            tail = " ".join((err or "").strip().splitlines()[-2:])[:200]
            return f"Real-ESRGAN fehlgeschlagen: {tail or 'unbekannter Fehler'}"
        return None

    def _ai_cutout(self, src, out_png, ai_opts=None):
        """Run rembg in the worker process. Returns None on success, else an error.
        The worker answers one request at a time, so parallel files queue here."""
        with self._ai_lock:
            return self._ai_cutout_locked(src, out_png, ai_opts)

    def _ai_cutout_locked(self, src, out_png, ai_opts=None):
        err = self._ensure_ai_worker()
        if err:
            return err
        req = {"in": str(src), "out": str(out_png)}
        req.update(ai_opts or {})
        try:
            self._ai_proc.stdin.write(json.dumps(req) + "\n")
            self._ai_proc.stdin.flush()
        except Exception as e:
            self.shutdown_ai_worker()
            return f"KI-Engine nicht erreichbar: {e}"
        msg, noise = self._ai_read_json(600)
        if msg == "__CANCEL__":
            return "cancelled"
        if msg is None:
            tail = self._ai_stderr_tail() or " | ".join(noise[-4:])
            self.shutdown_ai_worker()
            return "KI-Engine reagiert nicht mehr" + (f": {tail}" if tail else ".")
        if msg.get("ok"):
            return None
        return f"KI-Hintergrundentfernung fehlgeschlagen: {msg.get('err', 'unbekannt')}"

    def build_command(self, src, dst, target, opts, gain_db, duration=None,
                      dims=None, has_alpha=False, loudness=None, window=None,
                      src_rate=None):
        """loudness: second-pass loudnorm filter from measure_loudness();
        window: (start, end) in seconds to keep (trim + silence removal);
        src_rate: source sample rate, restored after loudnorm (which resamples)."""
        is_audio = target in AUDIO_FORMATS
        is_image = target in IMAGE_FORMATS
        cmd = [self.ffmpeg, "-hide_banner", "-max_alloc", str(MAX_ALLOC),
               "-y", "-i", str(src)]

        if is_audio and window is not None:
            start, end = window
            if start > 0:
                cmd += ["-ss", f"{start:.3f}"]
            cmd += ["-t", f"{end - start:.3f}"]
        elif is_audio and opts["trim"] and duration is not None:
            start = max(0.0, opts["trim_start"])
            keep = duration - start - max(0.0, opts["trim_end"])
            if start > 0:
                cmd += ["-ss", f"{start:.3f}"]
            cmd += ["-t", f"{keep:.3f}"]

        if is_image:
            parts = []
            l = max(0, opts["img_trim_l"]); r = max(0, opts["img_trim_r"])
            t = max(0, opts["img_trim_t"]); b = max(0, opts["img_trim_b"])
            trim_on = opts["img_trim"] and (l + r + t + b) > 0
            if trim_on:
                # shave the requested px off each chosen edge
                parts.append(f"crop=iw-{l + r}:ih-{t + b}:{l}:{t}")
            if opts["img_resize"]:
                w, h, op = opts["img_width"], opts["img_height"], opts["img_op"]
                if op == "Stretch":
                    parts.append(f"scale={w}:{h}")
                elif op == "Fit (keep aspect)":
                    parts.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease")
                elif op == "Crop":
                    parts.append(f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                                 f"crop={w}:{h}")
                elif op == "Width (keep aspect)":
                    parts.append(f"scale={w}:-1")
                else:  # Height (keep aspect)
                    parts.append(f"scale=-1:{h}")
            elif trim_on and dims:
                # no resize requested: stretch the trimmed image back to original size
                parts.append(f"scale={dims[0]}:{dims[1]}")
            if parts:
                chain = ",".join(parts)
                # premultiplied alpha avoids white/dark halos on transparent edges
                if target in ("png", "webp"):
                    chain = (f"format=rgba,premultiply=inplace=1,{chain},"
                             f"unpremultiply=inplace=1")
                geo_chain = chain
            else:
                geo_chain = ""

            vf = []
            if opts.get("img_bg_mode") == "color":
                col = opts["img_bg_color"].strip()
                col = "0x" + col[1:] if col.startswith("#") else col  # #RRGGBB -> 0xRRGGBB
                vf.append("format=rgba")
                vf.append(f"colorkey={col}:{opts['img_bg_similarity']}:"
                          f"{opts['img_bg_blend']}")
            if geo_chain:
                vf.append(geo_chain)
            if vf:
                cmd += ["-vf", ",".join(vf)]
            cmd += ["-frames:v", "1"]
            q = max(1, min(100, opts["img_quality"]))
            if target == "jpg":
                cmd += ["-q:v", str(round(31 - (q - 1) / 99 * 29))]  # 1..100 -> 31..2
            elif target == "webp":
                cmd += ["-c:v", "libwebp", "-quality", str(q)]
            # png is lossless; no quality flag
            cmd.append(str(dst))
            return cmd

        if not is_audio and opts["resize"]:
            w, h, op = opts["width"], opts["height"], opts["resize_op"]
            if op == "Crop":
                vf = f"crop={w}:{h}"
            elif op == "Stretch":
                vf = f"scale={w}:{h}"
            else:  # Fit (pad)
                vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                      f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2")
            cmd += ["-vf", vf]

        # video targets can drop their audio (it may be saved separately)
        no_audio = not is_audio and opts.get("audio_mode", "keep") in ("remove", "split")
        if no_audio:
            cmd += ["-an"]
        else:
            af = None
            loud = opts["normalize"] and opts.get("norm_mode", "peak") == "loudness"
            if loud:
                af = loudness
            elif opts["normalize"] and gain_db is not None:
                af = f"volume={gain_db}dB"
            if af:
                cmd += ["-af", af]
            if opts["samplerate"]:
                cmd += ["-ar", opts["samplerate"]]
            elif loud and af and src_rate:
                cmd += ["-ar", str(src_rate)]   # loudnorm outputs 192 kHz otherwise
            if opts["channels"]:
                cmd += ["-ac", opts["channels"]]

        if is_audio:
            cmd += ["-vn"]
            if target == "wav":
                cmd += ["-c:a", "pcm_s16le"]
            elif target == "mp3":
                cmd += ["-c:a", "libmp3lame", "-b:a", opts["bitrate"]]
            elif target == "opus":
                cmd += ["-c:a", "libopus", "-b:a", opts["bitrate"]]
        else:
            if target == "webm" and has_alpha:
                # VP9 alpha is unreliable; VP8 (libvpx) + yuva420p is the standard
                # transparent-webm path. -auto-alt-ref 0 keeps the alpha plane intact.
                vargs = ["-c:v", "libvpx", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0",
                         "-crf", str(opts["crf"]), "-b:v", "2M"]
                aargs = ["-c:a", "libopus", "-b:a", opts["bitrate"]]
            elif target == "webm":
                vargs = ["-c:v", "libvpx-vp9", "-crf", str(opts["crf"]),
                         "-b:v", "0", "-row-mt", "1"]
                aargs = ["-c:a", "libopus", "-b:a", opts["bitrate"]]
            else:  # mp4 / mov (H.264 — no transparency support)
                vargs = ["-c:v", "libx264", "-crf", str(opts["crf"]),
                         "-preset", "medium", "-pix_fmt", "yuv420p"]
                aargs = ["-c:a", "aac", "-b:a", opts["bitrate"]]
            cmd += vargs + ([] if no_audio else aargs)

        cmd.append(str(dst))
        return cmd

    @staticmethod
    def _unique_path(dst):
        """If dst exists, return name01/name02/... so nothing gets overwritten."""
        if not dst.exists():
            return dst
        n = 1
        while True:
            cand = dst.with_name(f"{dst.stem}{n:02d}{dst.suffix}")
            if not cand.exists():
                return cand
            n += 1

    def _claim(self, dst):
        """Like _unique_path, but safe while several files run at once: a name
        handed out during this batch is never handed out again."""
        with self._lock:
            cand, n = dst, 0
            while cand.exists() or cand in self._claimed:
                n += 1
                cand = dst.with_name(f"{dst.stem}{n:02d}{dst.suffix}")
            self._claimed.add(cand)
            return cand

    def _run_proc(self, cmd):
        """Run a command so that cancel() can stop it; returns (returncode, stderr)."""
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, errors="replace", creationflags=NO_WINDOW)
        with self._lock:
            self._procs.add(proc)
        if self.cancel_event.is_set():
            proc.terminate()
        try:
            _, err = proc.communicate()
        finally:
            with self._lock:
                self._procs.discard(proc)
        return proc.returncode, err

    # -- batch: several files at once ---------------------------------------

    def _step(self, n, name, phase):
        """Report that file n is now in `phase` (Analysiere, Konvertiere, …)."""
        with self._lock:
            self._active[n] = name
        if self._workers == 1:
            self.status(f"{phase} {n}/{self._total}", name)
        else:
            self._show_batch()

    def _show_batch(self):
        with self._lock:
            names = [self._active[k] for k in sorted(self._active)]
            done, total = self._done, self._total
        self.status(f"{self._verb} · {done}/{total} fertig",
                    ("gleichzeitig: " + ", ".join(names)) if names else "")

    def _batch(self, items, workers, verb, work):
        """Run work(n, item, log) for every item, up to `workers` at a time.
        With several workers each file's log lines come out as one block once
        it is done, so the log stays readable. Returns the results in item order
        (None where a file was not run or got stopped by cancel())."""
        total = len(items)
        workers = max(1, min(int(workers or 1), total or 1))
        self._workers, self._verb, self._total, self._done = workers, verb, total, 0
        self._active, self._claimed = {}, set()
        results = [None] * total
        order = iter(range(total))
        take = threading.Lock()

        def one(k):
            buf = []
            log = self.log if workers == 1 else buf.append
            try:
                results[k] = work(k + 1, items[k], log)
            except FileNotFoundError as e:
                log(f"   ✗ Fehler: {e} — ist FFmpeg installiert?")
                results[k] = False
            except Exception as e:
                log(f"   ✗ Fehler: {e}")
                results[k] = False
            finally:
                with self._lock:
                    for line in buf:
                        self.log(line)
                    self._active.pop(k + 1, None)
                    if results[k] is not None:
                        self._done += 1
                    done = self._done
                self.progress(done, total)
                if workers > 1:
                    self._show_batch()

        def runner():
            while not self.cancel_event.is_set():
                with take:
                    k = next(order, None)
                if k is None:
                    return
                one(k)

        if workers == 1:
            runner()
        else:
            threads = [threading.Thread(target=runner, daemon=True) for _ in range(workers)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        return results

    def _finish(self, ok, total, out_root, word, **extra):
        cancelled = self.cancel_event.is_set()
        if cancelled:
            self.log(f"Abgebrochen nach {ok}/{total}.")
        else:
            self.log(f"✔ Fertig: {ok}/{total} {word}. Ausgabe in {out_root}")
        self.cancel_event.clear()
        return {"ok": ok, "total": total, "out_root": str(out_root), "cancelled": cancelled,
                **extra}

    # -- conversion -----------------------------------------------------------

    def run(self, folder, files, target, opts, workers=1):
        """Convert `files` (paths below `folder`) to `target`, `workers` files at
        a time. Blocks until done or cancelled; returns {"ok", "total",
        "out_root", "cancelled"}."""
        folder = Path(folder)
        out_root = folder / f"{target}{OUTPUT_SUFFIX}"
        results = self._batch(files, workers, "Konvertiere",
                              lambda n, src, log: self._convert_one(
                                  n, src, folder, out_root, target, opts, log))
        return self._finish(sum(1 for r in results if r), len(files), out_root, "erfolgreich")

    def _convert_one(self, n, src, folder, out_root, target, opts, log):
        """One file of run(): True = converted, False = skipped/failed,
        None = stopped by cancel()."""
        rel = src.relative_to(folder)
        dst = out_root / rel.with_suffix(f".{target}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst = self._claim(dst)  # never overwrite: name, name01, name02, …
        self._step(n, src.name, "Analysiere")

        audio_mode = opts.get("audio_mode", "keep") if target in VIDEO_FORMATS else "keep"
        uses_audio = target not in IMAGE_FORMATS and audio_mode != "remove"
        norm_loud = opts["normalize"] and opts.get("norm_mode", "peak") == "loudness"
        probe = (self.probe_media(src)
                 if uses_audio and (audio_mode == "split" or norm_loud) else None)

        gain_db = None
        if opts["normalize"] and not norm_loud and uses_audio:
            max_vol = self.detect_max_volume(src)
            if self.cancel_event.is_set():
                return None
            if max_vol is None:
                log(f"   {src.name}: Pegel nicht lesbar, Normalisierung übersprungen")
            else:
                gain_db = round(opts["target_db"] - max_vol, 1)

        duration = None
        window = None          # (start, end) to keep, once silence is removed
        if (opts["trim"] or opts.get("silence")) and target in AUDIO_FORMATS:
            duration = self.detect_duration(src)
            if self.cancel_event.is_set():
                return None
            if duration is None:
                log(f"   {src.name}: Länge nicht lesbar, Kürzen/Stille übersprungen")
            elif opts["trim"] and duration - opts["trim_start"] - opts["trim_end"] <= 0:
                log(f"   ÜBERSPRUNGEN {rel}: Kürzen ({opts['trim_start']} s + "
                    f"{opts['trim_end']} s) lässt von {duration:.2f} s nichts übrig")
                return False
            elif opts.get("silence"):
                a = max(0.0, opts["trim_start"]) if opts["trim"] else 0.0
                b = duration - max(0.0, opts["trim_end"]) if opts["trim"] else duration
                window = self.detect_silence_window(src, (a, b), opts["silence_db"],
                                                    max(0.0, opts["silence_pad"]))
                if self.cancel_event.is_set():
                    return None
                if window is None:
                    log(f"   ÜBERSPRUNGEN {rel}: enthält nur Stille "
                        f"(unter {opts['silence_db']:g} dB)")
                    return False
                front, back = window[0] - a, b - window[1]
                sec = lambda v: f"{v:.2f} s".replace(".", ",")
                log(f"   Stille entfernt: {sec(front)} vorn, {sec(back)} hinten"
                    if front > 0.005 or back > 0.005
                    else "   keine Stille am Anfang/Ende gefunden")

        loudness = None
        if norm_loud and uses_audio:
            span = window or ((max(0.0, opts["trim_start"]),
                               duration - max(0.0, opts["trim_end"]))
                              if opts["trim"] and duration and target in AUDIO_FORMATS
                              else None)
            measured = self.measure_loudness(src, opts["target_lufs"], opts["target_tp"], span)
            if self.cancel_event.is_set():
                return None
            if measured is None:
                log(f"   {src.name}: Lautheit nicht messbar (Stille?), "
                    f"Normalisierung übersprungen")
            else:
                loudness = measured["filter"]
                de = lambda v: f"{v:.1f}".replace(".", ",")
                log(f"   Lautheit {de(measured['input_i'])} LUFS → "
                    f"{de(opts['target_lufs'])} LUFS")

        dims = None
        edge_sum = (opts["img_trim_l"] + opts["img_trim_r"]
                    + opts["img_trim_t"] + opts["img_trim_b"])
        if (target in IMAGE_FORMATS and opts["img_trim"] and edge_sum > 0
                and not opts["img_resize"]):
            dims = self.detect_dimensions(src)
            if self.cancel_event.is_set():
                return None
            if dims is None:
                log(f"   {src.name}: Größe nicht lesbar, beschneide ohne "
                    f"Zurückstrecken (Ergebnis wird etwas kleiner)")
            elif (opts["img_trim_l"] + opts["img_trim_r"] >= dims[0]
                  or opts["img_trim_t"] + opts["img_trim_b"] >= dims[1]):
                log(f"   ÜBERSPRUNGEN {rel}: Beschneiden entfernt das ganze "
                    f"{dims[0]}x{dims[1]}-Bild")
                return False

        has_alpha = False
        if target == "webm":
            has_alpha = self.detect_has_alpha(src)
            if self.cancel_event.is_set():
                return None

        self._step(n, src.name, "Konvertiere")
        log(f"→ {rel}")
        # ffmpeg on macOS Homebrew often lacks libwebp, so for webp we let
        # ffmpeg produce a lossless PNG (all trim/resize/alpha handling intact)
        # and encode the final webp with Pillow, which bundles its own encoder.
        webp_via_pillow = (target == "webp")
        ff_dst = dst.with_suffix(".png") if webp_via_pillow else dst
        ff_target = "png" if webp_via_pillow else target

        # AI background removal can't be done by ffmpeg: run rembg first and
        # feed the transparent cutout into the normal trim/resize/encode flow.
        ff_src = src
        temps = []
        ai_error = None
        try:
            if target in IMAGE_FORMATS and opts.get("img_upscale"):
                self._step(n, src.name, "Hochskalieren")
                mode = opts.get("img_upscale_mode", "Photo")
                log(f"   hochskalieren ×{opts.get('img_upscale_factor', '4')} "
                    f"({'Foto' if mode == 'Photo' else mode}) …")
                up_temp = dst.with_name(dst.stem + "__up.png")
                ai_error = self._upscale_image(ff_src, up_temp,
                                               opts.get("img_upscale_factor", "4"),
                                               opts.get("img_upscale_mode", "Photo"))
                temps.append(up_temp)
                if ai_error is None:
                    ff_src = up_temp
                    if dims is not None:  # trim-rescale target must follow the new size
                        dims = self.detect_dimensions(ff_src) or dims

            if ai_error is None and target in IMAGE_FORMATS and opts.get("img_bg_mode") == "ai":
                self._step(n, src.name, "KI-Freistellung")
                log("   Hintergrund mit KI entfernen …")
                ai_temp = dst.with_name(dst.stem + "__aicut.png")
                temps.append(ai_temp)
                ai_error = self._ai_cutout(ff_src, ai_temp, {
                    "erode": opts.get("img_ai_erode", 0),
                    "feather": opts.get("img_ai_feather", 0.0),
                    "matting": opts.get("img_ai_matting", False),
                    "mat_fg": opts.get("img_ai_fg", 240),
                    "mat_bg": opts.get("img_ai_bg", 10),
                    "mat_erode": opts.get("img_ai_mat_erode", 10),
                })
                if ai_error is None:
                    ff_src = ai_temp

            if ai_error is not None:
                rc, err = 1, ai_error
            else:
                self._step(n, src.name, "Konvertiere")
                rc, err = self._run_proc(
                    self.build_command(ff_src, ff_dst, ff_target, opts, gain_db,
                                       duration, dims, has_alpha, loudness, window,
                                       probe and probe["rate"]))

            if self.cancel_event.is_set():
                log(f"   gestoppt bei {rel} (diese Datei ist eventuell unvollständig)")
                return None
            if rc == 0 and webp_via_pillow:
                try:
                    from PIL import Image
                    im = Image.open(ff_dst)
                    im.save(dst, "WEBP", quality=max(1, min(100, opts["img_quality"])))
                    im.close()
                    try:
                        ff_dst.unlink()
                    except Exception:
                        pass
                except ImportError:
                    rc, err = 1, "Pillow fehlt — bitte den Installer erneut ausführen"
                except Exception as e:
                    rc, err = 1, f"WebP-Kodierung fehlgeschlagen: {e}"
            split_out = None
            if rc == 0 and audio_mode == "split":
                if not probe["audio"]:
                    log("   (keine Tonspur — nichts abzutrennen)")
                else:
                    # the audio stays as long as the video, so no trim/silence window here
                    fmt = opts.get("split_format", "mp3")
                    split_out = self._claim(dst.with_suffix(f".{fmt}"))
                    self._step(n, src.name, "Ton abtrennen")
                    arc, aerr = self._run_proc(
                        self.build_command(src, split_out, fmt, opts, gain_db,
                                           loudness=loudness, src_rate=probe["rate"]))
                    if self.cancel_event.is_set():
                        log(f"   gestoppt bei {rel} (der Ton ist eventuell unvollständig)")
                        return None
                    if arc != 0:
                        rc, err = arc, "Ton abtrennen: " + self._ffmpeg_error(aerr)
                        split_out = None
            if rc == 0:
                log(f"   ✓ {dst.relative_to(folder)}")
                if split_out:
                    log(f"   ✓ {split_out.relative_to(folder)}")
            else:
                log(f"   ✗ {rel}: {self._ffmpeg_error(err)}")
            return rc == 0
        finally:
            for temp in temps:
                try:
                    temp.unlink()
                except Exception:
                    pass

    def trim(self, folder, jobs, fast=False, workers=1):
        """Cut each (src, start, end) in `jobs` (paths below `folder`) and save it
        in the same format under '<folder>/trim - converted/'. Originals stay
        untouched, nothing gets overwritten. Returns like run(), plus a
        per-file "results" list."""
        folder = Path(folder)
        out_root = folder / TRIM_FOLDER
        results = self._batch(jobs, workers, "Trimme",
                              lambda n, job, log: self._trim_one(
                                  n, job, folder, out_root, fast, log))
        results = [r for r in results if r]
        return self._finish(sum(1 for r in results if r["ok"]), len(jobs), out_root,
                            "getrimmt", results=results)

    def _trim_one(self, n, job, folder, out_root, fast, log):
        src, start, end = job
        rel = src.relative_to(folder)
        dst = out_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst = self._claim(dst)
        self._step(n, src.name, "Trimme")
        log(f"→ {rel}   {fmt_time(start)} – {fmt_time(end)} (Länge {fmt_time(end - start)})")
        info = self.probe_media(src)
        has_alpha = (not fast and src.suffix.lower() == ".webm"
                     and self.detect_has_alpha(src))
        rc, err = self._run_proc(self.build_trim_command(src, dst, start, end, info, fast,
                                                         has_alpha))
        if self.cancel_event.is_set():
            log(f"   gestoppt bei {rel} (diese Datei ist eventuell unvollständig)")
            return None
        if rc == 0:
            out = str(dst.relative_to(folder))
            log(f"   ✓ {out}")
            return {"rel": str(rel), "ok": True, "out": out}
        msg = self._ffmpeg_error(err)
        log(f"   ✗ {rel}: {msg}")
        return {"rel": str(rel), "ok": False, "error": msg}

    # -- "Bilder verkleinern" -------------------------------------------------

    def shrink(self, folder, files, opts, replace=False, workers=1):
        """Make the images among `files` smaller (see image_shrink.py). The
        results go to '<folder>/verkleinert - converted/', or with replace=True
        in place of the originals, which are moved to the trash. Returns like
        run(), plus the sizes before/after and, for replace, the renamed files."""
        import image_shrink
        folder = Path(folder)
        out_root = folder if replace else folder / SHRINK_FOLDER
        settings = {"level": opts["shrink_level"], "fmt": opts["shrink_format"],
                    "max_edge": int(opts["shrink_max"]), "strip": opts["shrink_strip"]}
        totals = {"before": 0, "after": 0}
        moved = {}
        results = self._batch(files, workers, "Verkleinere",
                              lambda n, src, log: self._shrink_one(
                                  n, src, folder, out_root, settings, replace, log, totals, moved,
                                  image_shrink))
        ok = sum(1 for r in results if r)
        before, after = totals["before"], totals["after"]
        if before:
            self.log(f"   Gesamt: {fmt_size(before)} → {fmt_size(after)} "
                     f"({-100 * (1 - after / before):.0f} %)")
        return self._finish(ok, len(files), out_root, "verkleinert", before=before, after=after,
                            replaced=bool(replace),
                            moved={str(a): str(b) for a, b in moved.items()})

    def _shrink_one(self, n, src, folder, out_root, settings, replace, log, totals, moved,
                    image_shrink):
        rel = src.relative_to(folder)
        if media_kind(src.suffix) != "image":
            log(f"   ÜBERSPRUNGEN {rel}: kein Bild")
            return False
        self._step(n, src.name, "Verkleinere")
        stat = src.stat()
        result = image_shrink.shrink(src, **settings)
        if self.cancel_event.is_set():
            return None
        if result.data is None:
            # nothing smaller came out: the output folder still gets the image
            if not replace:
                dst = out_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, self._claim(dst))
            log(f"   = {rel}: {result.note}, Original übernommen")
            after = stat.st_size
        else:
            if replace:
                dst = src if result.ext == src.suffix.lower().lstrip(".") else \
                    self._claim(src.with_suffix(f".{result.ext}"))
                tmp = dst.with_name(dst.name + ".fc-tmp")
                tmp.write_bytes(result.data)
                try:
                    from send2trash import send2trash
                    send2trash(str(src))
                except Exception:
                    tmp.unlink(missing_ok=True)
                    raise
                tmp.replace(dst)
                os.utime(dst, (stat.st_atime, stat.st_mtime))   # keep the date
                with self._lock:
                    moved[src] = dst
            else:
                dst = self._claim(out_root / rel.with_suffix(f".{result.ext}"))
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(result.data)
            after = len(result.data)
            log(f"   ✓ {dst.relative_to(folder)}   {fmt_size(stat.st_size)} → {fmt_size(after)} "
                f"({-100 * (1 - after / stat.st_size):.0f} %) · {result.note}")
        with self._lock:
            totals["before"] += stat.st_size
            totals["after"] += after
        return True
