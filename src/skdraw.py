"""Smooth drawing for Mage: a Skia canvas with the same calls the scenes already make on a Pillow ImageDraw (line, ellipse,
rounded_rectangle, polygon, arc, text...), so shapes get anti-aliased edges, plus soft glows, shadows and Lucide icons.

Optional: if skia-python is not installed, `available()` is False and Mage keeps drawing with Pillow exactly as before."""
from pathlib import Path

from PIL import Image

from .config import CODE

try:
    import numpy as np
    import skia
except Exception:  # not installed on this machine: callers fall back to Pillow
    skia = None

ICON_DIR = CODE / "assets" / "icons" / "lucide"


def available() -> bool:
    return skia is not None


def icon_exists(name: str) -> bool:
    return (ICON_DIR / f"{name}.svg").exists()


_NAMED = {"white": (255, 255, 255), "black": (0, 0, 0)}


def _rgba(c, default=None):
    if c is None:
        return default
    if isinstance(c, str):
        if c.startswith("#") and len(c) == 7:
            return (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16), 255)
        c = _NAMED.get(c.lower(), (255, 255, 255))
    if isinstance(c, int):
        return (c, c, c, 255)
    c = tuple(int(v) for v in c)
    return c + (255,) if len(c) == 3 else c


def _flat(xy):
    """Pillow accepts [(x, y), ...] or a flat (x0, y0, x1, y1, ...); return a list of floats."""
    out = []
    for v in xy:
        if isinstance(v, (tuple, list)):
            out.extend(float(q) for q in v)
        else:
            out.append(float(v))
    return out


