# ui_theme.py
# --------------------------------------------------------------------------
# ライト/ダークテーマ、角丸クリアボタン、角丸パネル、ツールチップなどの
# 共通UI部品。Tkinter標準の見た目に頼らず、必要な画像は実行時に生成する。
# --------------------------------------------------------------------------

import base64
import ctypes
import math
import os
import struct
import sys
import tkinter as tk
import tkinter.font as tkfont
import zlib
from tkinter import ttk

THEMES = ("light", "dark")
_current_theme = "light"
_listeners = []
_font_cache = {}
_style_roots = set()


def current() -> str:
    return _current_theme


def colors(theme: str = None) -> dict:
    name = theme or _current_theme
    if name == "dark":
        return {
            "bg": "#0d151d",
            "panel": "#17232e",
            "panel_border": "#2a3b4a",
            "panel_highlight": "#334756",
            "card_inner": "#1a2834",
            "list_bg": "#141f29",
            "text": "#e9f3fb",
            "text_strong": "#ffffff",
            "muted": "#91a6ba",
            "dim": "#63798e",
            "line": "#223140",
            "row_alt": "#1a2834",
            "row_hover": "#1b3742",
            "row_hover_border": "#2a6570",
            "row_selected": "#1b3a44",
            "table_head": "#7edbe6",
            "field_bg": "#1b2936",
            "field_border": "#31475a",
            "chip_bg": "#12353d",
            "chip_border": "#2b6f7a",
            "chip_text": "#8ef2f8",
            "btn_text": "#f3fbff",
            "btn_text_disabled": "#9fb2c2",
            "gold": "#ffd166",
            "unique_text": "#ffd166",
            "super_text": "#ff9b6a",
            "rare_text": "#ffffff",
            "accent": "#32d4e4",
            "status": "#7edbe6",
            "scroll_trough": "#141f29",
            "scroll_thumb": "#33475a",
            "tooltip_bg": "#16232e",
            "tooltip_border": "#3b5565",
            "tooltip_text": "#e9f3fb",
            "tree_bg": "#141f29",
            "tree_fg": "#e9f3fb",
            "tree_head_bg": "#1e2e3b",
            "tree_head_fg": "#7edbe6",
            "tree_sel_bg": "#1e3a44",
            "tree_sel_fg": "#ffffff",
            "entry_bg": "#1b2936",
            "entry_fg": "#e9f3fb",
            "button_ttk_bg": "#1b2b37",
            "button_ttk_fg": "#e9f3fb",
            "button_ttk_active": "#264252",
            "button_ttk_border": "#3d6c7a",
            "disabled_fg": "#63798e",
        }
    return {
        "bg": "#e1edf4",
        "panel": "#f3f9fd",
        "panel_border": "#c5d8e3",
        "panel_highlight": "#ffffff",
        "card_inner": "#eef6fb",
        "list_bg": "#f0f7fb",
        "text": "#102330",
        "text_strong": "#071721",
        "muted": "#5a7386",
        "dim": "#8096a6",
        "line": "#d4e2ea",
        "row_alt": "#e9f2f8",
        "row_hover": "#dcf0f8",
        "row_hover_border": "#9fdbe5",
        "row_selected": "#d6f1f6",
        "table_head": "#0d7f92",
        "field_bg": "#ffffff",
        "field_border": "#bfd5e0",
        "chip_bg": "#e2f5f8",
        "chip_border": "#9bd6e0",
        "chip_text": "#076c7e",
        "btn_text": "#0c1b24",
        "btn_text_disabled": "#6f8798",
        "gold": "#b37a00",
        "unique_text": "#9a6500",
        "super_text": "#c24c22",
        "rare_text": "#071721",
        "accent": "#0aa9bd",
        "status": "#0d7f92",
        "scroll_trough": "#f0f7fb",
        "scroll_thumb": "#b7d5de",
        "tooltip_bg": "#ffffff",
        "tooltip_border": "#a9cad6",
        "tooltip_text": "#102330",
        "tree_bg": "#f5fafd",
        "tree_fg": "#102330",
        "tree_head_bg": "#e5f0f6",
        "tree_head_fg": "#0d7f92",
        "tree_sel_bg": "#d6f1f6",
        "tree_sel_fg": "#071721",
        "entry_bg": "#ffffff",
        "entry_fg": "#102330",
        "button_ttk_bg": "#e6f6f9",
        "button_ttk_fg": "#0a4d59",
        "button_ttk_active": "#ceeef4",
        "button_ttk_border": "#86cfd9",
        "disabled_fg": "#7a909f",
    }


def subscribe(callback):
    if callback not in _listeners:
        _listeners.append(callback)


def unsubscribe(callback):
    try:
        _listeners.remove(callback)
    except ValueError:
        pass


def set_theme(name: str):
    global _current_theme
    if name not in THEMES:
        name = "light"
    if name == _current_theme:
        return
    _current_theme = name
    for cb in list(_listeners):
        try:
            cb()
        except Exception:
            pass


def toggle() -> str:
    set_theme("dark" if _current_theme == "light" else "light")
    return _current_theme


