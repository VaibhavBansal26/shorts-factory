"""Real-world visuals for Mage scenes: stock footage (Pexels, free key) first, an AI-made still (OpenAI images) when no clip fits.

A scene may carry `shot: {search, image}`. `search` is a short stock-footage query ("night taxi city street"), `image` a prompt for a
generated still. `Plate` plays the result as a full-frame 1080x1920 background (clip decoded by ffmpeg, still given a slow push-in).
Nothing here is required: with no keys, or on any failure, the scene keeps its drawn background.
"""
import base64
import hashlib
import os
import subprocess
from pathlib import Path

import requests
from PIL import Image, ImageFilter

from .config import ROOT
from .ff import FFMPEG

W, H, FPS = 1080, 1920, 30
CACHE = ROOT / "assets" / "cache" / "mage"


def footage_available() -> bool:
    return bool(os.getenv("PEXELS_API_KEY") or os.getenv("PIXABAY_API_KEY"))


def images_available() -> bool:
    return True  # a keyless generator is the fallback


def _fetch(url: str, dest: Path) -> Path:
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(url, timeout=90, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(r.content)
        tmp.replace(dest)
    return dest


def footage(query: str, seconds: float, skip: set | None = None) -> tuple[Path, str] | None:
    """A portrait Pexels clip for `query` (cached). Returns (path, id) or None. `skip` holds ids already used in this reel."""
    skip = skip if skip is not None else set()
    if not query.strip():
        return None
    hit = _pexels(query, seconds, skip) if os.getenv("PEXELS_API_KEY") else None
    return hit or (_pixabay(query, seconds, skip) if os.getenv("PIXABAY_API_KEY") else None)


def _pixabay(query: str, seconds: float, skip: set):
    try:
        r = requests.get("https://pixabay.com/api/videos/", timeout=20,
                         params={"key": os.getenv("PIXABAY_API_KEY"), "q": query[:100], "per_page": 15, "safesearch": "true"})
        r.raise_for_status()
        hits = [h for h in r.json().get("hits", []) if f"px{h['id']}" not in skip]
        hits.sort(key=lambda h: (0 if h.get("duration", 0) >= seconds else 1, 0 if h["videos"].get("large", {}).get("height", 0) >= h["videos"].get("large", {}).get("width", 1) else 1))
        for h in hits:
            vs = h["videos"]  # medium (about 1080p) keeps downloads small; the largest size can be hundreds of MB
            v = (vs.get("medium") or {}).get("url") or (vs.get("small") or {}).get("url") or (vs.get("large") or {}).get("url")
            if v:
                return _fetch(v, CACHE / "clips" / f"px{h['id']}.mp4"), f"px{h['id']}"
    except Exception as e:
        print(f"  ! Pixabay footage '{query}' failed: {e}")
    return None


def _pexels(query: str, seconds: float, skip: set):
    key = os.getenv("PEXELS_API_KEY")
    try:
        r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": key}, timeout=20,
                         params={"query": query, "orientation": "portrait", "size": "medium", "per_page": 12})
        r.raise_for_status()
        vids = [v for v in r.json().get("videos", []) if str(v["id"]) not in skip]
        vids.sort(key=lambda v: (0 if v.get("duration", 0) >= seconds else 1))  # prefer clips long enough to not loop
        for v in vids:
            files = [f for f in v["video_files"] if f.get("file_type") == "video/mp4" and (f.get("height") or 0) >= (f.get("width") or 0)]
            if not files:
                continue
            f = min(files, key=lambda f: abs((f.get("height") or 0) - 1280))  # sharp enough for 1080x1920 without huge files
            return _fetch(f["link"], CACHE / "clips" / f"{v['id']}.mp4"), str(v["id"])
    except Exception as e:
        print(f"  ! stock footage '{query}' failed: {e}")
    return None