class SkDraw:
    _typefaces: dict = {}
    _fonts: dict = {}
    _svgs: dict = {}

    def __init__(self, base: Image.Image):
        self.w, self.h = base.size
        info = skia.ImageInfo.Make(self.w, self.h, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType)
        self.surface = skia.Surface.MakeRaster(info)
        self.canvas = self.surface.getCanvas()
        arr = np.ascontiguousarray(np.asarray(base.convert("RGBA")))
        img = skia.Image.fromarray(arr, colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kUnpremul_AlphaType)
        self.canvas.drawImage(img, 0, 0)

    # ------------------------------------------------------------------ output
    def to_pil(self) -> Image.Image:
        snap = self.surface.makeImageSnapshot()
        arr = snap.toarray(colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kUnpremul_AlphaType)
        return Image.fromarray(np.ascontiguousarray(arr[:, :, :3]), "RGB")

    # ------------------------------------------------------------------ paints
    def _paint(self, color, stroke=False, width=1.0, cap=None, join=None):
        r, g, b, a = color
        p = skia.Paint(AntiAlias=True, Color=skia.Color(r, g, b, a))
        if stroke:
            p.setStyle(skia.Paint.kStroke_Style)
            p.setStrokeWidth(float(width))
            if cap:
                p.setStrokeCap(cap)
            if join:
                p.setStrokeJoin(join)
        return p

    # ------------------------------------------------------------------ shapes (Pillow-compatible)
    def line(self, xy, fill=None, width=1, joint=None):
        pts = _flat(xy)
        col = _rgba(fill, (255, 255, 255, 255))
        path = skia.Path()
        path.moveTo(pts[0], pts[1])
        for i in range(2, len(pts) - 1, 2):
            path.lineTo(pts[i], pts[i + 1])
        rnd = width >= 3
        self.canvas.drawPath(path, self._paint(col, True, width, skia.Paint.kRound_Cap if rnd else skia.Paint.kButt_Cap,
                                               skia.Paint.kRound_Join if (joint == "curve" or rnd) else skia.Paint.kMiter_Join))

    def _box(self, xy, fill, inset=0.0):
        x0, y0, x1, y1 = _flat(xy)
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        grow = 1.0 if fill else 0.0  # Pillow's boxes include their last pixel
        return skia.Rect.MakeLTRB(x0 + inset, y0 + inset, x1 + grow - inset, y1 + grow - inset)

    def rectangle(self, xy, fill=None, outline=None, width=1):
        f, o = _rgba(fill), _rgba(outline)
        if f:
            self.canvas.drawRect(self._box(xy, True), self._paint(f))
        if o:
            self.canvas.drawRect(self._box(xy, False, width / 2), self._paint(o, True, width))

    def rounded_rectangle(self, xy, radius=0, fill=None, outline=None, width=1):
        f, o = _rgba(fill), _rgba(outline)
        radius = float(radius)
        if f:
            r = self._box(xy, True)
            self.canvas.drawRoundRect(r, radius, radius, self._paint(f))
        if o:
            r = self._box(xy, False, width / 2)
            rr = max(0.0, radius - width / 2)
            self.canvas.drawRoundRect(r, rr, rr, self._paint(o, True, width))

    def ellipse(self, xy, fill=None, outline=None, width=1):
        f, o = _rgba(fill), _rgba(outline)
        if f:
            self.canvas.drawOval(self._box(xy, True), self._paint(f))
        if o:
            self.canvas.drawOval(self._box(xy, False, width / 2), self._paint(o, True, width))

    def polygon(self, xy, fill=None, outline=None, width=1):
        pts = _flat(xy)
        path = skia.Path()
        path.moveTo(pts[0], pts[1])
        for i in range(2, len(pts) - 1, 2):
            path.lineTo(pts[i], pts[i + 1])
        path.close()
        f, o = _rgba(fill), _rgba(outline)
        if f:
            self.canvas.drawPath(path, self._paint(f))
        if o:
            self.canvas.drawPath(path, self._paint(o, True, width, None, skia.Paint.kRound_Join))

    def _sweep(self, start, end):
        raw = end - start
        if raw < 0:
            raw += 360
        return min(raw, 360)

    def arc(self, xy, start, end, fill=None, width=1):
        col = _rgba(fill, (255, 255, 255, 255))
        sweep = self._sweep(start, end)
        if sweep <= 0:
            return
        self.canvas.drawArc(self._box(xy, False, width / 2), start, sweep, False, self._paint(col, True, width, skia.Paint.kButt_Cap))

    def pieslice(self, xy, start, end, fill=None, outline=None, width=1):
        f, o = _rgba(fill), _rgba(outline)
        sweep = self._sweep(start, end)
        if f:
            self.canvas.drawArc(self._box(xy, True), start, sweep, True, self._paint(f))
        if o:
            self.canvas.drawArc(self._box(xy, False, width / 2), start, sweep, True, self._paint(o, True, width))

    # ------------------------------------------------------------------ text
    def _sk_font(self, pil_font):
        path, size = getattr(pil_font, "path", None), float(getattr(pil_font, "size", 20))
        key = (path, size)
        if key not in self._fonts:
            tf = None
            if path:
                if path not in self._typefaces:
                    self._typefaces[path] = skia.Typeface.MakeFromFile(str(path))
                tf = self._typefaces[path]
            f = skia.Font(tf or skia.Typeface.MakeDefault(), size)
            f.setEdging(skia.Font.Edging.kAntiAlias)
            f.setSubpixel(True)
            f.setHinting(skia.FontHinting.kNone)
            self._fonts[key] = f
        return self._fonts[key]

    def textlength(self, text, font=None, **_):
        return float(font.getlength(text)) if font is not None else 0.0

    def text(self, xy, text, font=None, fill=None, anchor="la", stroke_width=0, stroke_fill=None, **_):
        if not text:
            return
        sk = self._sk_font(font)
        x, y = float(xy[0]), float(xy[1])
        width = float(font.getlength(text)) if font is not None else sk.measureText(text)
        h = (anchor or "la")[0]
        v = (anchor or "la")[1] if len(anchor or "la") > 1 else "a"
        m = sk.getMetrics()
        asc, desc = -m.fAscent, m.fDescent
        x -= {"l": 0.0, "m": width / 2, "r": width}.get(h, 0.0)
        base = {"a": asc, "t": asc, "m": (asc - desc) / 2, "s": 0.0, "b": -desc, "d": -desc}.get(v, asc)
        y += base
        col = _rgba(fill, (255, 255, 255, 255))
        if stroke_width:
            sc = _rgba(stroke_fill, (0, 0, 0, 255))
            self.canvas.drawString(text, x, y, sk, self._paint(sc, True, stroke_width * 2, None, skia.Paint.kRound_Join))
        self.canvas.drawString(text, x, y, sk, self._paint(col))

    # ------------------------------------------------------------------ extras
    def paste(self, pil_rgba: Image.Image, xy):
        arr = np.ascontiguousarray(np.asarray(pil_rgba.convert("RGBA")))
        img = skia.Image.fromarray(arr, colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kUnpremul_AlphaType)
        self.canvas.drawImage(img, float(xy[0]), float(xy[1]))

    def glow(self, cx, cy, radius, color, alpha=0.5):
        r, g, b, _ = _rgba(color)
        shader = skia.GradientShader.MakeRadial(
            (cx, cy), radius, [skia.Color(r, g, b, int(255 * alpha)), skia.Color(r, g, b, 0)], [0.0, 1.0])
        p = skia.Paint(AntiAlias=True)
        p.setShader(shader)
        self.canvas.drawCircle(cx, cy, radius, p)

    def shadow(self, xy, radius=0, blur=14, dy=8, color=(0, 0, 0, 150)):
        r = self._box(xy, True).makeOffset(0, dy)
        p = self._paint(_rgba(color))
        p.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, blur / 2))
        self.canvas.drawRoundRect(r, float(radius), float(radius), p)

    def icon(self, name, cx, cy, size, color, stroke=2.0):
        """A Lucide icon centred on (cx, cy), `size` px square, drawn in `color`. Returns False if it can't be drawn."""
        path = ICON_DIR / f"{name}.svg"
        if not path.exists():
            return False
        r, g, b, _ = _rgba(color)
        key = (name, (r, g, b), round(stroke, 2))
        if key not in self._svgs:
            svg = path.read_text(encoding="utf-8").replace("currentColor", f"#{r:02x}{g:02x}{b:02x}")
            svg = svg.replace('stroke-width="2"', f'stroke-width="{stroke}"')
            dom = skia.SVGDOM.MakeFromStream(skia.MemoryStream(svg.encode("utf-8")))
            if dom is None:
                return False
            dom.setContainerSize(skia.Size(24, 24))
            self._svgs[key] = dom
        self.canvas.save()
        self.canvas.translate(cx - size / 2, cy - size / 2)
        self.canvas.scale(size / 24.0, size / 24.0)
        self._svgs[key].render(self.canvas)
        self.canvas.restore()
        return True