def _pick_family(root) -> str:
    try:
        fams = set(tkfont.families(root))
    except Exception:
        fams = set()
    try:
        import i18n
        lang = i18n.get_language()
    except Exception:
        lang = "ja"
    if lang == "en":
        candidates = ("Segoe UI", "Yu Gothic UI", "Meiryo UI", "Arial")
    else:
        candidates = ("Meiryo", "メイリオ", "Meiryo UI", "Yu Gothic UI", "Segoe UI", "Arial")
    for name in candidates:
        if name in fams:
            return name
    return "TkDefaultFont"


def fonts(root=None) -> dict:
    try:
        key = id(root.tk) if root is not None else "default"
    except Exception:
        key = "default"
    if key in _font_cache:
        return _font_cache[key]
    fam = _pick_family(root)
    f = {
        "base": tkfont.Font(root=root, family=fam, size=9),
        "bold": tkfont.Font(root=root, family=fam, size=9, weight="bold"),
        "small": tkfont.Font(root=root, family=fam, size=8),
        "small_bold": tkfont.Font(root=root, family=fam, size=8, weight="bold"),
        "tiny": tkfont.Font(root=root, family=fam, size=7),
        "tiny_bold": tkfont.Font(root=root, family=fam, size=7, weight="bold"),
        "button": tkfont.Font(root=root, family=fam, size=8, weight="normal"),
        "button_primary": tkfont.Font(root=root, family=fam, size=8, weight="bold"),
        "list": tkfont.Font(root=root, family=fam, size=8),
        "list_bold": tkfont.Font(root=root, family=fam, size=8, weight="bold"),
        "chip": tkfont.Font(root=root, family=fam, size=7, weight="bold"),
        "heading": tkfont.Font(root=root, family=fam, size=7, weight="bold"),
    }
    _font_cache[key] = f
    return f


# ── tiny PNG encoder (RGBA) ─────────────────────────────────────────────
def _png_bytes(width: int, height: int, rgba: bytearray) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )


def _photo_from_rgba(widget, width: int, height: int, rgba: bytearray) -> tk.PhotoImage:
    data = base64.b64encode(_png_bytes(width, height, rgba))
    return tk.PhotoImage(master=widget, data=data)


def _rounded_coverage(px: float, py: float, x0: float, y0: float, x1: float, y1: float, radius: float) -> float:
    """1px幅のアンチエイリアス用カバレッジ(0..1)。"""
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    hw = (x1 - x0) / 2.0
    hh = (y1 - y0) / 2.0
    dx = abs(px - cx) - (hw - radius)
    dy = abs(py - cy) - (hh - radius)
    ax = max(dx, 0.0)
    ay = max(dy, 0.0)
    d = math.hypot(ax, ay) + min(max(dx, dy), 0.0) - radius
    # inside: d < 0
    return max(0.0, min(1.0, 0.5 - d))


# ── ボタン画像素材（Backgroundsy Glossy buttons 素材から生成した半透明ガラスPNG） ──
# button_materials/<theme>/<key>.png を9スライスで任意サイズに描画する。
# 画像は実行時PNG生成ではなく同梱PNG素材を読み込む（PyInstallerでは _MEIPASS 配下）。
_BUTTON_MATERIAL_CACHE = {}
_BUTTON_RGBA_CACHE = {}
_BUTTON_MATERIAL_CAP_SRC = 26


def _resource_base_dir() -> str:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return meipass
    return os.path.dirname(os.path.abspath(__file__))


def _read_png_rgba(path: str):
    """PNG(RGBA8, 非インターレース)を読み込んで (w, h, bytes) を返す。"""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not PNG")
    pos = 8
    w = h = None
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        tag = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            w, h, bitdepth, colortype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", body)
        elif tag == b"IDAT":
            idat.extend(body)
        elif tag == b"IEND":
            break
    if not w or not h or bitdepth != 8 or colortype != 6 or interlace != 0:
        raise ValueError("unsupported PNG format")
    raw = zlib.decompress(bytes(idat))
    stride = w * 4
    out = bytearray(w * h * 4)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        ft = raw[p]
        p += 1
        row = bytearray(raw[p:p + stride])
        p += stride
        if ft == 1:
            for i in range(4, stride):
                row[i] = (row[i] + row[i - 4]) & 0xFF
        elif ft == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(stride):
                left = row[i - 4] if i >= 4 else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(stride):
                a = row[i - 4] if i >= 4 else 0
                b = prev[i]
                c = prev[i - 4] if i >= 4 else 0
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        elif ft != 0:
            raise ValueError("unsupported PNG filter")
        out[y * stride:(y + 1) * stride] = row
        prev = row
    return w, h, bytes(out)


def _load_button_material(theme: str, key: str):
    ck = (theme, key)
    if ck in _BUTTON_MATERIAL_CACHE:
        return _BUTTON_MATERIAL_CACHE[ck]
    path = os.path.join(_resource_base_dir(), "button_materials", theme, key + ".png")
    try:
        value = _read_png_rgba(path)
    except (OSError, ValueError, struct.error, zlib.error) as e:
        raise RuntimeError(
            f"ボタン素材の読み込みに失敗しました: {path} "
            f"(theme={theme}, key={key}): {type(e).__name__}: {e}"
        ) from e
    _BUTTON_MATERIAL_CACHE[ck] = value
    return value