def ai_image(prompt: str) -> Path | None:
    """A generated portrait still (OpenAI images). Cached by prompt. None when no key or on failure."""
    key = os.getenv("OPENAI_API_KEY")
    if not prompt.strip():
        return None
    dest = CACHE / "ai" / (hashlib.sha1(prompt.encode()).hexdigest()[:16] + ".png")
    if dest.exists():
        return dest
    if not key:
        return _pollinations(prompt, dest)
    try:
        r = requests.post("https://api.openai.com/v1/images/generations", timeout=180,
                          headers={"Authorization": f"Bearer {key}"},
                          json={"model": "gpt-image-1", "prompt": prompt + ". Photorealistic, cinematic lighting, vertical, no text, no logos.",
                                "size": "1024x1536", "n": 1})
        r.raise_for_status()
        item = r.json()["data"][0]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if item.get("b64_json"):
            dest.write_bytes(base64.b64decode(item["b64_json"]))
        else:
            _fetch(item["url"], dest)
        return dest
    except Exception as e:
        print(f"  ! AI image failed: {e}")
        return None


def _pollinations(prompt: str, dest: Path) -> Path | None:
    """Free, keyless image generator (Flux). Its logo sits in the bottom corner, so the picture is made a little tall and cropped."""
    import urllib.parse
    url = ("https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt[:400] + ", photorealistic, cinematic lighting, no text")
           + "?width=1024&height=1600&nologo=true&model=flux&seed=" + str(int(hashlib.sha1(prompt.encode()).hexdigest()[:6], 16)))
    for attempt in range(5):
        try:
            r = requests.get(url, timeout=120)
            if r.status_code == 402:  # free tier: one picture every ~45 s per IP; wait it out
                import re
                import time
                m = re.search(r"[Rr]etry after (\d+)", r.text)
                wait = int(m.group(1)) + 2 if m else 47
                print(f"  free image generator is rate limited, waiting {wait}s")
                time.sleep(min(wait, 60))
                continue
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_suffix(".src")
                tmp.write_bytes(r.content)
                im = Image.open(tmp).convert("RGB")
                im.crop((0, 0, im.width, int(im.height * 0.93))).save(dest)  # drop the strip with the generator's logo
                tmp.unlink()
                return dest
        except Exception as e:
            print(f"  ! free image generator failed ({e})")
    return None


def _cover(img: Image.Image) -> Image.Image:
    s = max(W / img.width, H / img.height)
    img = img.resize((int(img.width * s) + 1, int(img.height * s) + 1), Image.LANCZOS)
    x, y = (img.width - W) // 2, (img.height - H) // 2
    return img.crop((x, y, x + W, y + H))


class Plate:
    """A full-frame background for one scene. `frame(local)` must be asked for times that mostly increase (the renderer does)."""

    def __init__(self, path: Path, kind: str, duration: float):
        self.kind, self.path, self.duration = kind, path, max(duration, 0.1)
        self.proc, self.n, self.last = None, -1, None
        self.still = None
        if kind == "image":
            self.still = _cover(Image.open(path).convert("RGB"))
        else:
            self._open()

    def _open(self):
        self.proc = subprocess.Popen(
            [FFMPEG, "-loglevel", "error", "-stream_loop", "-1", "-i", str(self.path), "-vf",
             f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def frame(self, local: float) -> Image.Image:
        if self.still is not None:  # slow push-in so a photo still feels alive
            z = 1.0 + 0.07 * min(max(local / self.duration, 0), 1)
            w, h = int(W / z), int(H / z)
            x, y = (W - w) // 2, (H - h) // 2
            return self.still.crop((x, y, x + w, y + h)).resize((W, H), Image.BILINEAR)
        want = int(local * FPS)
        while self.n < want and self.proc is not None:
            raw = self.proc.stdout.read(W * H * 3)
            if len(raw) < W * H * 3:  # ffmpeg ended: stop reading and hold the last picture
                self.close()
                break
            self.last, self.n = Image.frombytes("RGB", (W, H), raw), self.n + 1
        return self.last if self.last is not None else Image.new("RGB", (W, H), (10, 12, 20))

    def close(self):
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=3)
            except Exception:
                pass
            self.proc = None


def grade(img: Image.Image, dim: float) -> Image.Image:
    """Darken (dim 0 = untouched, 1 = nearly black) with a vignette, so diagram elements stay readable on top of real footage."""
    dim = min(max(dim, 0.0), 0.85)
    layer = Image.new("RGB", img.size, (6, 9, 18))
    out = Image.blend(img, layer, dim)
    if dim > 0.3:
        out = Image.blend(out, out.filter(ImageFilter.GaussianBlur(6)), min((dim - 0.3) * 1.2, 0.6))
    return out