def _material_button_rgba(theme: str, key: str, mat, out_w: int, out_h: int) -> bytes:
    """9スライス（角は縦横同比率、中央は横方向に伸縮）でボタン素材を目標サイズへ描画。"""
    ck = (theme, key, out_w, out_h)
    cached = _BUTTON_RGBA_CACHE.get(ck)
    if cached is not None:
        return cached
    sw, sh, src = mat
    src_mv = memoryview(src)
    cap_src = _BUTTON_MATERIAL_CAP_SRC
    cap_out = max(1, int(round(cap_src * out_h / sh)))
    cap_out = min(cap_out, out_w // 2)
    center_out_w = out_w - 2 * cap_out

    # x座標マップ: (x0, x1, tx)  ※x0/x1は元画像のピクセル番号
    xmap = []
    for x in range(out_w):
        if x < cap_out:
            sx = (x + 0.5) * (cap_src / cap_out) - 0.5
        elif x >= out_w - cap_out:
            sx = (sw - cap_src) + (x - (out_w - cap_out) + 0.5) * (cap_src / cap_out) - 0.5
        else:
            if center_out_w <= 0:
                sx = sw / 2.0
            else:
                sx = cap_src + (x - cap_out + 0.5) * ((sw - 2 * cap_src) / center_out_w) - 0.5
        if sx < 0:
            sx = 0.0
        elif sx > sw - 1:
            sx = sw - 1.0
        x0 = int(sx)
        x1 = min(x0 + 1, sw - 1)
        xmap.append((x0, x1, sx - x0))

    # y座標マップ
    ymap = []
    for y in range(out_h):
        sy = (y + 0.5) * (sh / out_h) - 0.5
        if sy < 0:
            sy = 0.0
        elif sy > sh - 1:
            sy = sh - 1.0
        y0 = int(sy)
        y1 = min(y0 + 1, sh - 1)
        ymap.append((y0, y1, sy - y0))

    out = bytearray(out_w * out_h * 4)
    for oy in range(out_h):
        y0, y1, ty = ymap[oy]
        wy0 = 1.0 - ty
        row_off = oy * out_w * 4
        base0 = y0 * sw * 4
        base1 = y1 * sw * 4
        for ox in range(out_w):
            x0, x1, tx = xmap[ox]
            wx0 = 1.0 - tx
            i00 = base0 + x0 * 4
            i10 = base0 + x1 * 4
            i01 = base1 + x0 * 4
            i11 = base1 + x1 * 4
            w00 = wx0 * wy0
            w10 = tx * wy0
            w01 = wx0 * ty
            w11 = tx * ty
            a = (src_mv[i00 + 3] * w00 + src_mv[i10 + 3] * w10
                 + src_mv[i01 + 3] * w01 + src_mv[i11 + 3] * w11)
            j = row_off + ox * 4
            if a <= 0.05:
                continue
            r = (src_mv[i00] * src_mv[i00 + 3] * w00 + src_mv[i10] * src_mv[i10 + 3] * w10
                 + src_mv[i01] * src_mv[i01 + 3] * w01 + src_mv[i11] * src_mv[i11 + 3] * w11) / a
            g = (src_mv[i00 + 1] * src_mv[i00 + 3] * w00 + src_mv[i10 + 1] * src_mv[i10 + 3] * w10
                 + src_mv[i01 + 1] * src_mv[i01 + 3] * w01 + src_mv[i11 + 1] * src_mv[i11 + 3] * w11) / a
            b = (src_mv[i00 + 2] * src_mv[i00 + 3] * w00 + src_mv[i10 + 2] * src_mv[i10 + 3] * w10
                 + src_mv[i01 + 2] * src_mv[i01 + 3] * w01 + src_mv[i11 + 2] * src_mv[i11 + 3] * w11) / a
            out[j] = int(max(0, min(255, r)))
            out[j + 1] = int(max(0, min(255, g)))
            out[j + 2] = int(max(0, min(255, b)))
            out[j + 3] = int(max(0, min(255, a)))
    result = bytes(out)
    _BUTTON_RGBA_CACHE[ck] = result
    return result


def make_button_photo(widget, width: int, height: int, state: str, primary: bool) -> tk.PhotoImage:
    theme = current()
    key = state
    if state != "disabled" and primary:
        key = f"primary_{state}"
    mat = _load_button_material(theme, key)
    rgba = _material_button_rgba(theme, key, mat, width, height)
    return _photo_from_rgba(widget, width, height, bytearray(rgba))


def _panel_pixel(x, y, width, height, radius, fr, fg, fb, br, bg_, bb, hr, hg, hb):
    cov = _rounded_coverage(x + 0.5, y + 0.5, 0.5, 0.5, width - 0.5, height - 0.5, radius)
    if cov <= 0:
        return 0, 0, 0, 0
    r, g, b = fr, fg, fb
    if y < 2:
        t = (1.0 - y / 2.0) * 0.35
        r = int(fr + (hr - fr) * t)
        g = int(fg + (hg - fg) * t)
        b = int(fb + (hb - fb) * t)
    inner = _rounded_coverage(x + 0.5, y + 0.5, 1.3, 1.3, width - 1.3, height - 1.3, max(1.0, radius - 1.3))
    border = max(0.0, cov - inner)
    if border > 0:
        t = min(1.0, border)
        r = int(r + (br - r) * t)
        g = int(g + (bg_ - g) * t)
        b = int(b + (bb - b) * t)
    return r, g, b, int(cov * 255)


def make_panel_photo(widget, width: int, height: int, radius: float, fill_hex: str, border_hex: str,
                     highlight_hex: str = None) -> tk.PhotoImage:
    def hexrgb(h):
        h = h.lstrip("#")
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)

    fr, fg, fb = hexrgb(fill_hex)
    br, bg_, bb = hexrgb(border_hex)
    hr, hg, hb = hexrgb(highlight_hex) if highlight_hex else (fr, fg, fb)
    out = bytearray(width * height * 4)
    stride = width * 4
    # 内部は単色で一括塗りし、枠・角・上端ハイライトの画素だけ精密計算する
    base_row = bytes((fr, fg, fb, 255)) * width
    corner = int(math.ceil(radius)) + 6
    for y in range(height):
        row_start = y * stride
        out[row_start:row_start + stride] = base_row
        if y < 2 or y >= height - 2:
            xs = range(width)
        elif (y < corner) or (y >= height - corner):
            xs = list(range(0, min(corner, width))) + list(range(max(corner, width - corner), width))
        else:
            xs = list(range(0, min(2, width))) + list(range(max(2, width - 2), width))
        for x in xs:
            r, g, b, a = _panel_pixel(x, y, width, height, radius, fr, fg, fb, br, bg_, bb, hr, hg, hb)
            i = row_start + x * 4
            out[i] = r
            out[i + 1] = g
            out[i + 2] = b
            out[i + 3] = a
    return _photo_from_rgba(widget, width, height, out)


# ── widgets ─────────────────────────────────────────────────────────────
def _crescent_polygon(cx, cy, R, r, dx, dy, seg=14):
    """2円の交差から三日月形（外円の外側部分＋内円の内側部分）の頂点列を作る。"""
    d = math.hypot(dx, dy)
    a = (R * R - r * r + d * d) / (2 * d)
    h = math.sqrt(max(0.0, R * R - a * a))
    ux, uy = dx / d, dy / d
    px, py = ux * a, uy * a
    i1 = (px - uy * h, py + ux * h)
    i2 = (px + uy * h, py - ux * h)
    two_pi = 2 * math.pi

    def norm(v):
        return v % two_pi

    def arc_angles(start, end, via):
        s = norm(start)
        e = norm(end)
        v = norm(via)
        d1 = (e - s) % two_pi
        if ((v - s) % two_pi) <= d1:
            return [s + d1 * i / seg for i in range(seg + 1)]
        d2 = two_pi - d1
        return [s - d2 * i / seg for i in range(seg + 1)]

    t1 = math.atan2(i1[1], i1[0])
    t2 = math.atan2(i2[1], i2[0])
    outer = [(cx + R * math.cos(t), cy + R * math.sin(t))
             for t in arc_angles(t1, t2, math.atan2(-dy, -dx))]
    f1 = math.atan2(i1[1] - dy, i1[0] - dx)
    f2 = math.atan2(i2[1] - dy, i2[0] - dx)
    inner = [(cx + dx + r * math.cos(t), cy + dy + r * math.sin(t))
             for t in arc_angles(f2, f1, math.atan2(-dy, -dx))]
    return outer + inner


def _draw_button_icon(cv, icon: str, cx: float, cy: float, fg: str):
    if icon == "sun":
        rr = 7.25
        cc = rr * 0.48
        cv.create_oval(cx - cc, cy - cc, cx + cc, cy + cc, fill=fg, outline="")
        for i in range(8):
            ang = i * math.pi / 4.0
            x1 = cx + math.cos(ang) * rr * 0.72
            y1 = cy + math.sin(ang) * rr * 0.72
            x2 = cx + math.cos(ang) * rr
            y2 = cy + math.sin(ang) * rr
            cv.create_line(x1, y1, x2, y2, fill=fg, width=1.75, capstyle="round")
    elif icon == "moon":
        pts = _crescent_polygon(cx + 0.6, cy + 0.4, 6.7, 6.7 * 0.86, 6.7 * 0.52, -6.7 * 0.26)
        flat = []
        for x, y in pts:
            flat.extend((x, y))
        cv.create_polygon(flat, fill=fg, outline="")


class GlassButton(tk.Canvas):
    """角丸・半透明クリア素材のボタン。幅は文字列の実測値に応じて自動調整。"""

    def __init__(self, parent, text: str, command=None, *, style: str = "normal",
                 height: int = None, padx: int = 11, min_width: int = 0,
                 surface: str = "panel", tooltip=None, font_key: str = None,
                 icon: str = None, **kwargs):
        self._text = text
        self._command = command
        self._style = style or "normal"
        self._height = height or 28
        self._padx = padx
        self._min_width = min_width
        self._surface = surface
        self._icon = icon
        self._state = "normal"
        self._hover = False
        self._pressed = False
        self._img = None
        self._img_key = None
        self._text_item = None
        self._cfg_after = None
        self._pending_width = None
        self._configured_once = False
        _font_key = font_key or ("button_primary" if self._style == "primary" else "button")
        # ボタン文字は太字にしない（small_bold/tiny_bold 指定のボタンも通常ウェイトへ）
        if _font_key == "small_bold":
            _font_key = "small"
        elif _font_key == "tiny_bold":
            _font_key = "tiny"
        self._font = fonts(parent)[_font_key]
        self._tooltip = None
        self._width = self._calc_width()
        c = colors()
        super().__init__(parent, width=self._width, height=self._height,
                         highlightthickness=0, bd=0, bg=c[self._surface], **kwargs)
        super().configure(cursor="hand2")
        self._bind_events()
        if tooltip:
            self._tooltip = Tooltip(self, tooltip)
        subscribe(self._on_theme)
        self._redraw()

    def _calc_width(self) -> int:
        return max(self._min_width, self._font.measure(self._text) + 2 * self._padx)

    def _bind_events(self):
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", self._on_configure)

    def _on_theme(self):
        try:
            c = colors()
            self.configure(bg=c[self._surface])
            self._img_key = None
            self._redraw()
        except tk.TclError:
            pass

    def _on_configure(self, e=None):
        if e is None or e.width == self._width:
            return
        self._pending_width = e.width
        if not self._configured_once:
            self._configured_once = True
            self._apply_pending_width()
            return
        # ウィンドウリサイズ中は毎回描画すると重いので、落ち着いてから1回だけ再描画する
        if self._cfg_after is not None:
            try:
                self.after_cancel(self._cfg_after)
            except tk.TclError:
                pass
        try:
            self._cfg_after = self.after(55, self._apply_pending_width)
        except tk.TclError:
            self._cfg_after = None

    def _apply_pending_width(self):
        self._cfg_after = None
        w = self._pending_width
        if w is None:
            return
        self._pending_width = None
        try:
            if w != self._width:
                self._width = max(w, self._calc_width())
                tk.Canvas.configure(self, width=self._width)
                self._img_key = None
                self._redraw()
        except tk.TclError:
            pass

    def _visual_state(self):
        if self._state == "disabled":
            return "disabled"
        if self._pressed:
            return "pressed"
        if self._hover:
            return "hover"
        return "normal"

    def _redraw(self):
        state = self._visual_state()
        key = (self._width, self._height, state, self._style == "primary", current())
        if key != self._img_key:
            self._img = make_button_photo(self, self._width, self._height, state, self._style == "primary")
            self._img_key = key
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._img)
        c = colors()
        fg = c["btn_text_disabled"] if self._state == "disabled" else c["btn_text"]
        if self._icon:
            _draw_button_icon(self, self._icon, self._width / 2.0, self._height / 2.0, fg)
            self._text_item = None
        else:
            self._text_item = self.create_text(
                self._width / 2.0, self._height / 2.0 + 0.5,
                text=self._text, fill=fg, font=self._font, anchor="center",
            )

    def _on_enter(self, _e=None):
        if self._state != "disabled":
            self._hover = True
            self._redraw()

    def _on_leave(self, _e=None):
        self._hover = False
        self._pressed = False
        self._redraw()

    def _on_press(self, _e=None):
        if self._state == "disabled":
            return
        self._pressed = True
        self._redraw()

    def _on_release(self, e=None):
        if self._state == "disabled":
            return
        was = self._pressed
        self._pressed = False
        self._redraw()
        if was and (e is None or self._inside(e.x, e.y)):
            self.invoke()

    def _inside(self, x, y):
        return 0 <= x <= self._width and 0 <= y <= self._height

    def invoke(self):
        if self._state != "disabled" and self._command is not None:
            self._command()

    def config(self, **kwargs):
        rewidth = False
        redraw = False
        if "text" in kwargs:
            self._text = kwargs.pop("text")
            rewidth = True
            redraw = True
        if "state" in kwargs:
            self._state = kwargs.pop("state")
            redraw = True
        if "icon" in kwargs:
            self._icon = kwargs.pop("icon")
            redraw = True
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "width" in kwargs:
            self._width = int(kwargs.pop("width"))
            super().config(width=self._width)
            redraw = True
        if "height" in kwargs:
            self._height = int(kwargs.pop("height"))
            super().config(height=self._height)
            redraw = True
        if kwargs:
            super().config(**kwargs)
        if rewidth:
            self._width = self._calc_width()
            super().config(width=self._width)
        if redraw:
            # 幅・高さ・状態・テーマが同じなら _redraw 側のキー判定で画像を再利用する
            self._redraw()

    configure = config

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        if key == "icon":
            return self._icon
        return super().cget(key)


class RoundedCard(tk.Frame):
    """角丸パネル。背景Canvasの上に body フレームを重ねる。"""

    def __init__(self, parent, *, padding: int = 7, radius: float = 8, **kwargs):
        self.pad = padding
        self.radius = radius
        self._img = None
        self._bg_item = None
        self._last_key = None
        self._cfg_after = None
        self._pending_size = None
        self._configured_once = False
        c = colors()
        super().__init__(parent, bg=c["bg"], highlightthickness=0, bd=0, **kwargs)
        self._bg_canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=c["bg"])
        self._bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=c["panel"])
        self.body.pack(fill="both", expand=True, padx=padding, pady=padding)
        self._bg_canvas.bind("<Configure>", self._on_configure)
        subscribe(self._on_theme)

    def _on_theme(self):
        try:
            c = colors()
            self.configure(bg=c["bg"])
            self._bg_canvas.configure(bg=c["bg"])
            self.body.configure(bg=c["panel"])
            self._last_key = None
            self._redraw()
        except tk.TclError:
            pass

    def _on_configure(self, e):
        self._pending_size = (e.width, e.height)
        if not self._configured_once:
            self._configured_once = True
            self._flush_configure()
            return
        # リサイズ中は角丸PNG生成が重いため、操作が落ち着いてから1回だけ再生成する
        if self._cfg_after is not None:
            try:
                self.after_cancel(self._cfg_after)
            except tk.TclError:
                pass
        try:
            self._cfg_after = self.after(60, self._flush_configure)
        except tk.TclError:
            self._cfg_after = None

    def _flush_configure(self):
        self._cfg_after = None
        size = self._pending_size
        if size is None:
            return
        self._pending_size = None
        try:
            self._redraw(size[0], size[1])
        except tk.TclError:
            pass

    def _redraw(self, w=None, h=None):
        try:
            cv = self._bg_canvas
            w = int(w if w is not None else cv.winfo_width())
            h = int(h if h is not None else cv.winfo_height())
            if w <= 1 or h <= 1:
                return
            key = (w, h, current(), self.radius)
            if key == self._last_key:
                return
            c = colors()
            img = make_panel_photo(cv, w, h, self.radius, c["panel"], c["panel_border"], c["panel_highlight"])
            self._img = img
            self._last_key = key
            if self._bg_item is None:
                self._bg_item = cv.create_image(0, 0, anchor="nw", image=img)
                cv.tag_lower(self._bg_item)
            else:
                cv.itemconfigure(self._bg_item, image=img)
                cv.tag_lower(self._bg_item)
        except tk.TclError:
            pass


class GroupCard(tk.Frame):
    """エリア見出しを枠線の左上に重ねる角丸カード(ttk.LabelFrameの代替)。

    見出しラベルの背景はウィンドウ背景(bg)に合わせ、枠線を切る形で重ねる。
    タイトル帯が全幅で飛び出す従来のLabelFrameと違い、枠内はpanel色で統一される。
    """

    def __init__(self, parent, title: str, *, padding: int = 7, radius: float = 8, **kwargs):
        self._title_text = title
        self.pad = padding
        self.radius = radius
        self._title_font = fonts(parent)["small_bold"]
        self._title_h = max(16, int(self._title_font.metrics("linespace")) + 2)
        self._inset = self._title_h // 2
        self._img = None
        self._bg_item = None
        self._last_key = None
        self._cfg_after = None
        self._pending_size = None
        self._configured_once = False
        c = colors()
        super().__init__(parent, bg=c["bg"], highlightthickness=0, bd=0, **kwargs)
        self._inner = tk.Frame(self, bg=c["bg"])
        self._inner.pack(fill="both", expand=True, pady=(self._inset, 0))
        self._bg_canvas = tk.Canvas(self._inner, highlightthickness=0, bd=0, bg=c["bg"])
        self._bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self._inner, bg=c["panel"])
        # 上余白は見出しラベルの下半分(枠内へのはみ出し分)+2pxを確保して本文と重ねない
        self.body.pack(fill="both", expand=True, padx=padding,
                       pady=(self._title_h - self._inset + 2, padding))
        self.title_label = tk.Label(
            self, text=title, bg=c["bg"], fg=c["table_head"], font=self._title_font,
            padx=4, pady=0, bd=0, highlightthickness=0, anchor="w",
        )
        self.title_label.place(x=14, y=0, height=self._title_h)
        self._bg_canvas.bind("<Configure>", self._on_configure)
        subscribe(self._on_theme)

    def _on_theme(self):
        try:
            c = colors()
            self.configure(bg=c["bg"])
            self._inner.configure(bg=c["bg"])
            self._bg_canvas.configure(bg=c["bg"])
            self.body.configure(bg=c["panel"])
            self.title_label.configure(bg=c["bg"], fg=c["table_head"])
            self._last_key = None
            self._redraw()
        except tk.TclError:
            pass

    def _on_configure(self, e):
        self._pending_size = (e.width, e.height)
        if not self._configured_once:
            self._configured_once = True
            self._flush_configure()
            return
        if self._cfg_after is not None:
            try:
                self.after_cancel(self._cfg_after)
            except tk.TclError:
                pass
        try:
            self._cfg_after = self.after(60, self._flush_configure)
        except tk.TclError:
            self._cfg_after = None

    def _flush_configure(self):
        self._cfg_after = None
        size = self._pending_size
        if size is None:
            return
        self._pending_size = None
        try:
            self._redraw(size[0], size[1])
        except tk.TclError:
            pass

    def _redraw(self, w=None, h=None):
        try:
            cv = self._bg_canvas
            w = int(w if w is not None else cv.winfo_width())
            h = int(h if h is not None else cv.winfo_height())
            if w <= 1 or h <= 1:
                return
            key = (w, h, current(), self.radius)
            if key == self._last_key:
                return
            c = colors()
            img = make_panel_photo(cv, w, h, self.radius, c["panel"], c["panel_border"], c["panel_highlight"])
            self._img = img
            self._last_key = key
            if self._bg_item is None:
                self._bg_item = cv.create_image(0, 0, anchor="nw", image=img)
                cv.tag_lower(self._bg_item)
            else:
                cv.itemconfigure(self._bg_item, image=img)
                cv.tag_lower(self._bg_item)
        except tk.TclError:
            pass


class FlatBadge(tk.Canvas):
    """押せない情報表示用の角丸フラットバッジ（反転チップ）。光沢・影なし。"""

    def __init__(self, parent, text: str = "", *, height: int = 21, radius: float = 3,
                 padx: int = 8, surface: str = "bg", font_key: str = "small_bold", **kwargs):
        self._text = text or "-"
        self._height = height
        self._radius = radius
        self._padx = padx
        self._surface = surface
        self._font = fonts(parent)[font_key]
        self._img = None
        self._img_key = None
        self._width = self._calc_width()
        c = colors()
        super().__init__(parent, width=self._width, height=self._height,
                         highlightthickness=0, bd=0, bg=c[self._surface], **kwargs)
        subscribe(self._on_theme)
        self._redraw()

    def _calc_width(self) -> int:
        return max(self._height, self._font.measure(self._text) + 2 * self._padx)

    def _palette(self):
        if current() == "dark":
            return "#b9ccd9", "#96abba", "#08202d"
        return "#476a80", "#3a5a6e", "#ffffff"

    def _on_theme(self):
        try:
            self.configure(bg=colors()[self._surface])
            self._img_key = None
            self._redraw()
        except tk.TclError:
            pass

    def set_text(self, text: str):
        self._text = text or "-"
        w = self._calc_width()
        if w != self._width:
            self._width = w
            tk.Canvas.configure(self, width=w)
            self._img_key = None
        self._redraw()

    def _redraw(self):
        try:
            fill, border, fg = self._palette()
            key = (self._width, self._height, current())
            if key != self._img_key:
                self._img = make_panel_photo(self, self._width, self._height, self._radius,
                                             fill, border, fill)
                self._img_key = key
            self.delete("all")
            self.create_image(0, 0, anchor="nw", image=self._img)
            self.create_text(self._width / 2.0, self._height / 2.0 + 0.5,
                             text=self._text, fill=fg, font=self._font, anchor="center")
        except tk.TclError:
            pass


class ThemedFrame(tk.Frame):
    def __init__(self, parent, *, bg_key: str = "panel", **kwargs):
        self._bg_key = bg_key
        c = colors()
        super().__init__(parent, bg=c[bg_key], **kwargs)
        subscribe(self._on_theme)

    def _on_theme(self):
        try:
            self.configure(bg=colors()[self._bg_key])
        except tk.TclError:
            pass


class ThemedLabel(tk.Label):
    def __init__(self, parent, *, fg_key: str = "text", bg_key: str = "panel", **kwargs):
        self._fg_key = fg_key
        self._bg_key = bg_key
        c = colors()
        super().__init__(parent, bg=c[bg_key], fg=c[fg_key], **kwargs)
        subscribe(self._on_theme)

    def _on_theme(self):
        try:
            c = colors()
            self.configure(bg=c[self._bg_key], fg=c[self._fg_key])
        except tk.TclError:
            pass


class Tooltip:
    """ホバーで表示するテーマ対応ツールチップ。"""

    def __init__(self, widget, text, delay: int = 400):
        self.widget = widget
        self.text = text
        self.delay = delay
        self._after_id = None
        self._win = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<FocusIn>", self._schedule, add="+")
        widget.bind("<FocusOut>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _schedule(self, _e=None):
        self._cancel()
        try:
            self._after_id = self.widget.after(self.delay, self._show)
        except tk.TclError:
            pass

    def _cancel(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self):
        self._after_id = None
        try:
            txt = self.text() if callable(self.text) else self.text
            if not txt or not self.widget.winfo_exists():
                return
            self._hide()
            c = colors()
            win = tk.Toplevel(self.widget)
            win.withdraw()
            win.overrideredirect(True)
            try:
                win.attributes("-topmost", True)
            except tk.TclError:
                pass
            frame = tk.Frame(win, bg=c["tooltip_bg"], highlightthickness=1,
                             highlightbackground=c["tooltip_border"], highlightcolor=c["tooltip_border"])
            frame.pack()
            lbl = tk.Label(frame, text=txt, bg=c["tooltip_bg"], fg=c["tooltip_text"],
                           font=fonts(self.widget)["small"], justify="left", wraplength=280, padx=7, pady=4)
            lbl.pack()
            win.update_idletasks()
            w, h = win.winfo_reqwidth(), win.winfo_reqheight()
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            wx = self.widget.winfo_rootx()
            wy = self.widget.winfo_rooty()
            ww = self.widget.winfo_width()
            # カーソルと重ならないよう、常に対象ウィジェットの上側へ表示する
            x = wx + (ww - w) // 2
            y = wy - h - 6
            if x < 6:
                x = 6
            elif x + w > sw - 6:
                x = sw - w - 6
            if y < 0:
                y = 0
            win.geometry(f"+{int(x)}+{int(y)}")
            win.deiconify()
            self._win = win
        except tk.TclError:
            self._win = None

    def _hide(self, _e=None):
        self._cancel()
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None


def apply_ttk_style(root=None):
    """既存のttkウィジェット(DC設定画面・コンボボックス等)をテーマ配色へ揃える。"""
    try:
        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        c = colors()
        f = fonts(root)
        style.configure(".", background=c["bg"], foreground=c["text"], font=f["base"])
        style.configure("TFrame", background=c["bg"])
        style.configure("Panel.TFrame", background=c["panel"])
        style.configure("Card.TFrame", background=c["card_inner"])
        style.configure("TLabel", background=c["bg"], foreground=c["text"], font=f["base"])
        style.configure("Panel.TLabel", background=c["panel"], foreground=c["text"], font=f["base"])
        style.configure("Muted.TLabel", background=c["bg"], foreground=c["muted"], font=f["small"])
        style.configure("PanelMuted.TLabel", background=c["panel"], foreground=c["muted"], font=f["small"])
        style.configure("TLabelframe", background=c["panel"], foreground=c["text"],
                        bordercolor=c["panel_border"], lightcolor=c["panel"], darkcolor=c["panel"],
                        relief="solid", borderwidth=1, padding=6)
        style.configure("TLabelframe.Label", background=c["panel"], foreground=c["table_head"], font=f["small_bold"])
        style.configure("TButton", background=c["button_ttk_bg"], foreground=c["button_ttk_fg"],
                        bordercolor=c["button_ttk_border"], lightcolor=c["button_ttk_bg"],
                        darkcolor=c["button_ttk_bg"], focuscolor=c["accent"],
                        relief="solid", borderwidth=1, padding=(8, 4), font=f["small"])
        style.map("TButton",
                  background=[("pressed", c["button_ttk_active"]), ("active", c["button_ttk_active"])],
                  foreground=[("disabled", c["disabled_fg"])])
        style.configure("TCombobox", fieldbackground=c["field_bg"], background=c["field_bg"],
                        foreground=c["text"], arrowcolor=c["table_head"],
                        bordercolor=c["field_border"], lightcolor=c["field_bg"], darkcolor=c["field_bg"],
                        padding=(6, 3))
        style.map("TCombobox",
                  fieldbackground=[("readonly", c["field_bg"]), ("disabled", c["panel"])],
                  foreground=[("readonly", c["text"]), ("disabled", c["dim"])],
                  selectbackground=[("readonly", c["field_bg"])],
                  selectforeground=[("readonly", c["text"])],
                  arrowcolor=[("disabled", c["dim"])])
        style.configure("TEntry", fieldbackground=c["field_bg"], foreground=c["text"],
                        insertcolor=c["text"], bordercolor=c["field_border"],
                        lightcolor=c["field_bg"], darkcolor=c["field_bg"], padding=(6, 4))
        style.configure("TCheckbutton", background=c["panel"], foreground=c["text"], font=f["base"])
        style.map("TCheckbutton", background=[("active", c["panel"])], foreground=[("disabled", c["dim"])])
        style.configure("Treeview", background=c["tree_bg"], fieldbackground=c["tree_bg"],
                        foreground=c["tree_fg"], bordercolor=c["panel_border"], rowheight=24, font=f["base"])
        style.map("Treeview", background=[("selected", c["tree_sel_bg"])], foreground=[("selected", c["tree_sel_fg"])])
        style.configure("Treeview.Heading", background=c["tree_head_bg"], foreground=c["tree_head_fg"],
                        relief="flat", font=f["small_bold"], padding=(6, 4))
        style.map("Treeview.Heading", background=[("active", c["tree_head_bg"])])
        style.configure("TScrollbar", background=c["scroll_thumb"], troughcolor=c["scroll_trough"],
                        bordercolor=c["scroll_trough"], arrowcolor=c["table_head"],
                        darkcolor=c["scroll_thumb"], lightcolor=c["scroll_thumb"])
        style.map("TScrollbar", background=[("active", c["table_head"])])
        style.configure("TPanedwindow", background=c["bg"])
        try:
            style.configure("Horizontal.TProgressbar", background=c["accent"], troughcolor=c["field_bg"],
                            bordercolor=c["field_border"], lightcolor=c["accent"], darkcolor=c["accent"],
                            thickness=8)
        except Exception:
            pass
        for key in ("*TCombobox*Listbox.background", "*TCombobox*Listbox.foreground",
                    "*TCombobox*Listbox.selectBackground", "*TCombobox*Listbox.selectForeground",
                    "*Listbox.background", "*Listbox.foreground",
                    "*Listbox.selectBackground", "*Listbox.selectForeground"):
            try:
                root.option_clear(key) if hasattr(root, "option_clear") else None
            except Exception:
                pass
        try:
            root.option_add("*TCombobox*Listbox.background", c["field_bg"])
            root.option_add("*TCombobox*Listbox.foreground", c["text"])
            root.option_add("*TCombobox*Listbox.selectBackground", c["tree_sel_bg"])
            root.option_add("*TCombobox*Listbox.selectForeground", c["tree_sel_fg"])
            root.option_add("*Listbox.background", c["field_bg"])
            root.option_add("*Listbox.foreground", c["text"])
            root.option_add("*Listbox.selectBackground", c["tree_sel_bg"])
            root.option_add("*Listbox.selectForeground", c["tree_sel_fg"])
        except Exception:
            pass
    except Exception:
        pass


def apply_root_theme(root):
    try:
        root.configure(bg=colors()["bg"])
    except tk.TclError:
        pass
    apply_ttk_style(root)
