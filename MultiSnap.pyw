"""
MultiSnap - Coklu Ekran Goruntusu Araci (Windows 11, Cift Monitor, Per-Monitor DPI Aware)
Ozellikler:
  - Windows 11 Fluent Dark arayuz (DWM dark titlebar, 2x AA yuvarlatilmis kontroller,
    ozel ince koyu scrollbar, Galeri & Ayarlar kontrol merkezi)
  - Ozellestirilebilir global kisayollar (varsayilan: Win + Shift + F, yedek: Ctrl + Alt + F)
  - Cift monitor & Per-Monitor DPI Aware V2 piksel-hassas secim ekrani + kapsul HUD
  - Tek oturumda coklu bolge secimi ve 01.png, 02.png... sirali kayit
  - Tek Ctrl+V ile otomatik coklu yapistirma (SendInput, 64-bit uyumlu 40-byte INPUT)
  - Windows ile otomatik baslatma destegi (--hidden argumani ile sessiz acilis)
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import atexit
import tempfile
import threading
import time
import traceback
import urllib.parse
import webbrowser
import webmail
from vault import MIN_PASSWORD_LEN, GlassFolderCard, VaultManager

# ---------------------------------------------------------------------------
# 1. Per-Monitor DPI Awareness V2 (GUI veya mss baslamadan once ayarlanmali)
# ---------------------------------------------------------------------------
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shcore = ctypes.windll.shcore


def set_dpi_awareness() -> None:
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
            return
    except Exception:
        pass
    try:
        if shcore.SetProcessDpiAwareness(2) == 0:  # PROCESS_PER_MONITOR_DPI_AWARE
            return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


set_dpi_awareness()


def set_app_user_model_id() -> None:
    """Windows 11 gorev cubugunda Python ikonu yerine MultiSnap ikonunun gorunmesi icin benzersiz AppID atar."""
    try:
        shell32 = ctypes.windll.shell32
        shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
        shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.HRESULT
        shell32.SetCurrentProcessExplicitAppUserModelID("MultiSnap.Desktop.App")
    except Exception:
        pass


set_app_user_model_id()

import mss  # noqa: E402
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageTk  # noqa: E402
from tkinter import font as tkfont
import tkinter as tk  # noqa: E402
from tkinter import filedialog, messagebox  # noqa: E402

# ---------------------------------------------------------------------------
# Sabitler & Fluent Dark Renk Sistemi (Overlay.png ile birebir uyumlu)
# ---------------------------------------------------------------------------
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent
    RESOURCE_DIR = BASE_DIR

OUTPUT_ROOT = BASE_DIR / "Ekran Görüntüleri"
CONFIG_PATH = BASE_DIR / "config.json"
ASSETS_DIR = RESOURCE_DIR / "assets"
ICONS_DIR = ASSETS_DIR / "icons"
ICON_ICO_PATH = ICONS_DIR / "MultiSnap-Tile.ico"
ICON_TRAY_ICO_PATH = ICONS_DIR / "MultiSnap.ico"
ICON_TRAY_PNGS = [
    ICONS_DIR / "MultiSnap-64.png",
    ICONS_DIR / "MultiSnap-32.png",
    ICONS_DIR / "MultiSnap-Tile-64.png",
    ICONS_DIR / "MultiSnap-Tile-32.png",
]
ICON_TILE_32_PATH = ICONS_DIR / "MultiSnap-Tile-32.png"
ICON_TILE_64_PATH = ICONS_DIR / "MultiSnap-Tile-64.png"
ICON_TILE_PNGS = [
    ICONS_DIR / "MultiSnap-Tile-256.png",
    ICONS_DIR / "MultiSnap-Tile-64.png",
    ICONS_DIR / "MultiSnap-Tile-32.png",
    ICONS_DIR / "MultiSnap-Tile-16.png",
]
LOG_PATH = Path(tempfile.gettempdir()) / "multisnap.log"

MUTEX_NAME = "Local\\MultiSnap_Mutex_v1"
SHOW_UI_EVENT_NAME = "Local\\MultiSnap_ShowUI_Event_v1"
ERROR_ALREADY_EXISTS = 183

# Win32 Hotkey / Mesaj sabitleri
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_SETICON = 0x0080
WM_APP_SHOW_UI = 0x8001
WM_APP_CAPTURE = 0x8002
WM_APP_QUIT = 0x8003
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010

HOTKEY_ID_PRIMARY = 101
HOTKEY_ID_BACKUP = 102

# Win32 Pencere sabitleri
HWND_TOPMOST = -1
SWP_SHOWWINDOW = 0x0040
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

# Win32 Clipboard sabitleri
CF_DIB = 8
CF_HDROP = 15
GMEM_MOVEABLE = 0x0002
GMEM_ZEROINIT = 0x0040
GHND = GMEM_MOVEABLE | GMEM_ZEROINIT

# Win32 Klavye sabitleri
VK_CONTROL = 0x11
VK_V = 0x56
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

MIN_SELECTION_PX = 6

# Fluent Dark Tema Paleti
C_BG = "#0E1118"           # Ana derin lacivert zemin
C_SIDEBAR = "#131821"      # Sol navigasyon ve ust baslik
C_PANEL = "#151B25"        # Alt panel / galeri yuzeyi
C_CARD = "#1E2633"         # Kart yuzeyi
C_CARD_HOVER = "#293649"   # Hover yuzeyi
C_KEYCAP = "#222D3D"       # Klavye tus rozeti zemini
C_BORDER = "#303B4D"       # 1px ince kenarlik
C_BORDER_HI = "#56718E"    # Vurgulu kenarlik
C_TEXT = "#F4F7FB"         # Ana metin
C_MUTED = "#B9C6D8"        # Ikincil metin
C_DIM = "#99AAC0"          # Yardimci metin
C_CYAN = "#59D6F6"         # Secim / aktif gosterge
C_CYAN_BG = "#153546"      # Yumusak cyan dolgu
C_BLUE_BTN = "#1666B9"     # Aksiyon mavi buton
C_BLUE_HOVER = "#2075C9"   # Aksiyon mavi hover
C_GREEN = "#51E5AF"        # Yakalama / canli rozet
C_GREEN_BTN = "#48E0AC"    # Birincil cekim butonu
C_GREEN_HOVER = "#70EFBE"  # Birincil cekim hover
C_GREEN_BG = "#143B33"     # Yumusak yesil dolgu
C_RED = "#F43F5E"          # Tehlikeli islem metni
C_RED_BG = "#321E29"       # Yumusak kirmizi dolgu
C_RED_HOVER = "#482737"    # Yumusak kirmizi hover

TR_MONTHS = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]

KEY_OPTIONS: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    **{f"F{i}": 0x6F + i for i in range(1, 25)},
    "PRTSC": 0x2C,
    "PAUSE": 0x13,
    "SCROLL": 0x91,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PGUP": 0x21,
    "PGDN": 0x22,
    "SPACE": 0x20,
    **{f"NUM {i}": 0x60 + i for i in range(10)},
    "NUM *": 0x6A,
    "NUM +": 0x6B,
    "NUM -": 0x6D,
    "NUM .": 0x6E,
    "NUM /": 0x6F,
}

# Temiz gorunen etiket eslestirmeleri (VK -> gorunen isim)
VK_DISPLAY_NAMES: dict[int, str] = {
    **{v: k for k, v in KEY_OPTIONS.items()},
    0x2C: "PrtSc",
    0x13: "Pause",
    0x91: "Scroll",
    0x2D: "Insert",
    0x2E: "Delete",
    0x24: "Home",
    0x23: "End",
    0x21: "PgUp",
    0x22: "PgDn",
    0x20: "Space",
    **{0x60 + i: f"Num {i}" for i in range(10)},
    0x6A: "Num *",
    0x6B: "Num +",
    0x6D: "Num -",
    0x6E: "Num .",
    0x6F: "Num /",
}

# Tek tus (degistirici olmadan) atanabilen ozel tuslar
SINGLE_KEY_ALLOWED_VKS: set[int] = {
    *range(0x70, 0x88),  # F1–F24
    0x2C,                # PrtSc
    0x13,                # Pause
    0x91,                # Scroll Lock
    0x2D,                # Insert
    0x24,                # Home
    0x23,                # End
    0x21,                # PgUp
    0x22,                # PgDn
    *range(0x60, 0x70),  # Numpad tuslari
}

# Tek basina kisayol olarak kaydedilmemesi gereken degistirici tus VK kodlari
MODIFIER_VKS: set[int] = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}

QUICK_SPECIAL_KEYS: list[tuple[str, str, int]] = [
    ("PrtSc (Ekran Görüntüsü)", "PrtSc", 0x2C),
    ("F8", "F8", 0x77),
    ("F9", "F9", 0x78),
    ("F10", "F10", 0x79),
    ("F12", "F12", 0x7B),
    ("Insert", "Insert", 0x2D),
    ("Pause", "Pause", 0x13),
    ("Space", "Space", 0x20),
]

MOD_OPTIONS: dict[str, int] = {
    "WIN": MOD_WIN,
    "CTRL": MOD_CONTROL,
    "ALT": MOD_ALT,
    "SHIFT": MOD_SHIFT,
}

DEFAULT_CONFIG: dict = {
    "primary_hotkey": {"mods": ["WIN", "SHIFT"], "key": "F", "vk": 0x46},
    "backup_hotkey": {"enabled": True, "mods": ["CTRL", "ALT"], "key": "F", "vk": 0x46},
    "mail_service": "Gmail",
    "preview_size": 192,
    "auto_chain_paste": True,
    "paste_delay_ms": 350,
    "open_folder_on_exit": True,
    "output_dir": "",
}


def vk_to_key_name(vk: int) -> str:
    """Win32 sanal tus kodunu (VK) kullanici dostu ada cevirir (Turkce duzen dahil)."""
    if vk in VK_DISPLAY_NAMES:
        return VK_DISPLAY_NAMES[vk]
    try:
        user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        user32.MapVirtualKeyW.restype = wintypes.UINT
        ch_code = int(user32.MapVirtualKeyW(vk, 2)) & 0xFFFF  # MAPVK_VK_TO_CHAR
        if ch_code >= 32:
            return chr(ch_code).upper()
    except Exception:
        pass
    try:
        scan = int(user32.MapVirtualKeyW(vk, 0))  # MAPVK_VK_TO_VSC
        if scan:
            lparam = scan << 16
            if vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x2C, 0x6F):
                lparam |= 1 << 24  # extended key bit
            buf = ctypes.create_unicode_buffer(64)
            user32.GetKeyNameTextW.argtypes = [ctypes.c_long, wintypes.LPWSTR, ctypes.c_int]
            user32.GetKeyNameTextW.restype = ctypes.c_int
            if user32.GetKeyNameTextW(lparam, buf, 64) > 0 and buf.value.strip():
                return buf.value.strip()
    except Exception:
        pass
    return f"VK_{vk:02X}"

_MUTEX_HANDLE = None
_SHOW_UI_EVENT = None
_PASTE_QUEUE_CANCEL = threading.Event()
_PASTE_QUEUE_LOCK = threading.Lock()


def log_info(msg: str) -> None:
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 2. Windows 11 DWM Koyu Baslik Cubugu & Yuvarlatilmis Kose Yardimcisi
# ---------------------------------------------------------------------------
def _hex_to_colorref(hex_color: str) -> int:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def load_hicon(ico_path: Path, size: int) -> int:
    if not ico_path.exists():
        return 0
    try:
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        hicon = user32.LoadImageW(None, str(ico_path), IMAGE_ICON, size, size, LR_LOADFROMFILE)
        return int(hicon) if hicon else 0
    except Exception:
        return 0


def create_hicon_from_pil(img: Image.Image) -> int:
    """PIL RGBA gorselinden garantili 32-bit ARGB Win32 HICON olusturur (ozel DLL handle'lari ile)."""
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)

    rgba = img.convert("RGBA")
    w, h = rgba.size
    if w <= 0 or h <= 0:
        return 0

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", wintypes.BOOL),
            ("xHotspot", wintypes.DWORD),
            ("yHotspot", wintypes.DWORD),
            ("hbmMask", wintypes.HBITMAP),
            ("hbmColor", wintypes.HBITMAP),
        ]

    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(BITMAPINFOHEADER),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateBitmap.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
    ]
    gdi32.CreateBitmap.restype = wintypes.HBITMAP
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    u32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
    u32.CreateIconIndirect.restype = wintypes.HICON

    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = w
    bmi.biHeight = -h  # top-down DIB
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = 0  # BI_RGB
    bmi.biSizeImage = w * h * 4

    bits_ptr = ctypes.c_void_p()
    hbm_color = None
    hbm_mask = None
    try:
        hbm_color = gdi32.CreateDIBSection(None, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0)
        if not hbm_color or not bits_ptr.value:
            return 0
        bgra = rgba.tobytes("raw", "BGRA")
        ctypes.memmove(bits_ptr.value, bgra, len(bgra))

        stride = ((w + 15) // 16) * 2
        mask_buf = (ctypes.c_ubyte * (stride * h))()
        hbm_mask = gdi32.CreateBitmap(w, h, 1, 1, mask_buf)
        if not hbm_mask:
            return 0

        ii = ICONINFO()
        ii.fIcon = True
        ii.xHotspot = 0
        ii.yHotspot = 0
        ii.hbmMask = hbm_mask
        ii.hbmColor = hbm_color
        hicon = u32.CreateIconIndirect(ctypes.byref(ii))
        return int(hicon) if hicon else 0
    except Exception:
        log_info(f"create_hicon_from_pil hatasi:\n{traceback.format_exc()}")
        return 0
    finally:
        if hbm_color:
            gdi32.DeleteObject(hbm_color)
        if hbm_mask:
            gdi32.DeleteObject(hbm_mask)


def load_tray_hicon() -> int:
    """Windows 11 sistem tepsisi icin net, seffaf arka planli mini MultiSnap HICON yukler."""
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.GetSystemMetrics.argtypes = [ctypes.c_int]
    u32.GetSystemMetrics.restype = ctypes.c_int
    u32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    u32.LoadIconW.restype = wintypes.HICON

    sm_cx = u32.GetSystemMetrics(49)  # SM_CXSMICON
    size = max(32, min(64, int(sm_cx or 32)))

    # 1. Seffaf mini MultiSnap PNG -> 32-bit ARGB HICON
    for png_path in ICON_TRAY_PNGS:
        if png_path.exists():
            try:
                with Image.open(png_path) as im:
                    resized = im.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
                hicon = create_hicon_from_pil(resized)
                if hicon:
                    return hicon
            except Exception:
                pass

    # 2. .ico dosyalarindan yukle
    hicon = (
        load_hicon(ICON_TRAY_ICO_PATH, size)
        or load_hicon(ICON_TRAY_ICO_PATH, 16)
        or load_hicon(ICON_ICO_PATH, size)
        or load_hicon(ICON_ICO_PATH, 16)
    )
    if hicon:
        return hicon

    # 3. Programatik seffaf mini MultiSnap logosu (cyan + yesil)
    try:
        scale = 2
        W = size * scale
        img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        lw = max(4, round(W * 0.13))
        rad = max(4, round(W * 0.14))
        # Arka cyan kose cercevesi
        d.line(
            [(lw, round(W * 0.68)), (lw, round(W * 0.20)), (round(W * 0.72), round(W * 0.20))],
            fill=(0, 200, 255, 255),
            width=lw,
            joint="curve",
        )
        # On yesil cerceve
        d.rounded_rectangle(
            [round(W * 0.24), round(W * 0.36), W - round(lw * 0.6), W - round(lw * 0.6)],
            radius=rad,
            outline=(36, 198, 96, 255),
            width=lw,
        )
        hicon = create_hicon_from_pil(img.resize((size, size), Image.Resampling.LANCZOS))
        if hicon:
            return hicon
    except Exception:
        pass

    # 4. Son care: IDI_APPLICATION (asla 0 donmez)
    fallback = u32.LoadIconW(None, ctypes.c_void_p(32512))
    return int(fallback) if fallback else 0


def apply_window_icon_everywhere(window: tk.Misc) -> None:
    """Baslik cubugu, gorev cubugu ve Alt+Tab icin coklu cozunurluklu MultiSnap ikonunu zorunlu kilar."""
    photos: list[ImageTk.PhotoImage] = []
    for p in ICON_TILE_PNGS:
        if p.exists():
            try:
                photos.append(ImageTk.PhotoImage(Image.open(p).convert("RGBA"), master=window))
            except Exception:
                pass
    if photos:
        try:
            window.iconphoto(True, *photos)
            window._multisnap_icon_photos = photos  # type: ignore[attr-defined]
        except Exception:
            pass

    if ICON_ICO_PATH.exists():
        try:
            window.iconbitmap(str(ICON_ICO_PATH))
        except Exception:
            pass
        try:
            window.update_idletasks()
            hwnd = get_hwnd(window)
            h_big = load_hicon(ICON_ICO_PATH, 48)
            h_small = load_hicon(ICON_ICO_PATH, 16)
            user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.SendMessageW.restype = ctypes.c_ssize_t
            if h_big:
                user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_big)
            if h_small:
                user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_small)
            window._multisnap_hicons = (h_big, h_small)  # type: ignore[attr-defined]
        except Exception:
            pass


def apply_win11_dark_chrome(window: tk.Misc, caption_hex: str = C_SIDEBAR, border_hex: str = C_BORDER) -> None:
    """Windows 11 koyu baslik cubugu, uyumlu caption rengi ve yuvarlatilmis koseler uygular."""
    try:
        window.update_idletasks()
        hwnd = get_hwnd(window)
        dwmapi = ctypes.windll.dwmapi

        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))

        # DWMWA_WINDOW_CORNER_PREFERENCE = 33 -> DWMWCP_ROUND = 2
        corner = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))

        # DWMWA_CAPTION_COLOR = 35
        cap = ctypes.c_uint32(_hex_to_colorref(caption_hex))
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap), ctypes.sizeof(cap))

        # DWMWA_TEXT_COLOR = 36
        txt = ctypes.c_uint32(_hex_to_colorref(C_TEXT))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(txt), ctypes.sizeof(txt))

        # DWMWA_BORDER_COLOR = 34
        brd = ctypes.c_uint32(_hex_to_colorref(border_hex))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(brd), ctypes.sizeof(brd))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 3. PIL 2x Supersampled Antialiased Gorsel Bilesen Yardimcilari
# ---------------------------------------------------------------------------
def _rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def _pil_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    windir = Path(os.environ.get("WINDIR", "C:\\Windows")) / "Fonts"
    candidates = (
        ["seguisb.ttf", "segoeuib.ttf", "arialbd.ttf"] if bold else ["segoeui.ttf", "arial.ttf"]
    )
    for name in candidates:
        fp = windir / name
        if fp.exists():
            try:
                return ImageFont.truetype(str(fp), size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_rounded_rect_img(
    w: int,
    h: int,
    radius: int,
    fill: str,
    border: str | None = None,
    border_width: int = 1,
    alpha: int = 255,
) -> Image.Image:
    scale = 2
    img = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = border_width * scale if border else 0
    draw.rounded_rectangle(
        [pad, pad, w * scale - 1 - pad, h * scale - 1 - pad],
        radius=radius * scale,
        fill=_rgba(fill, alpha),
        outline=_rgba(border, min(255, alpha + 30)) if border else None,
        width=border_width * scale if border else 0,
    )
    return img.resize((w, h), Image.Resampling.LANCZOS)


_ROUNDED_MASK_CACHE: dict[tuple[int, int, int], Image.Image] = {}
_SOURCE_PREVIEW_CACHE: dict[tuple[str, int, int], tuple[Image.Image, str]] = {}
_THUMB_CACHE: dict[tuple[str, int, int, int, int, int], tuple[Image.Image, str]] = {}


def _cache_put(cache: dict, key, value, max_size: int) -> None:
    if len(cache) >= max_size and key not in cache:
        try:
            del cache[next(iter(cache))]
        except StopIteration:
            pass
    cache[key] = value


def _get_rounded_mask(box_w: int, box_h: int, radius: int) -> Image.Image:
    mkey = (box_w, box_h, radius)
    mask = _ROUNDED_MASK_CACHE.get(mkey)
    if mask is None:
        scale = 2
        m = Image.new("L", (box_w * scale, box_h * scale), 0)
        ImageDraw.Draw(m).rounded_rectangle(
            [0, 0, box_w * scale - 1, box_h * scale - 1],
            radius=radius * scale,
            fill=255,
        )
        mask = m.resize((box_w, box_h), Image.Resampling.LANCZOS)
        _cache_put(_ROUNDED_MASK_CACHE, mkey, mask, 32)
    return mask


def render_rounded_thumbnail(path: Path, box_w: int, box_h: int, radius: int = 10) -> tuple[Image.Image, str]:
    st = path.stat()
    tkey = (str(path), st.st_mtime_ns, st.st_size, box_w, box_h, radius)
    cached = _THUMB_CACHE.get(tkey)
    if cached is not None:
        return cached

    skey = (str(path), st.st_mtime_ns, st.st_size)
    src_entry = _SOURCE_PREVIEW_CACHE.get(skey)
    if src_entry is None:
        with Image.open(path) as raw:
            dims = f"{raw.width} × {raw.height}"
            base = raw.convert("RGBA")
            short_side = min(base.width, base.height)
            if short_side > 480:
                scale = 480 / short_side
                new_w = max(1, round(base.width * scale))
                new_h = max(1, round(base.height * scale))
                base = base.resize((new_w, new_h), Image.Resampling.LANCZOS)
            elif max(base.width, base.height) > 2400:
                base.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
            else:
                base = base.copy()
        src_entry = (base, dims)
        _cache_put(_SOURCE_PREVIEW_CACHE, skey, src_entry, 80)

    base_img, dims = src_entry
    fitted = ImageOps.fit(base_img, (box_w, box_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    bg = Image.new("RGBA", (box_w, box_h), _rgba("#111722"))
    bg.alpha_composite(fitted)

    mask = _get_rounded_mask(box_w, box_h, radius)
    out = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    out.paste(bg, (0, 0), mask)
    result = (out, dims)
    _cache_put(_THUMB_CACHE, tkey, result, 160)
    return result


def render_vector_icon(kind: str, size: int, color: str) -> Image.Image:
    """2x supersampled temiz geometrik ikonlar (emoji yerine keskin vektor cizim)."""
    s = 2
    W = size * s
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    col = _rgba(color)
    lw = max(2, int(1.6 * s))

    if kind == "photos":
        d.rounded_rectangle((4, 5, W-5, W-6), radius=6, outline=col, width=lw)
        d.ellipse((10, 11, 15, 16), fill=col)
        d.line([(5, W-12), (14, W-20), (20, W-15), (W-13, 14), (W-5, 22)],
               fill=col, width=lw, joint="curve")
    elif kind == "minimize":
        d.line([(5, 6), (W//2, W-10), (W-5, 6)], fill=col, width=lw, joint="curve")
        d.line([(4, W-5), (W-4, W-5)], fill=col, width=lw)
    elif kind == "power":
        d.arc((4, 4, W-5, W-4), 305, 595, fill=col, width=lw)
        d.line([(W//2, 1), (W//2, W//2)], fill=col, width=lw)
    elif kind == "gallery":
        # 2x2 yuvarlatilmis izgara
        gap = int(2.5 * s)
        pad = int(2 * s)
        cell = (W - pad * 2 - gap) // 2
        for r in range(2):
            for c in range(2):
                x0 = pad + c * (cell + gap)
                y0 = pad + r * (cell + gap)
                d.rounded_rectangle([x0, y0, x0 + cell, y0 + cell], radius=2 * s, outline=col, width=lw)
    elif kind == "settings":
        # 3 yatay ayar surgu cizgisi + yuvarlak dugmeler
        pad = int(2.5 * s)
        ys = [int(W * 0.25), int(W * 0.50), int(W * 0.75)]
        knobs = [int(W * 0.36), int(W * 0.68), int(W * 0.44)]
        kr = int(2.2 * s)
        for y, kx in zip(ys, knobs):
            d.line([pad, y, W - pad, y], fill=col, width=lw)
            d.ellipse([kx - kr, y - kr, kx + kr, y + kr], fill=col)
    elif kind == "capture":
        # Vizor kose cizgileri + orta nokta
        p = int(2.5 * s)
        ln = int(4.2 * s)
        # Sol ust, sag ust, sol alt, sag alt
        d.line([p, p + ln, p, p, p + ln, p], fill=col, width=lw)
        d.line([W - p - ln, p, W - p, p, W - p, p + ln], fill=col, width=lw)
        d.line([p, W - p - ln, p, W - p, p + ln, W - p], fill=col, width=lw)
        d.line([W - p - ln, W - p, W - p, W - p, W - p, W - p - ln], fill=col, width=lw)
        cr = int(2.2 * s)
        c = W // 2
        d.ellipse([c - cr, c - cr, c + cr, c + cr], fill=col)
    elif kind == "refresh":
        p = int(3 * s)
        d.arc([p, p, W - p, W - p], start=35, end=330, fill=col, width=lw)
        # Kucuk ok ucu
        ax, ay = W - p - int(1 * s), int(W * 0.34)
        d.polygon([(ax, ay), (ax - int(4 * s), ay - int(1.5 * s)), (ax - int(1 * s), ay - int(4.5 * s))], fill=col)
    elif kind == "folder":
        p = int(2 * s)
        d.rounded_rectangle([p, int(W * 0.30), W - p, W - p - s], radius=2 * s, outline=col, width=lw)
        d.line([p, int(W * 0.35), p, int(W * 0.22), int(W * 0.45), int(W * 0.22), int(W * 0.54), int(W * 0.30)], fill=col, width=lw)
    elif kind == "copy":
        p = int(2.5 * s)
        d.rounded_rectangle([int(W * 0.32), int(W * 0.32), W - p, W - p], radius=2 * s, outline=col, width=lw)
        d.rounded_rectangle([p, p, int(W * 0.68), int(W * 0.68)], radius=2 * s, outline=col, width=lw)
    elif kind == "trash":
        p = int(3 * s)
        d.line([p, int(W * 0.28), W - p, int(W * 0.28)], fill=col, width=lw)
        d.rounded_rectangle([int(W * 0.36), int(W * 0.16), int(W * 0.64), int(W * 0.28)], radius=s, outline=col, width=lw)
        d.rounded_rectangle([int(W * 0.24), int(W * 0.28), int(W * 0.76), W - p], radius=2 * s, outline=col, width=lw)
    elif kind == "mail":
        p = int(2 * s)
        d.rounded_rectangle([p, int(W * 0.24), W - p, int(W * 0.78)], radius=2 * s, outline=col, width=lw)
        d.line([p + s, int(W * 0.28), W // 2, int(W * 0.56), W - p - s, int(W * 0.28)], fill=col, width=lw)
    elif kind == "save":
        p = int(2.5 * s)
        d.rounded_rectangle([p, p, W - p, W - p], radius=2 * s, outline=col, width=lw)
        d.rectangle([int(W * 0.30), p, int(W * 0.70), int(W * 0.42)], outline=col, width=lw)
        d.rectangle([int(W * 0.28), int(W * 0.58), int(W * 0.72), W - p], outline=col, width=lw)
    elif kind == "resize":
        a, b, tip = 3 * s, 13 * s, 4 * s
        d.line([a, b, b, a], fill=col, width=lw)
        d.line([a, b - tip, a, b, a + tip, b], fill=col, width=lw)
        d.line([b - tip, a, b, a, b, a + tip], fill=col, width=lw)
    elif kind == "crop":
        p = int(3 * s)
        d.line([int(W * 0.28), p, int(W * 0.28), int(W * 0.72), W - p, int(W * 0.72)], fill=col, width=lw)
        d.line([p, int(W * 0.28), int(W * 0.72), int(W * 0.28), int(W * 0.72), W - p], fill=col, width=lw)
    elif kind == "share":
        r = int(2.2 * s)
        p1 = (int(W * 0.26), int(W * 0.50))
        p2 = (int(W * 0.72), int(W * 0.25))
        p3 = (int(W * 0.72), int(W * 0.75))
        d.line([p1, p2], fill=col, width=lw)
        d.line([p1, p3], fill=col, width=lw)
        for cx, cy in (p1, p2, p3):
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
    elif kind == "lock":
        cx = W // 2
        sr = int(W * 0.21)
        d.arc([cx - sr, int(W * 0.14), cx + sr, int(W * 0.56)], start=180, end=0, fill=col, width=lw)
        d.rounded_rectangle([int(W * 0.20), int(W * 0.42), int(W * 0.80), int(W * 0.86)], radius=int(2.2 * s), outline=col, width=lw)
        kr = max(2, int(1.3 * s))
        d.ellipse([cx - kr, int(W * 0.58) - kr, cx + kr, int(W * 0.58) + kr], fill=col)
    elif kind == "unlock":
        cx = W // 2
        sr = int(W * 0.21)
        d.arc([cx - sr, int(W * 0.10), cx + sr, int(W * 0.52)], start=180, end=330, fill=col, width=lw)
        d.rounded_rectangle([int(W * 0.20), int(W * 0.42), int(W * 0.80), int(W * 0.86)], radius=int(2.2 * s), outline=col, width=lw)
        kr = max(2, int(1.3 * s))
        d.ellipse([cx - kr, int(W * 0.58) - kr, cx + kr, int(W * 0.58) + kr], fill=col)
    elif kind == "plus":
        p = int(W * 0.22)
        c = W // 2
        d.line([c, p, c, W - p], fill=col, width=lw)
        d.line([p, c, W - p, c], fill=col, width=lw)
    elif kind == "back":
        c = W // 2
        d.line([int(W * 0.58), int(W * 0.22), int(W * 0.30), c, int(W * 0.58), int(W * 0.78)], fill=col, width=lw, joint="curve")
        d.line([int(W * 0.32), c, int(W * 0.78), c], fill=col, width=lw)
    elif kind == "eye":
        p = int(W * 0.12)
        c = W // 2
        d.arc([p, int(W * 0.22), W - p, int(W * 0.88)], start=200, end=340, fill=col, width=lw)
        d.arc([p, int(W * 0.12), W - p, int(W * 0.78)], start=20, end=160, fill=col, width=lw)
        ir = max(2, int(W * 0.11))
        d.ellipse([c - ir, c - ir, c + ir, c + ir], outline=col, width=lw)
    elif kind == "eye_off":
        p = int(W * 0.12)
        c = W // 2
        d.arc([p, int(W * 0.22), W - p, int(W * 0.88)], start=200, end=340, fill=col, width=lw)
        d.arc([p, int(W * 0.12), W - p, int(W * 0.78)], start=20, end=160, fill=col, width=lw)
        ir = max(2, int(W * 0.11))
        d.ellipse([c - ir, c - ir, c + ir, c + ir], outline=col, width=lw)
        d.line([int(W * 0.18), int(W * 0.82), int(W * 0.82), int(W * 0.18)], fill=col, width=lw)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def _lerp_hex(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    h1, h2 = c1.lstrip("#"), c2.lstrip("#")
    r = round(int(h1[0:2], 16) + (int(h2[0:2], 16) - int(h1[0:2], 16)) * t)
    g = round(int(h1[2:4], 16) + (int(h2[2:4], 16) - int(h1[2:4], 16)) * t)
    b = round(int(h1[4:6], 16) + (int(h2[4:6], 16) - int(h1[4:6], 16)) * t)
    return f"#{r:02X}{g:02X}{b:02X}"


def render_overlay_hud_capsule(
    shot_count: int,
    status_note: str | None = None,
    bulk_hovered: bool = False,
) -> tuple[Image.Image, tuple[int, int, int, int] | None]:
    """
    Overlay.png tasarimina birebir uygun, 2x supersampled yuvarlatilmis koyu cam HUD kapsulu:
    [MultiSnap icon] MultiSnap   |   ● 3 seçim   |   [⋮ Toplu]   |   [Esc] Bitir
    Dondurur: (PIL Image, kapsul-ici bulk_btn hitbox (x0,y0,x1,y1) veya None)
    """
    scale = 2
    h = 46
    if status_note:
        count_txt = status_note
        dot_col = C_GREEN
    else:
        count_txt = f"{shot_count} seçim" if shot_count > 0 else "Bölge seçin"
        dot_col = C_GREEN if shot_count > 0 else C_CYAN

    f_brand = _pil_font(14 * scale, bold=True)
    f_stat = _pil_font(13 * scale, bold=False)
    f_key = _pil_font(11 * scale, bold=True)
    f_esc = _pil_font(13 * scale, bold=False)

    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    brand_w = dummy.textlength("MultiSnap", font=f_brand) / scale
    stat_w = dummy.textlength(count_txt, font=f_stat) / scale
    key_w = dummy.textlength("Esc", font=f_key) / scale + 16
    esc_w = dummy.textlength("Bitir", font=f_esc) / scale
    show_bulk = shot_count > 0
    bulk_txt = "⋮ Toplu"
    bulk_w = (dummy.textlength(bulk_txt, font=f_key) / scale + 20) if show_bulk else 0

    icon_sz = 20
    pad_x = 16
    gap = 12
    bulk_block = (gap + 1 + gap + bulk_w) if show_bulk else 0
    total_w = int(
        pad_x + icon_sz + 8 + brand_w + gap + 1 + gap + 8 + 7 + stat_w
        + bulk_block + gap + 1 + gap + key_w + 8 + esc_w + pad_x
    )

    img = Image.new("RGBA", (total_w * scale, h * scale), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    d.rounded_rectangle(
        [1, 1, total_w * scale - 2, h * scale - 2],
        radius=12 * scale,
        fill=_rgba("#0F172A", 238),
        outline=_rgba("#334155", 225),
        width=1 * scale,
    )

    x = pad_x * scale
    cy = (h * scale) // 2

    icon_src = ICON_TILE_32_PATH
    if icon_src.exists():
        try:
            ico = Image.open(icon_src).convert("RGBA").resize((icon_sz * scale, icon_sz * scale), Image.Resampling.LANCZOS)
            img.paste(ico, (int(x), int(cy - (icon_sz * scale) // 2)), ico)
        except Exception:
            pass
    else:
        d.rounded_rectangle([x, cy - 16, x + 32, cy + 16], radius=6, outline=_rgba(C_GREEN), width=3)
    x += (icon_sz + 8) * scale

    d.text((x, cy), "MultiSnap", font=f_brand, fill=_rgba(C_TEXT), anchor="lm")
    x += int(brand_w * scale) + gap * scale

    d.line([x, 11 * scale, x, (h - 11) * scale], fill=_rgba("#334155", 200), width=1 * scale)
    x += (1 + gap) * scale

    r_dot = 4 * scale
    d.ellipse([x, cy - r_dot, x + r_dot * 2, cy + r_dot], fill=_rgba(dot_col))
    x += (8 + 7) * scale
    d.text((x, cy), count_txt, font=f_stat, fill=_rgba(C_TEXT), anchor="lm")
    x += int(stat_w * scale) + gap * scale

    bulk_rect: tuple[int, int, int, int] | None = None
    if show_bulk:
        d.line([x, 11 * scale, x, (h - 11) * scale], fill=_rgba("#334155", 200), width=1 * scale)
        x += (1 + gap) * scale
        bw_s = int(bulk_w * scale)
        bh_s = 28 * scale
        by0 = cy - bh_s // 2
        d.rounded_rectangle(
            [x, by0, x + bw_s, by0 + bh_s],
            radius=7 * scale,
            fill=_rgba(C_CYAN_BG if bulk_hovered else "#18243A", 245),
            outline=_rgba(C_CYAN if bulk_hovered else "#475569", 235),
            width=1 * scale,
        )
        d.text((x + bw_s // 2, cy), bulk_txt, font=f_key, fill=_rgba(C_CYAN if bulk_hovered else C_TEXT), anchor="mm")
        bulk_rect = (int(x / scale), int(by0 / scale), int((x + bw_s) / scale), int((by0 + bh_s) / scale))
        x += bw_s + gap * scale

    d.line([x, 11 * scale, x, (h - 11) * scale], fill=_rgba("#334155", 200), width=1 * scale)
    x += (1 + gap) * scale

    kw_s = int(key_w * scale)
    kh_s = 24 * scale
    d.rounded_rectangle(
        [x, cy - kh_s // 2, x + kw_s, cy + kh_s // 2],
        radius=6 * scale,
        fill=_rgba("#1E293B", 240),
        outline=_rgba("#475569", 220),
        width=1 * scale,
    )
    d.text((x + kw_s // 2, cy), "Esc", font=f_key, fill=_rgba(C_TEXT), anchor="mm")
    x += kw_s + 8 * scale

    d.text((x, cy), "Bitir", font=f_esc, fill=_rgba(C_MUTED), anchor="lm")

    return img.resize((total_w, h), Image.Resampling.LANCZOS), bulk_rect


def render_badge_circle(number: int, diameter: int = 26) -> Image.Image:
    scale = 2
    S = diameter * scale
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([2, 2, S - 3, S - 3], fill=_rgba(C_GREEN), outline=_rgba("#0B1120"), width=3)
    f = _pil_font(12 * scale, bold=True)
    d.text((S // 2, S // 2), str(number), font=f, fill=_rgba("#052E16"), anchor="mm")
    return img.resize((diameter, diameter), Image.Resampling.LANCZOS)


def render_size_pill(w: int, h: int) -> Image.Image:
    scale = 2
    txt = f"{w} × {h}"
    f = _pil_font(11 * scale, bold=True)
    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tw = int(dummy.textlength(txt, font=f) / scale)
    pw, ph = tw + 18, 24
    img = Image.new("RGBA", (pw * scale, ph * scale), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(
        [1, 1, pw * scale - 2, ph * scale - 2],
        radius=6 * scale,
        fill=_rgba("#0F172A", 238),
        outline=_rgba(C_CYAN, 200),
        width=1 * scale,
    )
    d.text((pw * scale // 2, ph * scale // 2), txt, font=f, fill=_rgba(C_TEXT), anchor="mm")
    return img.resize((pw, ph), Image.Resampling.LANCZOS)


def render_dots_pill(hovered: bool = False) -> Image.Image:
    """Secili kutunun sag ust kosesindeki 2x supersampled uc nokta (⋮) dugmesi."""
    w, h, s = 28, 28, 2
    img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fill = "#1E293B" if hovered else "#0F172A"
    border = C_CYAN if hovered else "#475569"
    d.rounded_rectangle(
        [1, 1, w * s - 2, h * s - 2],
        radius=7 * s,
        fill=_rgba(fill, 242),
        outline=_rgba(border, 235),
        width=1 * s,
    )
    cx = (w * s) // 2
    r = 2 * s
    dot_col = _rgba(C_CYAN if hovered else C_TEXT)
    for dy in (-6 * s, 0, 6 * s):
        cy = (h * s) // 2 + dy
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=dot_col)
    return img.resize((w, h), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------------------
# 3b. Paylasim (E-posta Ekli / Gmail), Farkli Kaydet ve Boyutlandirma Araclari
# ---------------------------------------------------------------------------
def copy_text_to_clipboard(text: str) -> bool:
    CF_UNICODETEXT = 13
    data = (text + "\0").encode("utf-16-le")
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    for _ in range(10):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                return _set_clipboard_global(CF_UNICODETEXT, data)
            finally:
                user32.CloseClipboard()
        time.sleep(0.03)
    return False


def reveal_in_explorer(path: Path) -> None:
    try:
        subprocess.Popen(["explorer", f"/select,{path.resolve()}"])
    except Exception:
        try:
            os.startfile(str(path.parent))
        except Exception:
            pass


def share_desktop_email(paths: list[Path]) -> None:
    """
    Bir veya birden fazla goruntuyu dogrudan e-posta taslagina dosya eki olarak ekler:
    1) Native Win32 Simple MAPI (MAPISendMailW) -> tum secili dosyalari tek mailde ekler
    2) Outlook COM (varsa) -> tum secili dosyalari Attachments.Add ile ekler
    3) Yedek: ilk goruntuyu panoya kopyalar + mailto: acar
    """
    valid = [p.resolve() for p in paths if p.exists()]
    if not valid:
        return
    title_label = valid[0].name if len(valid) == 1 else f"{len(valid)} görsel"

    def _worker() -> None:
        # 1. Native Simple MAPI (MAPISendMailW)
        try:
            class MapiFileDescW(ctypes.Structure):
                _fields_ = [
                    ("ulReserved", wintypes.ULONG),
                    ("flFlags", wintypes.ULONG),
                    ("nPosition", wintypes.ULONG),
                    ("lpszPathName", wintypes.LPWSTR),
                    ("lpszFileName", wintypes.LPWSTR),
                    ("lpFileType", ctypes.c_void_p),
                ]

            class MapiMessageW(ctypes.Structure):
                _fields_ = [
                    ("ulReserved", wintypes.ULONG),
                    ("lpszSubject", wintypes.LPWSTR),
                    ("lpszNoteText", wintypes.LPWSTR),
                    ("lpszMessageType", wintypes.LPWSTR),
                    ("lpszDateReceived", wintypes.LPWSTR),
                    ("lpszConversationID", wintypes.LPWSTR),
                    ("flFlags", wintypes.ULONG),
                    ("lpOriginator", ctypes.c_void_p),
                    ("nRecipCount", wintypes.ULONG),
                    ("lpRecips", ctypes.c_void_p),
                    ("nFileCount", wintypes.ULONG),
                    ("lpFiles", ctypes.POINTER(MapiFileDescW)),
                ]

            mapi32 = ctypes.windll.LoadLibrary("MAPI32.dll")
            send_mail = mapi32.MAPISendMailW
            send_mail.argtypes = [
                ctypes.c_size_t,
                ctypes.c_size_t,
                ctypes.POINTER(MapiMessageW),
                wintypes.ULONG,
                wintypes.ULONG,
            ]
            send_mail.restype = wintypes.ULONG

            f_arr = (MapiFileDescW * len(valid))()
            for i, p in enumerate(valid):
                f_arr[i].nPosition = 0xFFFFFFFF
                f_arr[i].lpszPathName = str(p)
                f_arr[i].lpszFileName = p.name

            msg = MapiMessageW()
            msg.lpszSubject = f"MultiSnap Ekran Görüntüsü ({title_label})"
            msg.lpszNoteText = "Ekran görüntüleri ektedir.\n"
            msg.nFileCount = len(valid)
            msg.lpFiles = f_arr

            MAPI_LOGON_UI = 0x00000001
            MAPI_DIALOG = 0x00000008
            rc = int(send_mail(0, 0, ctypes.byref(msg), MAPI_DIALOG | MAPI_LOGON_UI, 0))
            log_info(f"MAPISendMailW donus={rc} ({len(valid)} dosya)")
            if rc in (0, 1):
                return
        except Exception:
            log_info(f"MAPI mevcut degil, Outlook COM deneniyor:\n{traceback.format_exc()}")

        # 2. Klasik Outlook COM (varsa)
        try:
            add_lines = " ".join(
                f"$m.Attachments.Add('{str(p).replace(chr(39), chr(39)*2)}') | Out-Null;"
                for p in valid
            )
            ps = (
                "$ol = New-Object -ComObject Outlook.Application; "
                "$m = $ol.CreateItem(0); "
                f"$m.Subject = 'MultiSnap Ekran Goruntusu ({title_label})'; "
                f"{add_lines} "
                "$m.Display()"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                creationflags=0x08000000,
                timeout=10,
            )
            if res.returncode == 0:
                log_info(f"Outlook COM ile ekli e-posta acildi ({len(valid)} dosya)")
                return
        except Exception:
            pass

        # 3. Webmail yedegi: kuyruga al + mailto: ac
        start_sequential_paste_queue(valid, auto_chain=True, delay_ms=350)
        subj = urllib.parse.quote(f"MultiSnap Ekran Görüntüsü ({title_label})")
        body = urllib.parse.quote("Ekran görüntüleri panonuza alındı — Ctrl+V ile yapıştırabilirsiniz.")
        webbrowser.open(f"mailto:?subject={subj}&body={body}")
        log_info(f"Mailto yedegi acildi + kuyruga alindi ({len(valid)} dosya)")

    threading.Thread(target=_worker, daemon=True).start()


def share_via_email_with_attachment(path: Path) -> None:
    share_files_via_email([path])


def share_via_gmail_web(path: Path) -> None:
    share_files_via_email([path], "Gmail")


def share_files_via_email(paths: list[Path], service=None) -> None:
    global _PASTE_QUEUE_CANCEL
    valid = [p for p in paths if p.is_file()]
    if not valid:
        return
    service = service or load_config().get("mail_service")
    if service == "Masaüstü":
        share_desktop_email(valid)
        return
    _cancel_paste_queue()
    cancel = threading.Event()
    _PASTE_QUEUE_CANCEL = cancel
    url, host, subject = webmail.compose_target(service)

    def worker():
        count = 0
        try:
            if not webbrowser.open_new_tab(url):
                raise RuntimeError("Tarayıcı açılamadı")
            import uiautomation as auto
            with auto.UIAutomationInitializerInThread():
                count = webmail.paste_images(
                    auto, host, subject, valid, cancel,
                    lambda path: copy_single_image_to_clipboard(path, image_only=True),
                    _send_ctrl_v, user32.GetClipboardSequenceNumber,
                )
        except Exception:
            log_info(f"Web posta hatası: {traceback.format_exc()}")
        if not cancel.is_set() and count < len(valid):
            text = (f"{count}/{len(valid)} yapıştırma işlemi başlatıldı. "
                    "Açık taslağı ve oturumunuzu kontrol edin. Eksik görselleri "
                    "galeriden kopyalayıp ileti gövdesine Ctrl+V ile ekleyebilirsiniz.")
            user32.MessageBoxW(None, text, "MultiSnap • E-posta", 0x40)

    threading.Thread(target=worker, daemon=True).start()


def save_image_as_dialog(parent: tk.Misc, src_path: Path) -> Path | None:
    if not src_path.exists():
        return None
    dest = filedialog.asksaveasfilename(
        parent=parent,
        title="Ekran Görüntüsünü Farklı Kaydet",
        initialfile=src_path.name,
        defaultextension=".png",
        filetypes=[
            ("PNG Görseli", "*.png"),
            ("JPEG Görseli", "*.jpg;*.jpeg"),
            ("WebP Görseli", "*.webp"),
            ("BMP Görseli", "*.bmp"),
            ("Tüm Dosyalar", "*.*"),
        ],
    )
    if not dest:
        return None
    out_path = Path(dest)
    ext = out_path.suffix.lower()
    with Image.open(src_path) as img:
        if ext in (".jpg", ".jpeg"):
            img.convert("RGB").save(out_path, format="JPEG", quality=94)
        elif ext == ".webp":
            img.convert("RGB").save(out_path, format="WEBP", quality=92)
        elif ext == ".bmp":
            img.convert("RGB").save(out_path, format="BMP")
        else:
            img.save(out_path, format="PNG")
    log_info(f"Farkli kaydedildi: {out_path}")
    return out_path


def open_resize_dialog(parent: tk.Misc, img_path: Path, on_saved=None) -> bool:
    """Koyu Windows 11 Fluent boyutlandirma penceresi (Genislik x Yukseklik + oran koruma + hazir olcekler)."""
    if not img_path.exists():
        return False
    with Image.open(img_path) as im:
        orig_w, orig_h = im.size
    ratio = orig_w / max(1, orig_h)

    dlg = tk.Toplevel(parent)
    dlg.title(f"Boyutlandır — {img_path.name}")
    dlg.geometry("390x300")
    dlg.resizable(False, False)
    dlg.configure(bg=C_BG)
    dlg.transient(parent)
    dlg.grab_set()
    apply_window_icon_everywhere(dlg)
    apply_win11_dark_chrome(dlg, caption_hex=C_SIDEBAR, border_hex=C_BORDER)

    # Ekranda ortala
    dlg.update_idletasks()
    sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
    dlg.geometry(f"+{(sw - 390) // 2}+{(sh - 300) // 2}")

    result = {"saved": False}
    w_var = tk.StringVar(value=str(orig_w))
    h_var = tk.StringVar(value=str(orig_h))
    lock_var = tk.BooleanVar(value=True)
    updating = {"flag": False}

    def on_w_change(*_):
        if updating["flag"] or not lock_var.get():
            return
        try:
            v = int(w_var.get())
            if v > 0:
                updating["flag"] = True
                h_var.set(str(max(1, round(v / ratio))))
                updating["flag"] = False
        except ValueError:
            pass

    def on_h_change(*_):
        if updating["flag"] or not lock_var.get():
            return
        try:
            v = int(h_var.get())
            if v > 0:
                updating["flag"] = True
                w_var.set(str(max(1, round(v * ratio))))
                updating["flag"] = False
        except ValueError:
            pass

    w_var.trace_add("write", on_w_change)
    h_var.trace_add("write", on_h_change)

    body = tk.Frame(dlg, bg=C_BG, padx=22, pady=18)
    body.pack(fill="both", expand=True)

    tk.Label(body, text="Görsel Boyutunu Ayarla", bg=C_BG, fg=C_TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w")
    tk.Label(body, text=f"Mevcut boyut: {orig_w} × {orig_h} px", bg=C_BG, fg=C_MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 14))

    inputs = tk.Frame(body, bg=C_BG)
    inputs.pack(fill="x", pady=(0, 12))

    for col_idx, (lbl, var) in enumerate([("Genişlik (px)", w_var), ("Yükseklik (px)", h_var)]):
        box = tk.Frame(inputs, bg=C_BG)
        box.pack(side="left", fill="x", expand=True, padx=(0 if col_idx == 0 else 8, 8 if col_idx == 0 else 0))
        tk.Label(box, text=lbl, bg=C_BG, fg=C_MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 4))
        ent = tk.Entry(
            box, textvariable=var, bg=C_CARD, fg=C_TEXT, insertbackground=C_CYAN,
            relief="flat", bd=0, highlightbackground=C_BORDER_HI, highlightthickness=1,
            font=("Segoe UI", 11, "bold"),
        )
        ent.pack(fill="x", ipady=6)

    # Oran koruma
    lrow = tk.Frame(body, bg=C_BG)
    lrow.pack(fill="x", pady=(0, 12))
    tk.Label(lrow, text="En / boy oranını koru", bg=C_BG, fg=C_TEXT, font=("Segoe UI", 9)).pack(side="left")
    ToggleSwitch(lrow, lock_var, parent_bg=C_BG).pack(side="right")

    # Hizli hazir olcekler
    prow = tk.Frame(body, bg=C_BG)
    prow.pack(fill="x", pady=(0, 16))

    def set_preset(nw: int) -> None:
        updating["flag"] = True
        nw = max(16, nw)
        nh = max(16, round(nw / ratio))
        w_var.set(str(nw))
        h_var.set(str(nh))
        updating["flag"] = False

    for text, target_w in [("%50", round(orig_w * 0.5)), ("%75", round(orig_w * 0.75)), ("1280 px", 1280), ("Orijinal", orig_w)]:
        RoundedButton(
            prow, text=text, height=28, width=78, radius=7, font_size=8, bold=True,
            bg_color=C_CARD, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=C_BORDER,
            parent_bg=C_BG, command=lambda tw=target_w: set_preset(tw),
        ).pack(side="left", padx=(0, 6))

    # Aksiyon butonlari
    foot = tk.Frame(body, bg=C_BG)
    foot.pack(fill="x")

    def apply_resize() -> None:
        try:
            nw, nh = int(w_var.get()), int(h_var.get())
            if nw < 8 or nh < 8 or nw > 12000 or nh > 12000:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Geçersiz Boyut", "Genişlik ve yükseklik 8 ile 12000 px arasında olmalıdır.", parent=dlg)
            return
        with Image.open(img_path) as im:
            resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
            resized.save(img_path, format="PNG")
        result["saved"] = True
        log_info(f"Yeniden boyutlandirildi: {img_path.name} -> {nw}x{nh}")
        dlg.destroy()
        if callable(on_saved):
            on_saved(nw, nh)

    RoundedButton(
        foot, text="Uygula", bg_color=C_BLUE_BTN, hover_color=C_BLUE_HOVER, fg_color="#FFFFFF",
        border_color=None, radius=8, height=36, width=120, bold=True, parent_bg=C_BG,
        command=apply_resize,
    ).pack(side="right")

    RoundedButton(
        foot, text="İptal", bg_color=C_CARD, hover_color=C_CARD_HOVER, fg_color=C_MUTED,
        border_color=C_BORDER, radius=8, height=36, width=90, parent_bg=C_BG,
        command=dlg.destroy,
    ).pack(side="right", padx=(0, 8))

    dlg.bind("<Return>", lambda _e: apply_resize())
    dlg.bind("<Escape>", lambda _e: dlg.destroy())
    dlg.wait_window()
    return result["saved"]


def build_shot_context_menu(
    parent: tk.Misc,
    *,
    on_copy,
    on_resize,
    on_save_as,
    on_email,
    on_gmail,
    on_reveal,
    on_copy_path,
    on_delete=None,
    on_edit=None,
) -> tk.Menu:
    """Hem Overlay hem Galeri uc nokta (⋮) dugmesi icin ortak koyu Fluent menu."""
    menu_opts = dict(
        tearoff=0,
        bg=C_CARD,
        fg=C_TEXT,
        activebackground=C_BLUE_BTN,
        activeforeground="#FFFFFF",
        bd=1,
        relief="solid",
        font=("Segoe UI", 9),
    )
    menu = tk.Menu(parent, **menu_opts)
    if callable(on_edit):
        menu.add_command(label="  Düzenle / Kırp...", command=on_edit)
    menu.add_command(label="  Panoya Kopyala", command=on_copy)
    menu.add_command(label="  Boyutlandır (px)...", command=on_resize)
    menu.add_command(label="  Farklı Kaydet...", command=on_save_as)

    share_menu = tk.Menu(menu, **menu_opts)
    share_menu.add_command(label="  E-posta ile Paylaş", command=on_email)
    share_menu.add_command(label="  Gmail ile Gönder (Tarayıcı)", command=on_gmail)
    share_menu.add_separator()
    share_menu.add_command(label="  Klasörde Göster", command=on_reveal)
    share_menu.add_command(label="  Dosya Yolunu Kopyala", command=on_copy_path)
    menu.add_cascade(label="  Paylaş", menu=share_menu)

    if callable(on_delete):
        menu.add_separator()
        menu.add_command(label="  Bu Seçimi Sil", foreground="#FDA4AF", command=on_delete)
    return menu


def open_image_editor_dialog(parent: tk.Misc, img_path: Path, on_saved=None, *, resize_mode=False) -> bool:
    """
    MultiSnap uygulama ici Gorsel Goruntuleyici ve Duzenleyici:
    - Fareyle dogrudan gorsel uzerinde surukleyip Kirp (Crop)
    - 90 derece Sola / Saga Dondur
    - Boyutlandir (px)
    - Geri Al (Undo)
    - Kopyala, Farkli Kaydet, E-posta / Gmail Paylas, Kaydet
    """
    if not img_path.exists():
        return False

    with Image.open(img_path) as im:
        work_img = im.convert("RGBA").copy()

    history: list[Image.Image] = []
    state = {
        "img": work_img,
        "dirty": False,
        "scale": 1.0,
        "ox": 0,
        "oy": 0,
        "disp_w": 1,
        "disp_h": 1,
        "crop_start": None,
        "crop_box_img": None,  # (x0, y0, x1, y1) goruntu pikseli
        "photo": None,
        "blur_photo": None,
        "selection_photo": None,
    }

    dlg = tk.Toplevel(parent)
    dlg.title(f"MultiSnap Düzenleyici — {img_path.name}")
    dlg.geometry("960x660")
    dlg.minsize(720, 500)
    dlg.configure(bg=C_BG)
    dlg.transient(parent)
    dlg.grab_set()
    apply_window_icon_everywhere(dlg)
    apply_win11_dark_chrome(dlg, caption_hex=C_SIDEBAR, border_hex=C_BORDER)

    # Ust arac cubugu
    toolbar = tk.Frame(dlg, bg=C_SIDEBAR, padx=16, pady=10)
    toolbar.pack(fill="x")
    tk.Frame(dlg, bg=C_BORDER, height=1).pack(fill="x")

    info_lbl = tk.Label(toolbar, text="", bg=C_SIDEBAR, fg=C_MUTED, font=("Segoe UI", 9, "bold"))
    dimensions = tk.Frame(dlg, bg=C_PANEL, padx=16, pady=9)
    dimensions.pack(fill="x")
    width_var = tk.StringVar(dlg)
    height_var = tk.StringVar(dlg)
    locked = tk.BooleanVar(dlg, True)
    saved_img = work_img
    drag = None
    syncing = False

    # Alt durum / kirpma onay seridi
    footer = tk.Frame(dlg, bg=C_SIDEBAR, padx=16, pady=10)
    footer.pack(side="bottom", fill="x")
    tk.Frame(dlg, bg=C_BORDER, height=1).pack(side="bottom", fill="x")

    crop_hint = tk.Label(
        dlg,
        text="Kırpmak için görselde bir alan seçin. Boyutlandırmak için sağ alt köşeyi sürükleyin.",
        bg=C_BG, fg=C_MUTED, font=("Segoe UI", 9),
    )
    crop_hint.pack(side="bottom", pady=6)

    # Ortada buyuk koyu tuval
    canvas_wrap = tk.Frame(dlg, bg="#070B14", padx=14, pady=14)
    canvas_wrap.pack(fill="both", expand=True)
    canvas = tk.Canvas(canvas_wrap, bg="#070B14", highlightthickness=0, bd=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)

    def update_info() -> None:
        iw, ih = state["img"].size
        mark = "  •  Kaydedilmemiş değişiklik" if state["dirty"] else ""
        info_lbl.configure(text=f"{img_path.name}   {iw} × {ih} px{mark}", fg=C_CYAN if state["dirty"] else C_MUTED)

    def show_crop_preview():
        canvas.delete("crop_preview")
        state["selection_photo"] = None
        box = state["crop_box_img"]
        if not box:
            canvas.itemconfigure("base_image", image=state["photo"])
            return

        # Cache the blurred background until the displayed image changes.
        preview = state["display"]
        if state["blur_photo"] is None:
            blurred = preview.filter(ImageFilter.GaussianBlur(4))
            blurred = ImageEnhance.Brightness(blurred).enhance(0.70)
            state["blur_photo"] = ImageTk.PhotoImage(blurred, master=dlg)
        canvas.itemconfigure("base_image", image=state["blur_photo"])
        x0, y0, x1, y1 = (round(n * state["scale"]) for n in box)
        if x1 <= x0 or y1 <= y0:
            return
        clear = preview.crop((x0, y0, x1, y1))
        state["selection_photo"] = ImageTk.PhotoImage(clear, master=dlg)
        x, y = state["ox"] + x0, state["oy"] + y0
        canvas.create_image(x, y, image=state["selection_photo"], anchor="nw", tags="crop_preview")
        canvas.create_rectangle(x, y, state["ox"] + x1, state["oy"] + y1,
                                outline=C_CYAN, width=2, dash=(5, 3), tags="crop_preview")
        canvas.tag_raise("handle")

    def redraw(_ev=None) -> None:
        cw = max(100, canvas.winfo_width())
        ch = max(100, canvas.winfo_height())
        im = state["img"]
        iw, ih = im.size
        scale = min(cw / max(1, iw), ch / max(1, ih), 1.0)
        dw, dh = max(1, int(iw * scale)), max(1, int(ih * scale))
        ox, oy = (cw - dw) // 2, (ch - dh) // 2
        nonlocal syncing
        # Preserve pending dimensions when the window changes size.
        if _ev is None or "display" not in state:
            syncing = True
            width_var.set(str(iw))
            height_var.set(str(ih))
            syncing = False
        state["scale"] = scale
        state["ox"] = ox
        state["oy"] = oy
        state["disp_w"] = dw
        state["disp_h"] = dh

        disp = im.resize((dw, dh), Image.Resampling.LANCZOS) if (dw != iw or dh != ih) else im
        state["display"] = disp
        state["blur_photo"] = None
        state["photo"] = ImageTk.PhotoImage(disp, master=dlg)
        canvas.delete("all")
        canvas.create_rectangle(ox - 1, oy - 1, ox + dw, oy + dh, outline=C_BORDER_HI, width=1)
        canvas.create_image(ox, oy, image=state["photo"], anchor="nw", tags="base_image")
        canvas.create_rectangle(ox + dw - 12, oy + dh - 12, ox + dw, oy + dh,
                                fill=C_CYAN, outline=C_BG, tags="handle")
        canvas.tag_bind("handle", "<Enter>", lambda _: canvas.configure(cursor="size_nw_se"))
        canvas.tag_bind("handle", "<Leave>", lambda _: canvas.configure(cursor="crosshair"))
        show_crop_preview()
        update_info()

    def canvas_to_img(cx: int, cy: int) -> tuple[int, int]:
        ix = round((cx - state["ox"]) / max(0.0001, state["scale"]))
        iy = round((cy - state["oy"]) / max(0.0001, state["scale"]))
        iw, ih = state["img"].size
        return max(0, min(iw, ix)), max(0, min(ih, iy))

    def on_press(e: tk.Event) -> None:
        nonlocal drag
        if "handle" in canvas.gettags("current"):
            drag = (e.x, e.y)
            state["crop_start"] = None
        else:
            state["crop_start"] = canvas_to_img(e.x, e.y)
        state["crop_box_img"] = None
        show_crop_preview()
        crop_hint.configure(text="Kırpmak için görselde bir alan seçin.", fg=C_MUTED)

    def on_drag(e: tk.Event) -> None:
        if drag is not None:
            iw, ih = state["img"].size
            scale = state["scale"]
            w = max(8, round(iw + (e.x - drag[0]) / scale))
            h = max(8, round(ih + (e.y - drag[1]) / scale))
            if locked.get():
                ratio = (w * iw + h * ih) / (iw * iw + ih * ih)
                w, h = round(iw * ratio), round(ih * ratio)
            nonlocal syncing
            syncing = True
            width_var.set(str(w))
            height_var.set(str(h))
            syncing = False
            x, y = state["ox"], state["oy"]
            canvas.delete("preview")
            canvas.create_rectangle(x, y, x + w * scale, y + h * scale,
                                    outline=C_CYAN, width=2, tags="preview")
            crop_hint.configure(text=f"{w} × {h} px  •  Uygulamak için bırakın", fg=C_CYAN)
            return
        if state["crop_start"] is None:
            return
        x0, y0 = state["crop_start"]
        x1, y1 = canvas_to_img(e.x, e.y)
        l, r = min(x0, x1), max(x0, x1)
        t, b = min(y0, y1), max(y0, y1)
        if r - l < 4 or b - t < 4:
            state["crop_box_img"] = None
            show_crop_preview()
            crop_hint.configure(text="Kırpmak için görselde bir alan seçin.", fg=C_MUTED)
            return
        state["crop_box_img"] = (l, t, r, b)
        show_crop_preview()
        crop_hint.configure(text=f"Seçili kırpma alanı: {r - l} × {b - t} px — 'Kırpmayı Uygula'ya basın.", fg=C_CYAN)

    def apply_crop() -> None:
        box = state["crop_box_img"]
        if not box:
            messagebox.showinfo("Kırp", "Önce görsel üzerinde fareyle kırpmak istediğiniz alanı sürükleyip seçin.", parent=dlg)
            return
        l, t, r, b = box
        if r - l < 4 or b - t < 4:
            return
        history.append(state["img"])
        state["img"] = state["img"].crop((l, t, r, b))
        state["crop_box_img"] = None
        state["dirty"] = True
        crop_hint.configure(text=f"Kırpıldı ({r - l} × {b - t} px).", fg=C_GREEN)
        redraw()

    def rotate(deg: int) -> None:
        history.append(state["img"])
        state["img"] = state["img"].rotate(deg, expand=True)
        state["crop_box_img"] = None
        state["dirty"] = True
        redraw()

    def undo() -> None:
        if not history:
            return
        state["img"] = history.pop()
        state["crop_box_img"] = None
        state["dirty"] = state["img"] is not saved_img
        crop_hint.configure(text="Son işlem geri alındı.", fg=C_MUTED)
        redraw()

    def prepare_save() -> bool:
        if (width_var.get(), height_var.get()) != tuple(map(str, state["img"].size)):
            return do_resize()
        if state["crop_box_img"]:
            apply_crop()
        return True

    def save_overwrite() -> None:
        nonlocal saved_img
        if not prepare_save():
            return
        pending = None
        try:
            with tempfile.NamedTemporaryFile(dir=img_path.parent, suffix=".tmp", delete=False) as tmp:
                pending = Path(tmp.name)
                state["img"].save(tmp, format="PNG")
            pending.replace(img_path)
        except OSError as exc:
            if pending is not None:
                pending.unlink(missing_ok=True)
            messagebox.showerror("Görsel kaydedilemedi", str(exc), parent=dlg)
            return
        saved_img = state["img"]
        state["dirty"] = False
        crop_hint.configure(text=f"{img_path.name} kaydedildi • {saved_img.width} × {saved_img.height} px", fg=C_GREEN)
        update_info()
        if callable(on_saved):
            on_saved()

    def sync_size(from_width):
        nonlocal syncing
        if syncing or not locked.get():
            return
        iw, ih = state["img"].size
        source, target, ratio = ((width_var, height_var, ih / iw) if from_width
                                 else (height_var, width_var, iw / ih))
        try:
            syncing = True
            target.set(str(round(int(source.get()) * ratio)))
        except (ValueError, OverflowError):
            target.set("")
        finally:
            syncing = False

    def do_resize() -> bool:
        try:
            size = int(width_var.get()), int(height_var.get())
            if min(size) < 8 or max(size) > 12000:
                raise ValueError
        except ValueError:
            redraw()
            crop_hint.configure(text="Her iki ölçü de 8 ile 12000 px arasında olmalı.", fg="#FDA4AF")
            return False
        if size != state["img"].size:
            resized = state["img"].resize(size, Image.Resampling.LANCZOS)
            history.append(state["img"])
            state.update(img=resized, dirty=True, crop_box_img=None)
            crop_hint.configure(text="Boyut değişti. Dosyayı güncellemek için Kaydet’e basın.", fg=C_CYAN)
        redraw()
        return True

    def finish_drag(event):
        nonlocal drag
        if drag is not None:
            if drag != (event.x, event.y):
                on_drag(event)
                do_resize()
            else:
                redraw()
            drag = None

    for label, variable in [("Genişlik", width_var), ("Yükseklik", height_var)]:
        tk.Label(dimensions, text=label, bg=C_PANEL, fg=C_MUTED, font=("Segoe UI", -13)).pack(side="left")
        entry = tk.Entry(dimensions, textvariable=variable, width=7, bg=C_CARD, fg=C_TEXT,
                         insertbackground=C_TEXT, relief="flat", font=("Segoe UI Semibold", -14),
                         highlightthickness=1, highlightbackground=C_BORDER, highlightcolor=C_CYAN)
        entry.pack(side="left", padx=(6, 14), ipady=4)
        variable.trace_add("write", lambda *_, w=variable is width_var: sync_size(w))
        entry.bind("<Return>", lambda e: (do_resize(), "break")[1])
        if variable is width_var:
            width_entry = entry
    tk.Checkbutton(dimensions, text="Oranı koru", variable=locked, command=lambda: sync_size(True),
                   bg=C_PANEL, fg=C_TEXT, selectcolor=C_BG, activebackground=C_PANEL,
                   activeforeground=C_TEXT, font=("Segoe UI", -13)).pack(side="left")
    RoundedButton(dimensions, text="Boyutlandır", icon_kind="resize", bg_color=C_BLUE_BTN,
                  hover_color=C_BLUE_HOVER, border_color=None, command=do_resize,
                  height=34, font_size=9, bold=True).pack(side="left", padx=10)

    def current_file():
        if not state["dirty"]:
            return img_path
        # E-posta eki arka planda okunabilir. Uygulama kapanana kadar sakla.
        tmp = tempfile.TemporaryDirectory(prefix="multisnap_", ignore_cleanup_errors=True)
        atexit.register(tmp.cleanup)
        snapshot = Path(tmp.name) / img_path.name
        state["img"].save(snapshot, format="PNG")
        return snapshot

    def do_save_as():
        if prepare_save():
            save_image_as_dialog(dlg, current_file())

    def do_copy():
        copy_single_image_to_clipboard(current_file())
        crop_hint.configure(text="Görsel panoya kopyalandı.", fg=C_GREEN)

    def do_email():
        share_via_email_with_attachment(current_file())

    def do_gmail():
        share_via_gmail_web(current_file())

    # Arac cubugu butonlari
    for txt, bg, hov, fg, brd, cmd in [
        ("Kırpmayı Uygula", C_CYAN_BG, "#0E3B52", C_CYAN, C_CYAN, apply_crop),
        ("↺ 90°", C_CARD, C_CARD_HOVER, C_TEXT, C_BORDER, lambda: rotate(90)),
        ("↻ 90°", C_CARD, C_CARD_HOVER, C_TEXT, C_BORDER, lambda: rotate(-90)),
        ("Geri Al", C_CARD, C_CARD_HOVER, C_MUTED, C_BORDER, undo),
    ]:
        RoundedButton(
            toolbar, text=txt, bg_color=bg, hover_color=hov, fg_color=fg, border_color=brd,
            radius=7, height=32, pad_x=11, font_size=9, bold=(txt == "Kırpmayı Uygula"),
            parent_bg=C_SIDEBAR, command=cmd,
        ).pack(side="left", padx=(0, 6))

    info_lbl.pack(side="right")
    # Alt aksiyon butonlari
    RoundedButton(
        footer, text="Kaydet", bg_color=C_GREEN_BTN, hover_color=C_GREEN_HOVER, fg_color=C_BG,
        border_color=None, radius=8, height=34, pad_x=16, font_size=9, bold=True,
        parent_bg=C_SIDEBAR, command=save_overwrite,
    ).pack(side="right")

    for txt, cmd in [
        ("E-posta", do_email),
        ("Gmail", do_gmail),
        ("Farklı Kaydet", do_save_as),
        ("Kopyala", do_copy),
    ]:
        RoundedButton(
            footer, text=txt, bg_color=C_CARD, hover_color=C_CARD_HOVER, fg_color=C_TEXT,
            border_color=C_BORDER, radius=8, height=34, pad_x=12, font_size=9,
            parent_bg=C_SIDEBAR, command=cmd,
        ).pack(side="right", padx=(0, 6))

    canvas.bind("<ButtonRelease-1>", finish_drag)
    canvas.bind("<Configure>", redraw)
    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    dlg.bind("<Return>", lambda _e: apply_crop())
    dlg.bind("<Control-z>", lambda _e: undo())
    dlg.bind("<Control-s>", lambda _e: save_overwrite())
    dlg.bind("<Escape>", lambda _e: dlg.destroy())

    if resize_mode:
        def focus_size():
            width_entry.focus_set()
            width_entry.selection_range(0, "end")
        dlg.after(60, focus_size)
    dlg.wait_window()
    return True


def open_batch_resize_dialog(parent: tk.Misc, paths: list[Path], on_done=None) -> None:
    """Secili tum goruntuleri tek hamlede oransal veya sabit genislige gore boyutlandirir."""
    valid = [p for p in paths if p.exists()]
    if not valid:
        return

    dlg = tk.Toplevel(parent)
    dlg.title(f"Toplu Boyutlandır ({len(valid)} görsel)")
    dlg.geometry("410x250")
    dlg.resizable(False, False)
    dlg.configure(bg=C_BG)
    dlg.transient(parent)
    dlg.grab_set()
    apply_window_icon_everywhere(dlg)
    apply_win11_dark_chrome(dlg, caption_hex=C_SIDEBAR, border_hex=C_BORDER)

    dlg.update_idletasks()
    sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
    dlg.geometry(f"+{(sw - 410) // 2}+{(sh - 250) // 2}")

    body = tk.Frame(dlg, bg=C_BG, padx=22, pady=18)
    body.pack(fill="both", expand=True)

    tk.Label(body, text=f"Toplu Boyutlandır ({len(valid)} görsel)", bg=C_BG, fg=C_TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w")
    tk.Label(body, text="Tüm seçili görseller oran korunarak ölçeklenir.", bg=C_BG, fg=C_MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 14))

    pct_var = tk.StringVar(value="75")
    row = tk.Frame(body, bg=C_BG)
    row.pack(fill="x", pady=(0, 12))
    tk.Label(row, text="Ölçek (%):", bg=C_BG, fg=C_TEXT, font=("Segoe UI", 10, "bold")).pack(side="left")
    tk.Entry(
        row, textvariable=pct_var, width=8, bg=C_CARD, fg=C_TEXT, insertbackground=C_CYAN,
        relief="flat", highlightbackground=C_BORDER_HI, highlightthickness=1, font=("Segoe UI", 10, "bold"),
    ).pack(side="left", padx=10, ipady=4)

    prow = tk.Frame(body, bg=C_BG)
    prow.pack(fill="x", pady=(0, 18))
    for pct in ("25", "50", "75", "150"):
        RoundedButton(
            prow, text=f"%{pct}", height=28, width=68, radius=7, font_size=8, bold=True,
            bg_color=C_CARD, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=C_BORDER,
            parent_bg=C_BG, command=lambda v=pct: pct_var.set(v),
        ).pack(side="left", padx=(0, 6))

    def apply_all() -> None:
        try:
            scale = float(pct_var.get()) / 100.0
            if scale <= 0.05 or scale > 5.0:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Geçersiz Ölçek", "Lütfen %5 ile %500 arasında bir sayı girin.", parent=dlg)
            return
        for p in valid:
            with Image.open(p) as im:
                nw = max(8, round(im.width * scale))
                nh = max(8, round(im.height * scale))
                im.resize((nw, nh), Image.Resampling.LANCZOS).save(p, format="PNG")
        dlg.destroy()
        if callable(on_done):
            on_done()

    foot = tk.Frame(body, bg=C_BG)
    foot.pack(fill="x")
    RoundedButton(
        foot, text="Tümüne Uygula", bg_color=C_BLUE_BTN, hover_color=C_BLUE_HOVER, fg_color="#FFFFFF",
        border_color=None, radius=8, height=36, width=140, bold=True, parent_bg=C_BG,
        command=apply_all,
    ).pack(side="right")
    RoundedButton(
        foot, text="İptal", bg_color=C_CARD, hover_color=C_CARD_HOVER, fg_color=C_MUTED,
        border_color=C_BORDER, radius=8, height=36, width=84, parent_bg=C_BG,
        command=dlg.destroy,
    ).pack(side="right", padx=(0, 8))
    dlg.wait_window()


def batch_export_images(parent: tk.Misc, paths: list[Path]) -> None:
    """Secili goruntuleri tek seferde istenen bir hedef klasore kopyalar."""
    valid = [p for p in paths if p.exists()]
    if not valid:
        return
    dest = filedialog.askdirectory(parent=parent, title=f"{len(valid)} Görseli Dışa Aktar — Hedef Klasör Seçin")
    if not dest:
        return
    dest_dir = Path(dest)
    count = 0
    for p in valid:
        target = dest_dir / p.name
        if target.exists():
            stem = f"{p.parent.name}_{p.stem}"
            target = dest_dir / f"{stem}{p.suffix}"
        shutil.copy2(p, target)
        count += 1
    os.startfile(str(dest_dir))
    messagebox.showinfo("Toplu Dışa Aktarma", f"{count} görsel hedef klasöre aktarıldı.", parent=parent)


# ---------------------------------------------------------------------------
# 4. Ozel Modern Tkinter Widgetlari (RoundedButton, ToggleSwitch, SlimScrollbar)
# ---------------------------------------------------------------------------
class FluentPopupMenu:
    """
    Klasik tk.Menu yerine Windows 11 Fluent Dark cam acilir menu.
    Hem Overlay uzerindeki ⋮ (ve Toplu) dugmelerinde hem Galeri kartlarinda kullanilir.
    """

    _active: "FluentPopupMenu | None" = None

    @classmethod
    def close_active(cls) -> None:
        if cls._active is not None:
            try:
                cls._active.close()
            except Exception:
                pass
            cls._active = None

    def __init__(
        self,
        parent: tk.Misc,
        items: list[dict],
        x_root: int,
        y_root: int,
        bounds: tuple[int, int, int, int] | None = None,
        title: str | None = None,
    ) -> None:
        FluentPopupMenu.close_active()
        FluentPopupMenu._active = self
        self._closed = False
        self._icon_refs: list[ImageTk.PhotoImage] = []

        self.win = tk.Toplevel(parent)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=C_BORDER_HI, highlightthickness=0, bd=0)

        shell = tk.Frame(self.win, bg=C_PANEL, padx=6, pady=6)
        shell.pack(fill="both", expand=True, padx=1, pady=1)

        if title:
            tk.Label(
                shell, text=title, bg=C_PANEL, fg=C_DIM, font=("Segoe UI", 8, "bold"),
                anchor="w", padx=10, pady=4,
            ).pack(fill="x")
            tk.Frame(shell, bg=C_BORDER, height=1).pack(fill="x", padx=6, pady=(2, 4))

        for item in items:
            if item.get("sep"):
                tk.Frame(shell, bg=C_BORDER, height=1).pack(fill="x", padx=6, pady=4)
                continue

            danger = bool(item.get("danger"))
            fg = "#FDA4AF" if danger else C_TEXT
            hov_bg = C_RED_HOVER if danger else "#1D2C47"
            ico_kind = item.get("icon")
            ico_col = "#FDA4AF" if danger else (C_CYAN if item.get("accent") else C_MUTED)
            cmd = item.get("command")

            row = tk.Frame(shell, bg=C_PANEL, cursor="hand2", padx=10, pady=7)
            row.pack(fill="x", pady=1)

            if ico_kind:
                ico = ImageTk.PhotoImage(render_vector_icon(ico_kind, 15, ico_col), master=self.win)
                self._icon_refs.append(ico)
                lbl_ico = tk.Label(row, image=ico, bg=C_PANEL, cursor="hand2")
                lbl_ico.pack(side="left", padx=(0, 10))
            else:
                lbl_ico = None

            lbl_txt = tk.Label(
                row, text=item["label"], bg=C_PANEL, fg=fg,
                font=("Segoe UI", 9, "bold" if item.get("accent") else "normal"),
                anchor="w", cursor="hand2",
            )
            lbl_txt.pack(side="left", fill="x", expand=True)

            if item.get("hint"):
                lbl_h = tk.Label(row, text=item["hint"], bg=C_PANEL, fg=C_DIM, font=("Segoe UI", 8), cursor="hand2")
                lbl_h.pack(side="right", padx=(14, 0))
            else:
                lbl_h = None

            widgets = [w for w in (row, lbl_ico, lbl_txt, lbl_h) if w is not None]

            def _bind(ws=widgets, r=row, hbg=hov_bg, fn=cmd):
                def on_enter(_e):
                    for w in ws:
                        w.configure(bg=hbg)
                def on_leave(_e):
                    for w in ws:
                        w.configure(bg=C_PANEL)
                def on_click(_e):
                    self.close()
                    if callable(fn):
                        fn()
                for w in ws:
                    w.bind("<Enter>", on_enter)
                    w.bind("<Leave>", on_leave)
                    w.bind("<Button-1>", on_click)

            _bind()

        self.win.update_idletasks()
        mw = max(210, self.win.winfo_reqwidth())
        mh = self.win.winfo_reqheight()

        if bounds:
            bl, bt, br, bb = bounds
        else:
            vr = get_virtual_screen_rect()
            bl, bt, br, bb = vr["left"], vr["top"], vr["left"] + vr["width"], vr["top"] + vr["height"]

        px = max(bl + 8, min(x_root, br - mw - 8))
        py = max(bt + 8, min(y_root, bb - mh - 8))
        position_window_exact(self.win, px, py, mw, mh)
        apply_win11_dark_chrome(self.win, caption_hex=C_PANEL, border_hex=C_BORDER_HI)

        self.win.bind("<FocusOut>", lambda _e: self.win.after(60, self._check_focus_close))
        self.win.bind("<Escape>", lambda _e: self.close())
        self.win.focus_force()

    def _check_focus_close(self) -> None:
        if self._closed:
            return
        try:
            if not self.win.winfo_exists():
                return
            focused = self.win.focus_get()
            if focused is None or focused.winfo_toplevel() != self.win:
                self.close()
        except Exception:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if FluentPopupMenu._active is self:
            FluentPopupMenu._active = None
        try:
            self.win.destroy()
        except Exception:
            pass


class RoundedButton(tk.Canvas):
    """2x supersampled yuvarlatilmis, yumusak 60fps hover gecisli modern Fluent buton."""

    _STEPS = 5  # 0..4 yumusak renk gecisi

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command=None,
        bg_color: str = C_CARD,
        hover_color: str = C_CARD_HOVER,
        fg_color: str = C_TEXT,
        border_color: str | None = C_BORDER,
        radius: int = 8,
        height: int = 36,
        width: int | None = None,
        pad_x: int = 16,
        font_size: int = 10,
        bold: bool = False,
        icon_kind: str | None = None,
        icon_size: int = 16,
        icon_color: str | None = None,
        align: str = "center",
        left_accent: str | None = None,
        parent_bg: str | None = None,
    ) -> None:
        self._text = text
        self._command = command
        self._bg_color = bg_color
        self._hover_color = hover_color
        self._fg_color = fg_color
        self._border_color = border_color
        self._radius = radius
        self._height = height
        self._pad_x = pad_x
        self._label_font = tkfont.Font(
            root=parent, family="Segoe UI Semibold" if bold else "Segoe UI",
            size=-(font_size + 4),
        )
        self._bold = bold
        self._icon_kind = icon_kind
        self._icon_size = icon_size
        self._icon_color = icon_color or fg_color
        self._align = align
        self._left_accent = left_accent
        self._parent_bg = parent_bg or parent.cget("bg")
        self._hovered = False
        self._anim_step = 0
        self._anim_target = 0
        self._anim_job: str | None = None

        if width is None:
            tw = self._label_font.measure(text)
            icon_w = icon_size + 8 if icon_kind else 0
            width = max(height, tw + pad_x * 2 + icon_w)
        self._width = width

        super().__init__(
            parent,
            width=width,
            height=height,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._frames: list[ImageTk.PhotoImage] = []
        self._img_pressed: ImageTk.PhotoImage | None = None
        self._item_id: int | None = None
        self.configure(takefocus=True)
        self.bind("<Return>", self._activate)
        self.bind("<space>", self._activate)
        self.bind("<FocusIn>", lambda _: self.itemconfigure("focus", state="normal"))
        self.bind("<FocusOut>", lambda _: self.itemconfigure("focus", state="hidden"))
        self._rebuild_images()

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_click)
        self.bind("<Configure>", self._on_resize)

    def _activate(self, _event):
        if self._command:
            self._command()
        return "break"

    def _render_state(self, fill: str, y_offset: int = 0) -> ImageTk.PhotoImage:
        w = max(20, self._width)
        h = self._height
        scale = 2
        img = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        bw = 1 * scale if self._border_color else 0
        d.rounded_rectangle(
            [bw, bw, w * scale - 1 - bw, h * scale - 1 - bw],
            radius=self._radius * scale,
            fill=_rgba(fill),
            outline=_rgba(self._border_color) if self._border_color else None,
            width=bw,
        )

        if self._left_accent:
            bar_h = int(h * 0.48) * scale
            by0 = (h * scale - bar_h) // 2
            d.rounded_rectangle(
                [3 * scale, by0, 6 * scale, by0 + bar_h],
                radius=2 * scale,
                fill=_rgba(self._left_accent),
            )

        tw = self._label_font.measure(self._text) * scale
        ico_sz = self._icon_size
        gap = 8 * scale if (self._icon_kind and self._text) else 0
        total_content = (ico_sz * scale if self._icon_kind else 0) + gap + tw

        x = self._pad_x * scale if self._align == "left" else (w * scale - total_content) / 2
        cy = (h * scale) // 2 + y_offset * scale

        if self._icon_kind:
            ico = render_vector_icon(self._icon_kind, ico_sz, self._icon_color)
            img.alpha_composite(ico.resize((ico_sz * scale, ico_sz * scale)), (int(x), int(cy - (ico_sz * scale) // 2)))
            x += ico_sz * scale + gap

        self._label_x = round(x / scale)

        return ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS), master=self)

    def _rebuild_images(self) -> None:
        self._frames = [
            self._render_state(_lerp_hex(self._bg_color, self._hover_color, i / (self._STEPS - 1)))
            for i in range(self._STEPS)
        ]
        self._img_pressed = self._render_state(_lerp_hex(self._bg_color, "#000000", 0.14), y_offset=1)
        idx = self._STEPS - 1 if self._hovered else 0
        self._anim_step = idx
        img = self._frames[idx]
        if self._item_id is None:
            self._item_id = self.create_image(0, 0, image=img, anchor="nw")
        else:
            self.itemconfigure(self._item_id, image=img)

        self.delete("caption", "focus")
        self.create_text(
            self._label_x, self._height // 2, anchor="w", text=self._text,
            font=self._label_font, fill=self._fg_color, tags="caption",
        )
        self.create_rectangle(
            2, 2, self._width - 3, self._height - 3, outline=self._fg_color,
            dash=(3, 3), tags="focus", state="normal" if self.focus_get() == self else "hidden",
        )

    def _animate_to(self, target: int) -> None:
        self._anim_target = target
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        self._tick()

    def _tick(self) -> None:
        self._anim_job = None
        if self._anim_step == self._anim_target:
            return
        self._anim_step += 1 if self._anim_target > self._anim_step else -1
        if self._item_id is not None and 0 <= self._anim_step < len(self._frames):
            self.itemconfigure(self._item_id, image=self._frames[self._anim_step])
        if self._anim_step != self._anim_target:
            self._anim_job = self.after(18, self._tick)

    def _on_resize(self, event: tk.Event) -> None:
        if event.width > 10 and event.width != self._width:
            self._width = event.width
            self._rebuild_images()

    def _on_enter(self, _e: tk.Event) -> None:
        self._hovered = True
        self._animate_to(self._STEPS - 1)

    def _on_leave(self, _e: tk.Event) -> None:
        self._hovered = False
        self._animate_to(0)

    def _on_press(self, _e: tk.Event) -> None:
        if self._item_id is not None and self._img_pressed:
            self.itemconfigure(self._item_id, image=self._img_pressed)

    def _on_click(self, e: tk.Event) -> None:
        if self._item_id is not None and self._frames:
            self.itemconfigure(self._item_id, image=self._frames[self._STEPS - 1 if self._hovered else 0])
        if 0 <= e.x <= self._width and 0 <= e.y <= self._height and callable(self._command):
            self._command()

    def set_style(
        self,
        *,
        bg_color: str | None = None,
        hover_color: str | None = None,
        fg_color: str | None = None,
        border_color: str | None = ...,
        icon_color: str | None = None,
        left_accent: str | None = ...,
        text: str | None = None,
    ) -> None:
        if bg_color is not None:
            self._bg_color = bg_color
        if hover_color is not None:
            self._hover_color = hover_color
        if fg_color is not None:
            self._fg_color = fg_color
        if border_color is not ...:
            self._border_color = border_color
        if icon_color is not None:
            self._icon_color = icon_color
        if left_accent is not ...:
            self._left_accent = left_accent
        if text is not None:
            self._text = text
        self._rebuild_images()


class ToggleSwitch(tk.Canvas):
    """Fluent tarzi 60fps yumusak kayan yuvarlatilmis anahtar (Toggle Switch)."""

    _FRAMES = 6

    def __init__(self, parent: tk.Misc, variable: tk.BooleanVar, on_change=None, parent_bg: str = C_CARD) -> None:
        super().__init__(parent, width=44, height=24, bg=parent_bg, highlightthickness=0, bd=0, cursor="hand2")
        self.var = variable
        self.on_change = on_change
        self._frames = [self._make_img(i / (self._FRAMES - 1)) for i in range(self._FRAMES)]
        self._step = self._FRAMES - 1 if self.var.get() else 0
        self._target = self._step
        self._job: str | None = None
        self._item = self.create_image(0, 0, image=self._frames[self._step], anchor="nw")
        self.bind("<Button-1>", self._toggle)
        self.var.trace_add("write", lambda *_: self.redraw())

    def _make_img(self, t: float) -> ImageTk.PhotoImage:
        w, h, s = 44, 24, 2
        eased = 1.0 - (1.0 - t) ** 2
        img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        track = _lerp_hex("#1E293B", C_GREEN_BTN, eased)
        border = _lerp_hex(C_BORDER_HI, C_GREEN_BTN, eased)
        knob = _lerp_hex(C_MUTED, "#FFFFFF", eased)
        d.rounded_rectangle(
            [1, 1, w * s - 2, h * s - 2],
            radius=12 * s,
            fill=_rgba(track),
            outline=_rgba(border),
            width=1 * s,
        )
        kx = (4 + eased * (w - 24)) * s
        d.ellipse([kx, 4 * s, kx + 16 * s, 20 * s], fill=_rgba(knob))
        return ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS), master=self)

    def _toggle(self, _e: tk.Event) -> None:
        self.var.set(not self.var.get())
        if callable(self.on_change):
            self.on_change()

    def redraw(self) -> None:
        self._target = self._FRAMES - 1 if self.var.get() else 0
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        self._tick()

    def _tick(self) -> None:
        self._job = None
        if self._step == self._target:
            return
        self._step += 1 if self._target > self._step else -1
        self.itemconfigure(self._item, image=self._frames[self._step])
        if self._step != self._target:
            self._job = self.after(18, self._tick)


class DarkSlimScrollbar(tk.Canvas):
    """Beyaz Windows 95 cubugu yerine ince, koyu, otomatik gizlenen yuvarlatilmis scrollbar."""

    def __init__(self, parent: tk.Misc, command, bg: str = C_PANEL) -> None:
        super().__init__(parent, width=10, bg=bg, highlightthickness=0, bd=0)
        self._command = command
        self._lo = 0.0
        self._hi = 1.0
        self._drag_y: int | None = None
        self._hovered = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    def set(self, lo: str, hi: str) -> None:
        self._lo = float(lo)
        self._hi = float(hi)
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        if self._lo <= 0.001 and self._hi >= 0.999:
            return
        h = max(1, self.winfo_height())
        y0 = max(4, int(self._lo * h))
        y1 = min(h - 4, max(y0 + 28, int(self._hi * h)))
        col = "#476089" if self._hovered else "#2C3E5E"
        self.create_line(5, y0 + 3, 5, y1 - 3, fill=col, width=6, capstyle="round")

    def _on_enter(self, _e: tk.Event) -> None:
        self._hovered = True
        self._draw()

    def _on_leave(self, _e: tk.Event) -> None:
        self._hovered = False
        self._draw()

    def _on_press(self, e: tk.Event) -> None:
        self._drag_y = e.y

    def _on_drag(self, e: tk.Event) -> None:
        if self._drag_y is None:
            return
        h = max(1, self.winfo_height())
        frac = max(0.0, min(1.0, (e.y / h) - (self._hi - self._lo) / 2))
        self._command("moveto", frac)

    def _on_release(self, _e: tk.Event) -> None:
        self._drag_y = None


def build_keycap_strip(parent: tk.Misc, keys: list[str], bg: str) -> tk.Frame:
    """[Win] + [Shift] + [F] seklinde sik klavye tus rozetleri olusturur."""
    wrap = tk.Frame(parent, bg=bg)
    for i, k in enumerate(keys):
        if i > 0:
            tk.Label(wrap, text="+", bg=bg, fg=C_DIM, font=("Segoe UI", 9, "bold")).pack(side="left", padx=3)
        pill = tk.Frame(wrap, bg=C_KEYCAP, highlightbackground=C_BORDER_HI, highlightthickness=1, padx=8, pady=2)
        pill.pack(side="left")
        tk.Label(pill, text=k, bg=C_KEYCAP, fg=C_TEXT, font=("Segoe UI", 8, "bold")).pack()
    return wrap


# ---------------------------------------------------------------------------
# 5. Ayarlar (config.json) & Windows Baslangic Kisayolu
# ---------------------------------------------------------------------------
def get_output_root(cfg: dict) -> Path:
    custom = str(cfg.get("output_dir", "") or "").strip()
    if custom:
        return Path(custom)
    return OUTPUT_ROOT


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        try:
            loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                if isinstance(loaded.get("primary_hotkey"), dict):
                    cfg["primary_hotkey"].update(loaded["primary_hotkey"])
                if isinstance(loaded.get("backup_hotkey"), dict):
                    cfg["backup_hotkey"].update(loaded["backup_hotkey"])
                for k in ("preview_size", "mail_service", "auto_chain_paste", "paste_delay_ms", "open_folder_on_exit", "output_dir"):
                    if k in loaded:
                        cfg[k] = loaded[k]
        except Exception:
            log_info(f"config.json okunamadi:\n{traceback.format_exc()}")
    return cfg


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        log_info(f"config.json yazilamadi:\n{traceback.format_exc()}")


def hotkey_parts(hk: dict) -> list[str]:
    mods = [m.capitalize() for m in hk.get("mods", []) if m in MOD_OPTIONS]
    key = hk.get("key", "")
    return mods + ([key] if key else [])


def format_hotkey(hk: dict) -> str:
    parts = hotkey_parts(hk)
    return " + ".join(parts) if parts else "Tanımlanmadı"


def parse_hotkey(hk: dict) -> tuple[int, int] | None:
    vk: int | None = None
    raw_vk = hk.get("vk")
    if isinstance(raw_vk, int) and 0x08 <= raw_vk <= 0xFE:
        vk = int(raw_vk)
    else:
        key = str(hk.get("key", "")).upper()
        if key in KEY_OPTIONS:
            vk = KEY_OPTIONS[key]
        else:
            for k, code in KEY_OPTIONS.items():
                if k.upper() == key:
                    vk = code
                    break
    if vk is None:
        return None
    mods_list = [m for m in hk.get("mods", []) if m in MOD_OPTIONS]
    if not mods_list and vk not in SINGLE_KEY_ALLOWED_VKS:
        return None
    mod_mask = MOD_NOREPEAT
    for m in mods_list:
        mod_mask |= MOD_OPTIONS[m]
    return mod_mask, vk


def format_session_name(folder_name: str) -> tuple[str, str]:
    """2026-12-18_23-37-04 -> ('18 Ara 2026', '23:37:04')"""
    base = folder_name.split("_")
    try:
        if len(base) >= 2:
            y, m, d = base[0].split("-")
            hh, mm, ss = base[1].split("-")[:3]
            month_tr = TR_MONTHS[max(0, min(11, int(m) - 1))]
            return f"{int(d)} {month_tr} {y}", f"{hh}:{mm}:{ss}"
    except Exception:
        pass
    return folder_name, ""


SESSION_NAME_FILE = ".session_name"


def get_session_custom_name(session_dir: Path) -> str:
    try:
        return (session_dir / SESSION_NAME_FILE).read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def set_session_custom_name(session_dir: Path, name: str) -> None:
    f = session_dir / SESSION_NAME_FILE
    name = name.strip()
    if name:
        f.write_text(name, encoding="utf-8")
    else:
        f.unlink(missing_ok=True)


def session_display(session_dir: Path) -> tuple[str, str]:
    """(baslik, alt satir): ozel ad varsa baslik odur, alt satir tarih+saat."""
    date_str, time_str = format_session_name(session_dir.name)
    custom = get_session_custom_name(session_dir)
    if custom:
        return custom, f"{date_str}  {time_str}".strip()
    return date_str, time_str


def get_startup_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "MultiSnap.lnk"


def is_startup_enabled() -> bool:
    return get_startup_shortcut_path().exists()


def set_startup_enabled(enabled: bool) -> bool:
    lnk = get_startup_shortcut_path()
    try:
        if not enabled:
            if lnk.exists():
                lnk.unlink()
            return True

        if getattr(sys, "frozen", False):
            target_path = str(Path(sys.executable).resolve())
            arguments = "--hidden"
        else:
            pythonw = Path(sys.executable)
            if pythonw.name.lower() == "python.exe":
                candidate = pythonw.with_name("pythonw.exe")
                if candidate.exists():
                    pythonw = candidate
            target_path = str(pythonw)
            arguments = f'"{Path(__file__).resolve()}" --hidden'

        workdir = str(BASE_DIR)
        # Bundled resources are extracted to a temporary directory on each run.
        icon_source = target_path if getattr(sys, "frozen", False) else ICON_ICO_PATH
        icon_loc = f"{icon_source},0"
        ps_cmd = (
            f'$w=New-Object -ComObject WScript.Shell;'
            f'$s=$w.CreateShortcut("{lnk}");'
            f'$s.TargetPath="{target_path}";'
            f'$s.Arguments=\'{arguments}\';'
            f'$s.WorkingDirectory="{workdir}";'
            f'$s.IconLocation="{icon_loc}";'
            f'$s.Description="MultiSnap - Coklu Ekran Goruntusu Araci";'
            f'$s.Save()'
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            check=True,
            creationflags=0x08000000,
        )
        return lnk.exists()
    except Exception:
        log_info(f"Baslangic kisayolu hatasi:\n{traceback.format_exc()}")
        return False


# ---------------------------------------------------------------------------
# 6. Single-Instance Kilidi & UI Goster Sinyali
# ---------------------------------------------------------------------------
def acquire_single_instance() -> bool:
    global _MUTEX_HANDLE, _SHOW_UI_EVENT
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = wintypes.HANDLE

    _SHOW_UI_EVENT = kernel32.CreateEventW(None, False, False, SHOW_UI_EVENT_NAME)
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return False
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _MUTEX_HANDLE = handle
    return True


def signal_existing_instance_show_ui() -> None:
    try:
        kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.OpenEventW.restype = wintypes.HANDLE
        ev = kernel32.OpenEventW(0x0002, False, SHOW_UI_EVENT_NAME)
        if ev:
            kernel32.SetEvent(ev)
            kernel32.CloseHandle(ev)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 7. Pano (Clipboard) & Otomatik Coklu Yapistirma
# ---------------------------------------------------------------------------
def _set_clipboard_global(cf_format: int, data: bytes) -> bool:
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE

    hmem = kernel32.GlobalAlloc(GHND, len(data))
    if not hmem:
        return False
    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        kernel32.GlobalFree(hmem)
        return False
    ctypes.memmove(ptr, data, len(data))
    kernel32.GlobalUnlock(hmem)
    if not user32.SetClipboardData(cf_format, hmem):
        kernel32.GlobalFree(hmem)
        return False
    return True


def copy_single_image_to_clipboard(path: Path, *, image_only=False) -> bool:
    if not path.exists():
        return False
    resolved = str(path.resolve())
    dropfiles_header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    file_list = (resolved + "\0\0").encode("utf-16-le")
    hdrop_data = dropfiles_header + file_list

    dib_data: bytes | None = None
    try:
        with Image.open(resolved) as img:
            buf = BytesIO()
            img.convert("RGB").save(buf, format="BMP")
            dib_data = buf.getvalue()[14:]
    except Exception:
        dib_data = None

    if image_only and dib_data is None:
        return False
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL

    for _ in range(10):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                ok_hdrop = not image_only and _set_clipboard_global(CF_HDROP, hdrop_data)
                ok_dib = _set_clipboard_global(CF_DIB, dib_data) if dib_data is not None else False
                return ok_hdrop or ok_dib
            finally:
                user32.CloseClipboard()
        time.sleep(0.03)
    return False


def _clipboard_still_holds(path: Path) -> bool:
    expected = str(path.resolve()).lower()
    if not user32.IsClipboardFormatAvailable(CF_HDROP):
        return False
    for _ in range(5):
        if user32.OpenClipboard(None):
            try:
                user32.GetClipboardData.argtypes = [wintypes.UINT]
                user32.GetClipboardData.restype = wintypes.HANDLE
                hdrop = user32.GetClipboardData(CF_HDROP)
                if not hdrop:
                    return False
                shell32 = ctypes.windll.shell32
                shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
                shell32.DragQueryFileW.restype = wintypes.UINT
                count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                if count != 1:
                    return False
                buf = ctypes.create_unicode_buffer(1024)
                shell32.DragQueryFileW(hdrop, 0, buf, 1024)
                return buf.value.lower() == expected
            finally:
                user32.CloseClipboard()
        time.sleep(0.02)
    return True


def _cancel_paste_queue() -> None:
    _PASTE_QUEUE_CANCEL.set()


def _is_key_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def _send_ctrl_v() -> int:
    """Aktif pencereye 64-bit uyumlu (40 byte) Win32 SendInput Ctrl+V gonderir."""
    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]

    events = (INPUT * 4)(
        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(VK_CONTROL, 0, 0, 0, 0)),
        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(VK_V, 0, 0, 0, 0)),
        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(VK_V, 0, KEYEVENTF_KEYUP, 0, 0)),
        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0, 0)),
    )
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    sent = int(user32.SendInput(4, events, ctypes.sizeof(INPUT)))
    if sent != 4:
        log_info(f"SendInput eksik dondu: sent={sent} sizeof(INPUT)={ctypes.sizeof(INPUT)} err={ctypes.GetLastError()}")
    return sent


def start_sequential_paste_queue(paths: list[Path], auto_chain: bool = True, delay_ms: int = 350) -> int:
    valid_paths = [p.resolve() for p in paths if p.exists()]
    if not valid_paths:
        return 0

    with _PASTE_QUEUE_LOCK:
        global _PASTE_QUEUE_CANCEL
        _PASTE_QUEUE_CANCEL.set()
        cancel_ev = threading.Event()
        _PASTE_QUEUE_CANCEL = cancel_ev

    if not copy_single_image_to_clipboard(valid_paths[0]):
        return 0

    if len(valid_paths) == 1:
        log_info(f"Pano hazir: 1/1 ({valid_paths[0].name})")
        return 1

    delay_sec = max(0.1, float(delay_ms) / 1000.0)
    log_info(f"Yapistirma kuyrugu hazir (auto={auto_chain}): 1/{len(valid_paths)} ({valid_paths[0].name})")

    def worker() -> None:
        while not cancel_ev.is_set() and _is_key_down(VK_V):
            time.sleep(0.02)

        if auto_chain:
            triggered = False
            while not cancel_ev.is_set():
                if _is_key_down(VK_CONTROL) and _is_key_down(VK_V):
                    triggered = True
                    break
                time.sleep(0.015)

            if not triggered or cancel_ev.is_set():
                return

            deadline = time.monotonic() + 1.5
            while not cancel_ev.is_set() and (_is_key_down(VK_V) or _is_key_down(VK_CONTROL)):
                if time.monotonic() > deadline:
                    break
                time.sleep(0.015)
            if cancel_ev.is_set():
                return

            time.sleep(delay_sec)
            for idx in range(1, len(valid_paths)):
                if cancel_ev.is_set():
                    return
                if not _clipboard_still_holds(valid_paths[idx - 1]):
                    log_info("Pano icerigi degisti; otomatik yapistirma durduruldu.")
                    return
                next_path = valid_paths[idx]
                if not copy_single_image_to_clipboard(next_path):
                    return
                time.sleep(0.05)
                sent = _send_ctrl_v()
                log_info(f"Otomatik yapistirildi: {idx + 1}/{len(valid_paths)} ({next_path.name}, sent={sent})")
                if idx + 1 < len(valid_paths):
                    time.sleep(delay_sec)
            if not cancel_ev.is_set():
                log_info(f"Otomatik coklu yapistirma tamamlandi ({len(valid_paths)}/{len(valid_paths)}).")
        else:
            idx = 0
            while idx + 1 < len(valid_paths) and not cancel_ev.is_set():
                if _is_key_down(VK_CONTROL) and _is_key_down(VK_V):
                    while not cancel_ev.is_set() and _is_key_down(VK_V):
                        time.sleep(0.015)
                    if cancel_ev.is_set():
                        return
                    time.sleep(delay_sec)
                    if not _clipboard_still_holds(valid_paths[idx]):
                        return
                    idx += 1
                    copy_single_image_to_clipboard(valid_paths[idx])
                time.sleep(0.02)

    threading.Thread(target=worker, daemon=True).start()
    return len(valid_paths)


# ---------------------------------------------------------------------------
# 8. Monitor ve Sanal Ekran Geometrisi
# ---------------------------------------------------------------------------
class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


def get_monitors() -> list[dict]:
    monitors: list[dict] = []
    enum_proc_type = ctypes.WINFUNCTYPE(
        ctypes.c_int,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(RECT),
        wintypes.LPARAM,
    )

    def callback(hmon, hdc, lprc, dwdata):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            dx = wintypes.UINT(96)
            dy = wintypes.UINT(96)
            try:
                shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy))
            except Exception:
                pass
            r = mi.rcMonitor
            monitors.append(
                {
                    "device": mi.szDevice,
                    "primary": bool(mi.dwFlags & 1),
                    "left": int(r.left),
                    "top": int(r.top),
                    "right": int(r.right),
                    "bottom": int(r.bottom),
                    "width": int(r.right - r.left),
                    "height": int(r.bottom - r.top),
                    "dpi_x": int(dx.value),
                    "dpi_y": int(dy.value),
                }
            )
        return 1

    user32.EnumDisplayMonitors(None, None, enum_proc_type(callback), 0)
    monitors.sort(key=lambda m: (m["left"], m["top"]))
    return monitors


def get_virtual_screen_rect() -> dict:
    return {
        "left": int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN)),
        "top": int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN)),
        "width": int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)),
        "height": int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)),
    }


def capture_virtual_screen(rect: dict) -> Image.Image:
    with mss.MSS() as sct:
        shot = sct.grab(rect)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def get_hwnd(window: tk.Misc) -> int:
    window.update_idletasks()
    try:
        frame = window.wm_frame()
        if frame:
            hwnd = int(frame, 16)
            if hwnd:
                return hwnd
    except Exception:
        pass
    wid = window.winfo_id()
    parent = user32.GetParent(wid)
    return int(parent if parent else wid)


def position_window_exact(window: tk.Misc, x: int, y: int, w: int, h: int) -> int:
    hwnd = get_hwnd(window)
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h, SWP_SHOWWINDOW)
    return hwnd


# ---------------------------------------------------------------------------
# 9. Coklu Secim Overlay Oturumu (Canli Crop/Boyut + Sag Ust ⋮ Menusu + HUD)
# ---------------------------------------------------------------------------
HANDLE_CURSORS: dict[str, str] = {
    "nw": "size_nw_se",
    "se": "size_nw_se",
    "ne": "size_ne_sw",
    "sw": "size_ne_sw",
    "n": "size_ns",
    "s": "size_ns",
    "e": "size_we",
    "w": "size_we",
}


class CaptureOverlaySession:
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.monitors = get_monitors()
        self.vrect = get_virtual_screen_rect()
        if not self.monitors or self.vrect["width"] <= 0 or self.vrect["height"] <= 0:
            raise RuntimeError("Monitor geometrisi okunamadi.")

        self.raw_img = capture_virtual_screen(self.vrect)
        self.dim_img = ImageEnhance.Brightness(self.raw_img).enhance(0.55)

        out_root = get_output_root(self.cfg)
        out_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.session_dir = out_root / stamp
        suffix = 2
        while self.session_dir.exists():
            self.session_dir = out_root / f"{stamp}_{suffix}"
            suffix += 1

        self.shots: list[dict] = []
        self.active_shot: dict | None = None
        self.closed = False
        self._suppress_auto_open_folder = False
        self._post_close_action = None

        # Etkilesim durumu: None | "new" | "resize" | "move"
        self.drag_mode: str | None = None
        self.drag_monitor_idx: int | None = None
        self.drag_start_local: tuple[int, int] | None = None
        self.drag_shot: dict | None = None
        self.drag_handle: str | None = None
        self.drag_orig_box: tuple[int, int, int, int] | None = None

        self.temp_rect_id: int | None = None
        self.temp_clear_id: int | None = None
        self.temp_size_id: int | None = None
        self.temp_crop_photo: ImageTk.PhotoImage | None = None
        self.temp_size_photo: ImageTk.PhotoImage | None = None

        self.photos: list[ImageTk.PhotoImage] = []
        self.hud_photos: list[ImageTk.PhotoImage] = []
        self.hud_item_ids: list[int] = []
        self.hud_bulk_rects: list[tuple[int, int, int, int] | None] = []
        self.hud_bulk_hovered = False
        self.hud_note_job: str | None = None
        self.dots_photos: list[ImageTk.PhotoImage] = []
        self.dots_hover_photos: list[ImageTk.PhotoImage] = []
        self._hovered_dots_shot: dict | None = None
        self.windows: list[tk.Misc] = []
        self.canvases: list[tk.Canvas] = []
        self.monitor_raw_slices: list[Image.Image] = []

        self.root = tk.Tk()
        self.root.withdraw()
        self._build_windows()

    @property
    def shot_count(self) -> int:
        return len(self.shots)

    @property
    def saved_paths(self) -> list[Path]:
        return [s["path"] for s in self.shots if s["path"].exists()]

    def _build_windows(self) -> None:
        vx = self.vrect["left"]
        vy = self.vrect["top"]
        hud_pil, bulk_rel = render_overlay_hud_capsule(0)
        dots_pil = render_dots_pill(False)
        dots_hov_pil = render_dots_pill(True)

        focus_hwnd = None
        for idx, mon in enumerate(self.monitors):
            win: tk.Misc = self.root if idx == 0 else tk.Toplevel(self.root)
            win.title("MultiSnap Overlay")
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.configure(bg="#000000", highlightthickness=0, bd=0)

            mx = mon["left"] - vx
            my = mon["top"] - vy
            mw = mon["width"]
            mh = mon["height"]

            raw_slice = self.raw_img.crop((mx, my, mx + mw, my + mh))
            dim_slice = self.dim_img.crop((mx, my, mx + mw, my + mh))
            dim_photo = ImageTk.PhotoImage(dim_slice, master=win)
            self.monitor_raw_slices.append(raw_slice)
            self.photos.append(dim_photo)
            self.dots_photos.append(ImageTk.PhotoImage(dots_pil, master=win))
            self.dots_hover_photos.append(ImageTk.PhotoImage(dots_hov_pil, master=win))

            canvas = tk.Canvas(
                win, width=mw, height=mh, highlightthickness=0, bd=0, bg="#000000", cursor="crosshair"
            )
            canvas.pack(fill="both", expand=True)
            canvas.create_image(0, 0, image=dim_photo, anchor="nw")

            hud_photo = ImageTk.PhotoImage(hud_pil, master=win)
            self.hud_photos.append(hud_photo)
            hud_id = canvas.create_image(mw // 2, 20, image=hud_photo, anchor="n")
            self.hud_item_ids.append(hud_id)
            self.hud_bulk_rects.append(self._map_hud_bulk_rect(mw, hud_pil.width, bulk_rel))

            canvas.bind("<ButtonPress-1>", lambda e, i=idx: self._on_press(e, i))
            canvas.bind("<B1-Motion>", lambda e, i=idx: self._on_drag(e, i))
            canvas.bind("<ButtonRelease-1>", lambda e, i=idx: self._on_release(e, i))
            canvas.bind("<Motion>", lambda e, i=idx: self._on_hover(e, i))
            canvas.bind("<ButtonPress-3>", lambda e, i=idx: self._on_right_click(e, i))
            canvas.bind("<Enter>", lambda e, w=win: self._soft_focus(w))

            win.bind("<Escape>", lambda e: self._finish())
            win.bind("<Delete>", lambda e: self._delete_active_shot())

            win.deiconify()
            hwnd = position_window_exact(win, mon["left"], mon["top"], mw, mh)
            if mon["primary"] or focus_hwnd is None:
                focus_hwnd = hwnd

            self.windows.append(win)
            self.canvases.append(canvas)

        if focus_hwnd:
            try:
                user32.SetForegroundWindow(focus_hwnd)
            except Exception:
                pass
        for w in self.windows:
            try:
                w.focus_force()
            except Exception:
                pass

    def _soft_focus(self, win: tk.Misc) -> None:
        try:
            win.focus_force()
        except Exception:
            pass

    def _set_topmost(self, state: bool) -> None:
        for w in self.windows:
            try:
                w.attributes("-topmost", state)
            except Exception:
                pass

    def _map_hud_bulk_rect(
        self, mon_w: int, hud_w: int, bulk_rel: tuple[int, int, int, int] | None
    ) -> tuple[int, int, int, int] | None:
        if not bulk_rel:
            return None
        ox = (mon_w - hud_w) // 2
        oy = 20
        return (ox + bulk_rel[0], oy + bulk_rel[1], ox + bulk_rel[2], oy + bulk_rel[3])

    def _update_hud(self, status_note: str | None = None) -> None:
        hud_pil, bulk_rel = render_overlay_hud_capsule(
            self.shot_count, status_note=status_note, bulk_hovered=self.hud_bulk_hovered
        )
        for idx, canvas in enumerate(self.canvases):
            photo = ImageTk.PhotoImage(hud_pil, master=self.windows[idx])
            self.hud_photos[idx] = photo
            canvas.itemconfigure(self.hud_item_ids[idx], image=photo)
            canvas.tag_raise(self.hud_item_ids[idx])
            self.hud_bulk_rects[idx] = self._map_hud_bulk_rect(self.monitors[idx]["width"], hud_pil.width, bulk_rel)

    def _flash_hud_note(self, note: str, ms: int = 1600) -> None:
        if self.hud_note_job is not None:
            try:
                self.root.after_cancel(self.hud_note_job)
            except Exception:
                pass
        self._update_hud(status_note=note)
        self.hud_note_job = self.root.after(ms, lambda: self._update_hud(status_note=None))

    def _clear_temp(self) -> None:
        if self.drag_monitor_idx is None:
            return
        canvas = self.canvases[self.drag_monitor_idx]
        for item_id in (self.temp_clear_id, self.temp_rect_id, self.temp_size_id):
            if item_id is not None:
                canvas.delete(item_id)
        self.temp_clear_id = self.temp_rect_id = self.temp_size_id = None
        self.temp_crop_photo = self.temp_size_photo = None

    def _shot_handle_points(self, shot: dict) -> dict[str, tuple[int, int]]:
        l, t, r, b = shot["left"], shot["top"], shot["right"], shot["bottom"]
        mx, my = (l + r) // 2, (t + b) // 2
        return {
            "nw": (l, t), "n": (mx, t), "ne": (r, t),
            "w": (l, my),               "e": (r, my),
            "sw": (l, b), "s": (mx, b), "se": (r, b),
        }

    def _hit_test(self, x: int, y: int, monitor_idx: int) -> tuple[str, dict | None, str | None]:
        """Tiklama/hover noktasini kontrol eder: ('hud_bulk'|'dots'|'handle'|'body'|'empty', shot, handle_name)."""
        brect = self.hud_bulk_rects[monitor_idx] if monitor_idx < len(self.hud_bulk_rects) else None
        if brect and brect[0] <= x <= brect[2] and brect[1] <= y <= brect[3]:
            return "hud_bulk", None, None

        mon_shots = [s for s in self.shots if s["monitor_idx"] == monitor_idx]
        # Once aktif kutuyu, sonra digerlerini sondan basa tara
        ordered = [s for s in reversed(mon_shots) if s is not self.active_shot]
        if self.active_shot and self.active_shot["monitor_idx"] == monitor_idx:
            ordered.insert(0, self.active_shot)

        for shot in ordered:
            dl, dt, dr, db = shot["dots_rect"]
            if dl <= x <= dr and dt <= y <= db:
                return "dots", shot, None

        for shot in ordered:
            for hname, (hx, hy) in self._shot_handle_points(shot).items():
                if abs(x - hx) <= 8 and abs(y - hy) <= 8:
                    return "handle", shot, hname

        for shot in ordered:
            if shot["left"] <= x <= shot["right"] and shot["top"] <= y <= shot["bottom"]:
                return "body", shot, None

        return "empty", None, None

    def _render_shot(self, shot: dict, save_to_disk: bool = True) -> None:
        m_idx = shot["monitor_idx"]
        mon = self.monitors[m_idx]
        canvas = self.canvases[m_idx]
        win = self.windows[m_idx]

        # Eski canvas ogelerini sil
        for cid in shot["canvas_ids"]:
            canvas.delete(cid)
        shot["canvas_ids"].clear()
        shot["photo_refs"].clear()

        l, t, r, b = shot["left"], shot["top"], shot["right"], shot["bottom"]
        w, h = r - l, b - t
        crop_left = mon["left"] + l - self.vrect["left"]
        crop_top = mon["top"] + t - self.vrect["top"]
        crop_img = self.raw_img.crop((crop_left, crop_top, crop_left + w, crop_top + h))

        if save_to_disk:
            self.session_dir.mkdir(parents=True, exist_ok=True)
            crop_img.save(shot["path"], format="PNG")

        is_active = shot is self.active_shot
        outline_col = C_CYAN if is_active else C_GREEN

        saved_photo = ImageTk.PhotoImage(crop_img, master=win)
        badge_photo = ImageTk.PhotoImage(render_badge_circle(shot["num"], 26), master=win)
        shot["photo_refs"].extend([saved_photo, badge_photo])

        c_img = canvas.create_image(l, t, image=saved_photo, anchor="nw")
        c_rect = canvas.create_rectangle(l, t, r, b, outline=outline_col, width=2)
        shot["canvas_ids"].extend([c_img, c_rect])

        # Aktif secimde 8 crop/boyutlandirma tutamaci
        if is_active:
            hr = 4
            for _hname, (hx, hy) in self._shot_handle_points(shot).items():
                hid = canvas.create_rectangle(
                    hx - hr, hy - hr, hx + hr, hy + hr,
                    fill="#FFFFFF", outline=C_CYAN, width=2,
                )
                shot["canvas_ids"].append(hid)

        # Sol ust yesil sira numarasi rozeti
        bx = max(14, min(l, mon["width"] - 14))
        by = max(14, t)
        c_badge = canvas.create_image(bx, by, image=badge_photo, anchor="center")
        shot["canvas_ids"].append(c_badge)

        # Sag ust kosede simetrik uc nokta (⋮) dugmesi (sol ustteki (1) rozetiyle hizali)
        dots_w, dots_h = 28, 28
        raw_dcx = max(r, l + 42) if (r - l < 42) else r
        dcx = max(dots_w // 2 + 4, min(raw_dcx, mon["width"] - dots_w // 2 - 4))
        dcy = max(dots_h // 2 + 4, min(t, mon["height"] - dots_h // 2 - 4))
        dx, dy = dcx - dots_w // 2, dcy - dots_h // 2
        is_dots_hov = shot is self._hovered_dots_shot
        c_dots = canvas.create_image(
            dx, dy,
            image=self.dots_hover_photos[m_idx] if is_dots_hov else self.dots_photos[m_idx],
            anchor="nw",
        )
        shot["canvas_ids"].append(c_dots)
        shot["dots_id"] = c_dots
        shot["dots_rect"] = (dx, dy, dx + dots_w, dy + dots_h)

        # Aktif secimde kucuk boyut etiketi
        if is_active:
            pill_pil = render_size_pill(w, h)
            pill_photo = ImageTk.PhotoImage(pill_pil, master=win)
            shot["photo_refs"].append(pill_photo)
            px = max(pill_pil.width + 8, min(r, mon["width"] - 8))
            py = b + 8 if b + 36 < mon["height"] else max(8, t - 32)
            c_sz = canvas.create_image(px, py, image=pill_photo, anchor="ne")
            shot["canvas_ids"].append(c_sz)

        canvas.tag_raise(self.hud_item_ids[m_idx])

    def _set_active_shot(self, shot: dict | None) -> None:
        prev = self.active_shot
        if prev is shot:
            return
        self.active_shot = shot
        if prev and prev in self.shots:
            self._render_shot(prev, save_to_disk=False)
        if shot and shot in self.shots:
            self._render_shot(shot, save_to_disk=False)

    def _renumber_shots(self) -> None:
        for idx, s in enumerate(self.shots, start=1):
            old_path = s["path"]
            new_path = self.session_dir / f"{idx:02d}.png"
            s["num"] = idx
            if old_path != new_path and old_path.exists():
                try:
                    old_path.rename(new_path)
                except Exception:
                    pass
            s["path"] = new_path
            self._render_shot(s, save_to_disk=False)
        self._update_hud()

    def _delete_shot(self, shot: dict) -> None:
        if shot not in self.shots:
            return
        canvas = self.canvases[shot["monitor_idx"]]
        for cid in shot["canvas_ids"]:
            canvas.delete(cid)
        if shot["path"].exists():
            try:
                shot["path"].unlink()
            except Exception:
                pass
        self.shots.remove(shot)
        if self.active_shot is shot:
            self.active_shot = self.shots[-1] if self.shots else None
        self._renumber_shots()

    def _delete_active_shot(self) -> None:
        if self.active_shot:
            self._delete_shot(self.active_shot)

    def _open_shot_menu(self, shot: dict, x_root: int, y_root: int) -> None:
        self._set_active_shot(shot)
        m_idx = shot["monitor_idx"]
        win = self.windows[m_idx]
        mon = self.monitors[m_idx]
        bounds = (mon["left"], mon["top"], mon["right"], mon["bottom"])

        def do_copy():
            copy_single_image_to_clipboard(shot["path"])
            self._flash_hud_note(f"{shot['path'].name} kopyalandı")

        def do_resize():
            self._set_topmost(False)
            try:
                if open_resize_dialog(win, shot["path"]):
                    self._flash_hud_note(f"{shot['path'].name} boyutlandırıldı")
            finally:
                self._set_topmost(True)
                self._soft_focus(win)

        def do_save_as():
            self._set_topmost(False)
            try:
                if save_image_as_dialog(win, shot["path"]):
                    self._flash_hud_note("Farklı kaydedildi")
            finally:
                self._set_topmost(True)
                self._soft_focus(win)

        def do_email():
            p = shot["path"]
            self._suppress_auto_open_folder = True
            self._post_close_action = lambda path=p: share_via_email_with_attachment(path)
            self._finish()

        def do_gmail():
            p = shot["path"]
            self._suppress_auto_open_folder = True
            self._post_close_action = lambda path=p: share_via_gmail_web(path)
            self._finish()

        def do_reveal():
            p = shot["path"]
            self._suppress_auto_open_folder = True
            self._post_close_action = lambda path=p: reveal_in_explorer(path)
            self._finish()

        def do_copy_path():
            copy_text_to_clipboard(str(shot["path"].resolve()))
            self._flash_hud_note("Dosya yolu kopyalandı")

        items = [
            {"label": "Panoya Kopyala", "icon": "copy", "accent": True, "command": do_copy},
            {"label": "Boyutlandır (px)...", "icon": "crop", "command": do_resize},
            {"label": "Farklı Kaydet...", "icon": "save", "command": do_save_as},
            {"sep": True},
            {"label": "E-posta ile Paylaş", "icon": "mail", "command": do_email},
            {"label": "Gmail ile Paylaş", "icon": "share", "command": do_gmail},
            {"label": "Klasörde Göster", "icon": "folder", "command": do_reveal},
            {"label": "Dosya Yolunu Kopyala", "icon": "copy", "command": do_copy_path},
            {"sep": True},
            {"label": "Bu Seçimi Sil", "icon": "trash", "danger": True, "hint": "Del", "command": lambda s=shot: self._delete_shot(s)},
        ]
        FluentPopupMenu(win, items, x_root, y_root, bounds=bounds, title=f"Seçim #{shot['num']}  •  {shot['path'].name}")

    def _open_bulk_hud_menu(self, monitor_idx: int, x_root: int, y_root: int) -> None:
        if not self.shots:
            return
        win = self.windows[monitor_idx]
        mon = self.monitors[monitor_idx]
        bounds = (mon["left"], mon["top"], mon["right"], mon["bottom"])
        paths = self.saved_paths

        def do_email_all():
            ps = list(paths)
            self._suppress_auto_open_folder = True
            self._post_close_action = lambda files=ps: share_files_via_email(files)
            self._finish()

        def do_export_all():
            self._set_topmost(False)
            try:
                batch_export_images(win, paths)
            finally:
                self._set_topmost(True)
                self._soft_focus(win)

        def do_clear_all():
            for s in list(self.shots):
                self._delete_shot(s)

        items = [
            {"label": f"Tümünü Ctrl+V ile Yapıştırmaya Hazırla ({len(paths)})", "icon": "copy", "accent": True, "command": self._finish},
            {"label": f"Tümünü E-posta ile Paylaş ({len(paths)} görsel)", "icon": "mail", "command": do_email_all},
            {"label": "Tümünü Klasöre Dışa Aktar...", "icon": "save", "command": do_export_all},
            {"sep": True},
            {"label": "Tüm Seçimleri Temizle", "icon": "trash", "danger": True, "command": do_clear_all},
        ]
        FluentPopupMenu(win, items, x_root, y_root, bounds=bounds, title=f"Toplu İşlem  •  {len(paths)} seçim")

    def _set_hovered_dots(self, shot: dict | None) -> None:
        if self._hovered_dots_shot is shot:
            return
        prev = self._hovered_dots_shot
        self._hovered_dots_shot = shot
        if prev and prev in self.shots and prev.get("dots_id"):
            m_i = prev["monitor_idx"]
            self.canvases[m_i].itemconfigure(prev["dots_id"], image=self.dots_photos[m_i])
        if shot and shot in self.shots and shot.get("dots_id"):
            m_i = shot["monitor_idx"]
            self.canvases[m_i].itemconfigure(shot["dots_id"], image=self.dots_hover_photos[m_i])

    def _on_hover(self, event: tk.Event, monitor_idx: int) -> None:
        if self.drag_mode is not None:
            return
        kind, shot, hname = self._hit_test(event.x, event.y, monitor_idx)
        canvas = self.canvases[monitor_idx]

        # HUD Toplu hover efekti
        want_bulk_hov = kind == "hud_bulk"
        if want_bulk_hov != self.hud_bulk_hovered:
            self.hud_bulk_hovered = want_bulk_hov
            self._update_hud()

        # ⋮ hover efekti
        self._set_hovered_dots(shot if kind == "dots" else None)

        if kind in ("dots", "hud_bulk"):
            canvas.configure(cursor="hand2")
        elif kind == "handle" and hname:
            canvas.configure(cursor=HANDLE_CURSORS.get(hname, "crosshair"))
        elif kind == "body":
            canvas.configure(cursor="fleur")
        else:
            canvas.configure(cursor="crosshair")

    def _on_right_click(self, event: tk.Event, monitor_idx: int) -> None:
        FluentPopupMenu.close_active()
        kind, shot, _h = self._hit_test(event.x, event.y, monitor_idx)
        if shot is not None and kind in ("dots", "handle", "body"):
            self._open_shot_menu(shot, event.x_root, event.y_root)
        else:
            self._finish()

    def _on_press(self, event: tk.Event, monitor_idx: int) -> None:
        FluentPopupMenu.close_active()
        self._clear_temp()
        mon = self.monitors[monitor_idx]
        x = max(0, min(event.x, mon["width"]))
        y = max(0, min(event.y, mon["height"]))

        kind, shot, hname = self._hit_test(x, y, monitor_idx)
        if kind == "hud_bulk":
            self._open_bulk_hud_menu(monitor_idx, event.x_root, event.y_root + 12)
            return

        if kind == "dots" and shot is not None:
            self._open_shot_menu(shot, event.x_root + 6, event.y_root + 6)
            return

        self.drag_monitor_idx = monitor_idx
        self.drag_start_local = (x, y)

        if kind == "handle" and shot is not None and hname is not None:
            self._set_active_shot(shot)
            self.drag_mode = "resize"
            self.drag_shot = shot
            self.drag_handle = hname
            self.drag_orig_box = (shot["left"], shot["top"], shot["right"], shot["bottom"])
            return

        if kind == "body" and shot is not None:
            self._set_active_shot(shot)
            self.drag_mode = "move"
            self.drag_shot = shot
            self.drag_orig_box = (shot["left"], shot["top"], shot["right"], shot["bottom"])
            return

        # Bos alandan yeni secim baslat
        self.drag_mode = "new"
        self.drag_shot = None

    def _on_drag(self, event: tk.Event, monitor_idx: int) -> None:
        if self.drag_monitor_idx != monitor_idx or self.drag_start_local is None:
            return
        mon = self.monitors[monitor_idx]
        canvas = self.canvases[monitor_idx]
        x0, y0 = self.drag_start_local
        x1 = max(0, min(event.x, mon["width"]))
        y1 = max(0, min(event.y, mon["height"]))

        if self.drag_mode == "new":
            left, right = min(x0, x1), max(x0, x1)
            top, bottom = min(y0, y1), max(y0, y1)
            w, h = right - left, bottom - top
            self._clear_temp()
            if w < 2 or h < 2:
                return
            crop_preview = self.monitor_raw_slices[monitor_idx].crop((left, top, right, bottom))
            self.temp_crop_photo = ImageTk.PhotoImage(crop_preview, master=self.windows[monitor_idx])
            self.temp_clear_id = canvas.create_image(left, top, image=self.temp_crop_photo, anchor="nw")
            self.temp_rect_id = canvas.create_rectangle(left, top, right, bottom, outline=C_CYAN, width=2)

            pill_pil = render_size_pill(w, h)
            self.temp_size_photo = ImageTk.PhotoImage(pill_pil, master=self.windows[monitor_idx])
            px = max(pill_pil.width + 8, min(right, mon["width"] - 8))
            py = bottom + 8 if bottom + 36 < mon["height"] else max(8, top - 32)
            self.temp_size_id = canvas.create_image(px, py, image=self.temp_size_photo, anchor="ne")
            return

        if self.drag_mode == "resize" and self.drag_shot and self.drag_orig_box and self.drag_handle:
            l, t, r, b = self.drag_orig_box
            hname = self.drag_handle
            if "w" in hname:
                l = min(x1, r - MIN_SELECTION_PX)
            if "e" in hname:
                r = max(x1, l + MIN_SELECTION_PX)
            if "n" in hname:
                t = min(y1, b - MIN_SELECTION_PX)
            if "s" in hname:
                b = max(y1, t + MIN_SELECTION_PX)
            self.drag_shot["left"] = max(0, l)
            self.drag_shot["top"] = max(0, t)
            self.drag_shot["right"] = min(mon["width"], r)
            self.drag_shot["bottom"] = min(mon["height"], b)
            self._render_shot(self.drag_shot, save_to_disk=False)
            return

        if self.drag_mode == "move" and self.drag_shot and self.drag_orig_box:
            ol, ot, or_, ob = self.drag_orig_box
            bw, bh = or_ - ol, ob - ot
            dx, dy = x1 - x0, y1 - y0
            nl = max(0, min(mon["width"] - bw, ol + dx))
            nt = max(0, min(mon["height"] - bh, ot + dy))
            self.drag_shot["left"] = nl
            self.drag_shot["top"] = nt
            self.drag_shot["right"] = nl + bw
            self.drag_shot["bottom"] = nt + bh
            self._render_shot(self.drag_shot, save_to_disk=False)

    def _on_release(self, event: tk.Event, monitor_idx: int) -> None:
        if self.drag_monitor_idx != monitor_idx or self.drag_start_local is None:
            return
        mon = self.monitors[monitor_idx]
        x0, y0 = self.drag_start_local
        x1 = max(0, min(event.x, mon["width"]))
        y1 = max(0, min(event.y, mon["height"]))

        mode = self.drag_mode
        shot = self.drag_shot
        self._clear_temp()
        self.drag_mode = None
        self.drag_monitor_idx = None
        self.drag_start_local = None
        self.drag_shot = None
        self.drag_handle = None
        self.drag_orig_box = None

        if mode in ("resize", "move") and shot is not None:
            self._render_shot(shot, save_to_disk=True)
            return

        if mode == "new":
            left, right = min(x0, x1), max(x0, x1)
            top, bottom = min(y0, y1), max(y0, y1)
            if (right - left) < MIN_SELECTION_PX or (bottom - top) < MIN_SELECTION_PX:
                return

            num = len(self.shots) + 1
            new_shot = {
                "num": num,
                "monitor_idx": monitor_idx,
                "left": left,
                "top": top,
                "right": right,
                "bottom": bottom,
                "path": self.session_dir / f"{num:02d}.png",
                "canvas_ids": [],
                "photo_refs": [],
                "dots_rect": (0, 0, 0, 0),
            }
            self.shots.append(new_shot)
            prev_active = self.active_shot
            self.active_shot = new_shot
            if prev_active and prev_active in self.shots:
                self._render_shot(prev_active, save_to_disk=False)
            self._render_shot(new_shot, save_to_disk=True)
            self._update_hud()

    def _finish(self) -> None:
        if self.closed:
            return
        self.closed = True
        FluentPopupMenu.close_active()
        for w in self.windows:
            try:
                w.destroy()
            except Exception:
                pass
        try:
            paths = self.saved_paths
            if paths and self.session_dir.exists():
                if self._post_close_action is None:
                    start_sequential_paste_queue(
                        paths,
                        auto_chain=bool(self.cfg.get("auto_chain_paste", True)),
                        delay_ms=int(self.cfg.get("paste_delay_ms", 350)),
                    )
                if not self._suppress_auto_open_folder and self.cfg.get("open_folder_on_exit", True):
                    os.startfile(str(self.session_dir))
            elif self.session_dir.exists() and not any(self.session_dir.iterdir()):
                self.session_dir.rmdir()
        except Exception:
            log_info(f"Oturum cikis hatasi:\n{traceback.format_exc()}")

        if callable(self._post_close_action):
            try:
                self._post_close_action()
            except Exception:
                log_info(f"Paylasim aksiyonu hatasi:\n{traceback.format_exc()}")

    def run(self) -> None:
        try:
            self.root.mainloop()
        except Exception:
            log_info(f"Overlay mainloop hatasi:\n{traceback.format_exc()}")
        finally:
            if not self.closed:
                self._finish()


# ---------------------------------------------------------------------------
# 10. MultiSnap Kontrol Merkezi (Fluent Dark Galeri & Ayarlar)
# ---------------------------------------------------------------------------
def preview_filename(row, name, size=12):
    """Keep the thumbnail in charge of card width, even for long filenames."""
    font = tkfont.Font(root=row, family="Segoe UI Semibold", size=-size)
    label = tk.Label(row, width=1, anchor="w", bg=C_BG, fg=C_TEXT, font=font, padx=0)
    label.pack(side="left", fill="x", expand=True)
    tip = None

    def fit(event):
        available = event.width - 2
        text = name
        if font.measure(name) > available:
            suffix = "…" + Path(name).suffix
            if font.measure(suffix) > available:
                suffix = "…"
            lo, hi = 0, len(name)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if font.measure(name[:mid] + suffix) <= available:
                    lo = mid
                else:
                    hi = mid - 1
            text = name[:lo] + suffix
        label.configure(text=text)

    def hide(_event):
        nonlocal tip
        if tip is not None:
            tip.destroy()
            tip = None

    def show(_event):
        nonlocal tip
        if tip is not None or label.cget("text") == name:
            return
        tip = tk.Toplevel(label)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=name, bg=C_CARD, fg=C_TEXT, font=font, wraplength=360,
                 justify="left", padx=9, pady=5).pack()
        tip.update_idletasks()
        x = min(label.winfo_rootx(), row.winfo_toplevel().winfo_rootx()
                + row.winfo_toplevel().winfo_width() - tip.winfo_reqwidth() - 8)
        y = label.winfo_rooty() - tip.winfo_reqheight() - 4
        tip.geometry(f"+{x}+{y}")

    label.bind("<Configure>", fit)
    label.bind("<Enter>", show)
    label.bind("<Leave>", hide)
    label.bind("<ButtonPress>", hide)
    return label


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def list_session_images(session_dir: Path) -> list[Path]:
    if not session_dir.exists() or not session_dir.is_dir():
        return []
    return sorted(
        [p for p in session_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS],
        key=lambda p: p.name.lower(),
    )


PREVIEW_BASE_PX = 192
PREVIEW_MIN_PX = 128
PREVIEW_MAX_PX = 400
PREVIEW_PRESETS: list[tuple[str, int, int, int, int]] = [
    ("Kompakt", 70, 136, 4, 2),
    ("Normal", 100, 192, 3, 2),
    ("Büyük", 140, 272, 2, 2),
    ("Geniş", 180, 352, 2, 1),
]


def preview_px_to_pct(px: int) -> int:
    for _label, pct, p_px, _c, _r in PREVIEW_PRESETS:
        if abs(px - p_px) <= 4:
            return pct
    return max(50, min(220, round(px * 100 / PREVIEW_BASE_PX)))


def preview_pct_to_px(pct: int) -> int:
    return max(PREVIEW_MIN_PX, min(PREVIEW_MAX_PX, round(pct * PREVIEW_BASE_PX / 100)))


_LAYOUT_CARD_CACHE: dict[tuple, Image.Image] = {}


def render_layout_preview_card(
    label: str,
    pct: int,
    cols: int,
    rows: int,
    state: str = "idle",
    w: int = 142,
    h: int = 90,
) -> Image.Image:
    """2x supersampled, onbellekli tam koyu cam yerlesim onizleme karti (tek Canvas icin)."""
    ckey = (label, pct, cols, rows, state, w, h)
    cached = _LAYOUT_CARD_CACHE.get(ckey)
    if cached is not None:
        return cached

    s = 2
    W, H = w * s, h * s
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    active = state == "active"
    hovered = state == "hover"

    card_bg = "#132927" if active else ("#182233" if hovered else "#0E1420")
    card_rim = "#45B89A" if active else ("#364B6B" if hovered else "#1E2A3C")
    d.rounded_rectangle(
        [1, 1, W - 2, H - 2],
        radius=10 * s,
        fill=_rgba(card_bg),
        outline=_rgba(card_rim),
        width=s,
    )

    vx0, vy0, vx1, vy1 = 8 * s, 7 * s, W - 8 * s, 63 * s
    vp_border = "#2B6B5C" if active else ("#2B3A52" if hovered else "#1E2A3C")
    d.rounded_rectangle(
        [vx0, vy0, vx1, vy1],
        radius=7 * s,
        fill=_rgba("#0B1018"),
        outline=_rgba(vp_border),
        width=max(1, s - 1),
    )

    pad_x = 7 * s
    pad_y = 6 * s
    gap_x = 5 * s
    gap_y = 5 * s
    stub_h = 3 * s
    stub_gap = 2 * s

    cell_w = ((vx1 - vx0) - pad_x * 2 - gap_x * (cols - 1)) // cols
    cell_h = ((vy1 - vy0) - pad_y * 2 - gap_y * (rows - 1)) // rows
    card_h = max(6 * s, cell_h - stub_h - stub_gap)

    for r in range(rows):
        for c in range(cols):
            x0 = vx0 + pad_x + c * (cell_w + gap_x)
            y0 = vy0 + pad_y + r * (cell_h + gap_y)
            x1 = x0 + cell_w
            y1 = y0 + card_h
            is_first = r == 0 and c == 0
            if active:
                fill_col = "#1D3E3A" if is_first else "#173230"
                rim_col = "#45B89A" if is_first else "#2B5C51"
                stub_col = "#6ADAB5" if is_first else "#4E7970"
            elif hovered:
                fill_col = "#222F44" if is_first else "#1A2434"
                rim_col = "#3C5272" if is_first else "#2D3D56"
                stub_col = "#6F83A0" if is_first else "#52647D"
            else:
                fill_col = "#1A2434" if is_first else "#151E2C"
                rim_col = "#2D3D56" if is_first else "#243147"
                stub_col = "#5E738E" if is_first else "#45556D"

            d.rounded_rectangle(
                [x0, y0, x1, y1],
                radius=3 * s,
                fill=_rgba(fill_col),
                outline=_rgba(rim_col),
                width=max(1, s - 1),
            )
            stub_w = max(8 * s, int(cell_w * (0.64 if (r + c) % 2 == 0 else 0.48)))
            sy0 = y1 + stub_gap
            d.rounded_rectangle([x0 + s, sy0, min(x1 - s, x0 + stub_w), sy0 + stub_h], radius=s, fill=_rgba(stub_col))

    f_name = _pil_font(12 * s, bold=True)
    f_pct = _pil_font(11 * s, bold=True)
    title_col = "#82EBC7" if active else C_TEXT
    pct_col = "#6ADAB5" if active else "#8EA0B8"
    pct_text = f"%{pct}"
    pct_box = d.textbbox((0, 0), pct_text, font=f_pct)
    pct_w = pct_box[2] - pct_box[0]

    d.text((10 * s, 69 * s), label, fill=_rgba(title_col), font=f_name)
    d.text((W - 10 * s - pct_w, 70 * s), pct_text, fill=_rgba(pct_col), font=f_pct)

    out = img.resize((w, h), Image.Resampling.LANCZOS)
    _LAYOUT_CARD_CACHE[ckey] = out
    return out


class MultiSnapControlUI:
    def __init__(self, app: "MultiSnapApp") -> None:
        self.app = app
        self.ui_refs: list[ImageTk.PhotoImage] = []
        self.thumb_refs: list[ImageTk.PhotoImage] = []
        self.sessions: list[Path] = []
        self.session_row_widgets: list[tuple[tk.Frame, tk.Frame, Path]] = []
        self.selected_session: Path | None = None
        self.selected_images: set[Path] = set()
        self.card_widgets: dict[Path, tuple[tk.Frame, tk.Label]] = {}
        self.current_tab = "gallery"
        self.action = "hide"  # "hide" | "quit" | "capture"
        self._last_grid_cols = 0
        self._preview_width = 0
        self._resize_job = None
        self._toast_frame: tk.Frame | None = None
        self._toast_job: str | None = None
        self._drag: dict | None = None
        self._drag_session_panel_temp = False
        self.vault_back_btn: RoundedButton | None = None
        self._preview_popover: tk.Toplevel | None = None
        self.preview_size_btn: RoundedButton | None = None
        self.vault_preview_btn: RoundedButton | None = None

        self.root = tk.Tk()
        self.root.title("MultiSnap")
        self.root.geometry("1140x700")
        self.root.minsize(960, 580)
        self.root.configure(bg=C_BG)
        self.root.protocol("WM_DELETE_WINDOW", self._hide_to_bg)
        self._build_layout()
        apply_window_icon_everywhere(self.root)
        apply_win11_dark_chrome(self.root, caption_hex=C_SIDEBAR, border_hex=C_BORDER)
        self.root.bind("<Escape>", lambda _e: (self._cancel_drag(), self._close_preview_popover()), add="+")
        self._show_tab("gallery")

    # ---------------------- Ana Iskelet ----------------------
    def _build_layout(self) -> None:
        # Sol kenar cubugu
        sidebar = tk.Frame(self.root, bg=C_SIDEBAR, width=222)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        # Ince dikey ayirici
        tk.Frame(self.root, bg=C_BORDER, width=1).pack(side="left", fill="y")

        # Marka alani
        brand = tk.Frame(sidebar, bg=C_SIDEBAR, padx=20, pady=20)
        brand.pack(fill="x")
        icon_src = ICON_TILE_32_PATH
        if icon_src.exists():
            try:
                ico = Image.open(icon_src).convert("RGBA").resize((28, 28), Image.Resampling.LANCZOS)
                ref = ImageTk.PhotoImage(ico, master=self.root)
                self.ui_refs.append(ref)
                tk.Label(brand, image=ref, bg=C_SIDEBAR).pack(side="left", padx=(0, 10))
            except Exception:
                pass
        brand_txt = tk.Frame(brand, bg=C_SIDEBAR)
        brand_txt.pack(side="left")
        tk.Label(brand_txt, text="MultiSnap", bg=C_SIDEBAR, fg=C_TEXT, font=("Segoe UI Semibold", -20)).pack(anchor="w")
        self.sidebar_status = tk.Label(brand_txt, text="●  Hazır", bg=C_SIDEBAR, fg=C_GREEN, font=("Segoe UI Semibold", -12))
        self.sidebar_status.pack(anchor="w")

        nav = tk.Frame(sidebar, bg=C_SIDEBAR, padx=16)
        nav.pack(fill="x")
        RoundedButton(
            nav, text="Yeni Yakalama", icon_kind="capture", icon_size=20,
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7",
            border_color="#27584B", radius=19, height=40, bold=True,
            command=self._trigger_capture,
        ).pack(fill="x", pady=(0, 18))

        def nav_button(text, icon, tab):
            button = RoundedButton(
                nav, text=text, icon_kind=icon, icon_size=20, align="left", pad_x=12,
                height=38, radius=10, bg_color=C_SIDEBAR, hover_color=C_CARD,
                fg_color=C_MUTED, border_color=None, command=lambda: self._show_tab(tab),
            )
            button.pack(fill="x", pady=(0, 4))
            return button

        self.nav_gallery_btn = nav_button("Galeri", "photos", "gallery")
        self.nav_vault_btn = nav_button("Gizli Kasa", "lock", "vault")
        self.nav_settings_btn = nav_button("Ayarlar", "settings", "settings")

        bottom = tk.Frame(sidebar, bg=C_SIDEBAR, padx=16, pady=12)
        bottom.pack(side="bottom", fill="x")
        tk.Frame(bottom, bg=C_BORDER, height=1).pack(fill="x", pady=(0, 10))
        for text, icon, side, hover, action in (
            ("Gizle", "minimize", "left", C_CARD_HOVER, self._hide_to_bg),
            ("Çıkış", "power", "right", C_RED_HOVER, self._quit_app),
        ):
            RoundedButton(
                bottom, text=text, icon_kind=icon, bg_color=C_SIDEBAR,
                hover_color=hover, fg_color=C_MUTED, border_color=None,
                height=34, width=84, font_size=9, command=action,
            ).pack(side=side)

        # Sag ana icerik
        main = tk.Frame(self.root, bg=C_BG)
        main.pack(side="left", fill="both", expand=True)

        # Ust baslik seridi
        topbar = tk.Frame(main, bg=C_BG, padx=22, pady=18)
        topbar.pack(fill="x")
        self.page_title = tk.Label(topbar, text="Galeri", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -25))
        self.page_title.pack(side="left")

        self.topbar_right = tk.Frame(topbar, bg=C_BG)
        self.topbar_right.pack(side="right")
        self._refresh_header_shortcut()

        tk.Frame(main, bg=C_BORDER, height=1).pack(fill="x", padx=22)

        self.content = tk.Frame(main, bg=C_BG, padx=22, pady=18)
        self.content.pack(fill="both", expand=True)

        self.gallery_frame = tk.Frame(self.content, bg=C_BG)
        self.vault_frame = tk.Frame(self.content, bg=C_BG)
        self.settings_frame = tk.Frame(self.content, bg=C_BG)
        self._build_gallery(self.gallery_frame, sidebar)
        self._build_vault(self.vault_frame)
        self._build_settings(self.settings_frame)

    def _show_toast(self, message: str, color: str = C_GREEN, duration_ms: int = 2400) -> None:
        if self._toast_job is not None:
            try:
                self.root.after_cancel(self._toast_job)
            except Exception:
                pass
            self._toast_job = None
        if self._toast_frame is not None:
            try:
                self._toast_frame.destroy()
            except Exception:
                pass
            self._toast_frame = None

        toast = tk.Frame(
            self.root, bg=C_PANEL, padx=14, pady=9,
            highlightbackground=color, highlightthickness=1,
        )
        tk.Label(toast, text="●", bg=C_PANEL, fg=color, font=("Segoe UI Semibold", -13)).pack(side="left", padx=(0, 8))
        tk.Label(toast, text=message, bg=C_PANEL, fg=C_TEXT, font=("Segoe UI Semibold", -13)).pack(side="left")
        toast.place(relx=1.0, rely=1.0, x=-24, y=-20, anchor="se")
        toast.lift()
        self._toast_frame = toast
        self._toast_job = self.root.after(duration_ms, self._dismiss_toast)

    def _dismiss_toast(self) -> None:
        self._toast_job = None
        if self._toast_frame is not None:
            try:
                self._toast_frame.destroy()
            except Exception:
                pass
            self._toast_frame = None

    def _refresh_header_shortcut(self) -> None:
        for w in self.topbar_right.winfo_children():
            w.destroy()
        if self.app.ok_primary:
            self.sidebar_status.configure(text="●  Kısayol aktif", fg=C_GREEN)
            parts = hotkey_parts(self.app.cfg.get("primary_hotkey", {}))
        elif self.app.ok_backup:
            self.sidebar_status.configure(text="●  Yedek aktif", fg=C_CYAN)
            parts = hotkey_parts(self.app.cfg.get("backup_hotkey", {}))
        else:
            self.sidebar_status.configure(text="●  Kısayol meşgul", fg=C_RED)
            parts = []

        if parts:
            tk.Label(self.topbar_right, text="Hızlı yakalama", bg=C_BG, fg=C_DIM, font=("Segoe UI", -13)).pack(side="left", padx=(0, 8))
            build_keycap_strip(self.topbar_right, parts, C_BG).pack(side="left")

    def _show_tab(self, tab: str) -> None:
        if tab != "settings":
            self._stop_key_record()
        self.current_tab = tab
        self.gallery_frame.pack_forget()
        self.vault_frame.pack_forget()
        self.settings_frame.pack_forget()
        for btn in (self.nav_gallery_btn, self.nav_vault_btn, self.nav_settings_btn):
            btn.set_style(
                bg_color=C_SIDEBAR, hover_color=C_CARD, fg_color=C_MUTED,
                icon_color=C_MUTED, border_color=None, left_accent=None,
            )
        if tab == "gallery":
            self.page_title.configure(text="Ekran Görüntüleri")
            self.nav_gallery_btn.set_style(
                bg_color="#1B3040", hover_color="#223D50", fg_color="#A6E6FC",
                icon_color=C_CYAN, border_color=None,
            )
            self.session_panel.pack(fill="both", expand=True, pady=(14, 0))
            self.gallery_frame.pack(fill="both", expand=True)
            self._load_sessions()
        elif tab == "vault":
            self.page_title.configure(text="Gizli Kasa")
            self.nav_vault_btn.set_style(
                bg_color="#1B3040", hover_color="#223D50", fg_color="#A6E6FC",
                icon_color=C_CYAN, border_color=None,
            )
            self.session_panel.pack_forget()
            self.vault_frame.pack(fill="both", expand=True)
            self._render_vault()
        else:
            self.page_title.configure(text="Ayarlar ve Kısayollar")
            self.nav_settings_btn.set_style(
                bg_color="#1B3040", hover_color="#223D50", fg_color="#A6E6FC",
                icon_color=C_CYAN, border_color=None,
            )
            self.session_panel.pack_forget()
            self.settings_frame.pack(fill="both", expand=True)
            self._sync_settings_vars()

    # ---------------------- Galeri ----------------------
    def _build_gallery(self, parent: tk.Frame, sidebar: tk.Frame) -> None:
        self.session_panel = left_wrap = tk.Frame(sidebar, bg=C_SIDEBAR)
        tk.Frame(left_wrap, bg=C_BORDER, height=1).pack(fill="x", padx=18)
        lhdr = tk.Frame(left_wrap, bg=C_SIDEBAR, padx=20, pady=8)
        lhdr.pack(fill="x")
        self.sessions_title = tk.Label(lhdr, text="Oturumlar", bg=C_SIDEBAR, fg=C_DIM, font=("Segoe UI Semibold", -14))
        self.sessions_title.pack(side="left")
        RoundedButton(
            lhdr, text="", icon_kind="refresh", icon_color=C_MUTED, bg_color=C_SIDEBAR, hover_color=C_CARD_HOVER,
            border_color=None, radius=7, height=28, width=30, pad_x=0, parent_bg=C_SIDEBAR,
            command=self._load_sessions,
        ).pack(side="right")



        list_box = tk.Frame(left_wrap, bg=C_SIDEBAR)
        list_box.pack(fill="both", expand=True, padx=10, pady=0)
        self.sess_canvas = tk.Canvas(list_box, bg=C_SIDEBAR, highlightthickness=0, bd=0)
        self.sess_scroll = DarkSlimScrollbar(list_box, self.sess_canvas.yview, bg=C_SIDEBAR)
        self.sess_inner = tk.Frame(self.sess_canvas, bg=C_SIDEBAR)
        self.sess_inner.bind(
            "<Configure>", lambda _e: self.sess_canvas.configure(scrollregion=self.sess_canvas.bbox("all"))
        )
        self._sess_win = self.sess_canvas.create_window((0, 0), window=self.sess_inner, anchor="nw")
        self.sess_canvas.bind(
            "<Configure>", lambda e: self.sess_canvas.itemconfigure(self._sess_win, width=e.width)
        )
        self.sess_canvas.configure(yscrollcommand=self.sess_scroll.set)
        self.sess_canvas.pack(side="left", fill="both", expand=True)
        self.sess_scroll.pack(side="right", fill="y")

        # Sag: 2 satirli temiz ust bar (oturum + toplu islem cubugu) + Onizleme alani
        right = tk.Frame(parent, bg=C_BG)
        right.pack(side="left", fill="both", expand=True)

        self.gallery_header_wrap = tk.Frame(right, bg=C_BG)
        self.gallery_header_wrap.pack(fill="x", pady=(0, 10))

        # Satir 1: Oturum basligi + Klasor / Oturum sil
        row_top = tk.Frame(self.gallery_header_wrap, bg=C_BG)
        row_top.pack(fill="x", pady=(0, 8))

        self.session_heading = tk.Label(row_top, text="", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -16))
        self.session_heading.pack(side="left")

        self.session_top_btns = tk.Frame(row_top, bg=C_BG)
        self.session_top_btns.pack(side="right")

        def action(group, text, icon, command, danger=False):
            """Zarif arac cubugu dugmesi: yassi zemin, renkli ikon, yumusak hover."""
            bg = group.cget("bg")
            button = RoundedButton(
                group, text=text, icon_kind=icon, command=command,
                bg_color=bg, hover_color="#3A2230" if danger else "#222E42",
                fg_color="#F3B3BD" if danger else "#DCE5F1",
                icon_color="#F27A8E" if danger else "#6FC3E0",
                border_color=None,
                height=32, font_size=9, pad_x=12, radius=10, icon_size=15,
            )
            button.pack(side="left", padx=1)

        def toolbar_sep(group):
            tk.Frame(group, bg="#2A3547", width=1, height=16).pack(side="left", padx=6)

        size = self.app.cfg.get("preview_size", PREVIEW_BASE_PX)
        safe_size = size if isinstance(size, int) and PREVIEW_MIN_PX <= size <= PREVIEW_MAX_PX else PREVIEW_BASE_PX
        self.preview_size = tk.IntVar(self.root, safe_size)
        self.preview_size_btn = RoundedButton(
            self.session_top_btns,
            text=f"Önizleme  %{preview_px_to_pct(safe_size)}  ▾",
            icon_kind="gallery",
            icon_color="#7AD9F5",
            bg_color="#131B29",
            hover_color=C_CARD_HOVER,
            fg_color=C_TEXT,
            border_color="#253349",
            height=32,
            font_size=9,
            pad_x=12,
            radius=10,
            parent_bg=C_BG,
            command=lambda: self._toggle_preview_popover(self.preview_size_btn),
        )
        self.preview_size_btn.pack(side="left", padx=(0, 4))

        toolbar_sep(self.session_top_btns)
        action(self.session_top_btns, "Klasörü aç", "folder", self._open_selected_session)
        action(self.session_top_btns, "Oturumu sil", "trash", self._delete_selected_session, True)

        # Toplu islem cubugu: ince kenarlikli sakin bir kapsul yuzey
        self.bulk_bar = tk.Frame(
            self.gallery_header_wrap, bg=C_SIDEBAR, padx=10, pady=7,
            highlightbackground="#232E40", highlightcolor="#232E40", highlightthickness=1,
        )
        self.bulk_bar.pack(fill="x")
        self.select_all_btn = RoundedButton(
            self.bulk_bar, text="Tümünü seç", width=112, height=32, font_size=9,
            bg_color="#1A2332", hover_color="#243247", fg_color="#E6EDF7",
            border_color="#2B3A52", radius=10, command=self._toggle_select_all,
        )
        self.select_all_btn.grid(row=0, column=0, sticky="w")
        self.bulk_count_lbl = tk.Label(
            self.bulk_bar, bg=C_SIDEBAR, fg=C_DIM, font=("Segoe UI Semibold", -12),
        )
        self.bulk_count_lbl.grid(row=0, column=1, sticky="w", padx=12)
        self.bulk_btns = tk.Frame(self.bulk_bar, bg=C_SIDEBAR)
        self.bulk_bar.columnconfigure(1, weight=1)
        self.bulk_btns.grid(row=0, column=2, sticky="e")
        self.bulk_bar.bind("<Configure>", self._layout_actions)
        action(self.bulk_btns, "Kopyala", "copy", self._bulk_queue)
        action(self.bulk_btns, "E-posta", "mail", self._bulk_email)
        toolbar_sep(self.bulk_btns)
        action(self.bulk_btns, "Kasaya taşı", "lock", self._bulk_move_to_vault)
        action(self.bulk_btns, "Dışa aktar", "save", self._bulk_export)
        action(self.bulk_btns, "Boyutlandır", "resize", self._bulk_resize)
        toolbar_sep(self.bulk_btns)
        action(self.bulk_btns, "Sil", "trash", self._bulk_delete, True)

        # Kaydirilabilir onizleme yuzeyi
        grid_box = tk.Frame(right, bg=C_BG)
        grid_box.pack(fill="both", expand=True)

        self.thumb_canvas = tk.Canvas(grid_box, bg=C_BG, highlightthickness=0, bd=0)
        self.thumb_scroll = DarkSlimScrollbar(grid_box, self.thumb_canvas.yview, bg=C_BG)
        self.thumb_inner = tk.Frame(self.thumb_canvas, bg=C_BG, pady=2)
        self.thumb_inner.bind(
            "<Configure>", lambda _e: self.thumb_canvas.configure(scrollregion=self.thumb_canvas.bbox("all"))
        )
        self._thumb_win = self.thumb_canvas.create_window((0, 0), window=self.thumb_inner, anchor="nw")
        self.thumb_canvas.bind("<Configure>", self._on_thumb_canvas_resize)
        self.thumb_canvas.configure(yscrollcommand=self.thumb_scroll.set)
        self.thumb_canvas.pack(side="left", fill="both", expand=True)
        self.thumb_scroll.pack(side="right", fill="y")

        # Akilli mouse wheel (Galeri ve Ayarlar icin)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

    def _layout_actions(self, event):
        required = self.select_all_btn.winfo_reqwidth() + self.bulk_btns.winfo_reqwidth() + 116
        if event.width < required:
            self.bulk_btns.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        else:
            self.bulk_btns.grid(row=0, column=2, columnspan=1, sticky="e", pady=0)

    def _on_mousewheel(self, event: tk.Event) -> None:
        widget = self.root.winfo_containing(event.x_root, event.y_root)
        if not widget:
            return
        if self.current_tab == "settings":
            if hasattr(self, "settings_canvas") and self.settings_canvas.yview() != (0.0, 1.0):
                self.settings_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            return
        if self.current_tab == "vault":
            if hasattr(self, "vault_canvas") and self.vault_canvas.yview() != (0.0, 1.0):
                self.vault_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            return
        target = self.thumb_canvas
        cur: tk.Misc | None = widget
        while cur is not None:
            if cur == self.sess_canvas:
                target = self.sess_canvas
                break
            cur = cur.master
        if target.yview() != (0.0, 1.0):
            target.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _on_thumb_canvas_resize(self, event: tk.Event) -> None:
        self.thumb_canvas.itemconfigure(self._thumb_win, width=event.width)
        self._schedule_gallery_resize()

    def _update_preview_size_buttons(self) -> None:
        label = f"Önizleme  %{preview_px_to_pct(self.preview_size.get())}  ▾"
        for btn in (self.preview_size_btn, self.vault_preview_btn):
            if btn is not None:
                try:
                    if btn.winfo_exists():
                        btn.set_style(text=label)
                except Exception:
                    pass

    def _apply_preview_size(self, new_px: int) -> None:
        clamped = max(PREVIEW_MIN_PX, min(PREVIEW_MAX_PX, int(new_px)))
        self.preview_size.set(clamped)
        if clamped != self.app.cfg.get("preview_size", PREVIEW_BASE_PX):
            self.app.cfg["preview_size"] = clamped
            save_config(self.app.cfg)
        self._update_preview_size_buttons()
        if self.current_tab == "gallery" and self.selected_session:
            self._render_session(self.selected_session, cols=self._gallery_columns())
        elif self.current_tab == "vault" and self.active_vault_folder is not None:
            self._render_vault()

    def _close_preview_popover(self) -> None:
        pop = self._preview_popover
        self._preview_popover = None
        if pop is not None:
            try:
                pop.destroy()
            except Exception:
                pass

    def _toggle_preview_popover(self, anchor: tk.Misc | None) -> None:
        if self._preview_popover is not None:
            self._close_preview_popover()
            return
        if anchor is None:
            return

        pop = tk.Toplevel(self.root)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg="#111722")
        pop._refs = []  # type: ignore[attr-defined]
        self._preview_popover = pop

        outer = tk.Frame(
            pop, bg="#111722", padx=14, pady=12,
            highlightbackground="#2B3A52", highlightthickness=1,
        )
        outer.pack(fill="both", expand=True)

        # Header: title + live emerald percentage pill
        hdr = tk.Frame(outer, bg="#111722")
        hdr.pack(fill="x", pady=(0, 10))
        tk.Label(hdr, text="Görünüm Boyutu", bg="#111722", fg=C_TEXT, font=("Segoe UI Semibold", -13)).pack(side="left")

        pct_pill = tk.Frame(hdr, bg="#163731", padx=8, pady=2, highlightbackground="#27584B", highlightthickness=1, cursor="hand2")
        pct_pill.pack(side="right")
        pct_pill_lbl = tk.Label(
            pct_pill, text=f"%{preview_px_to_pct(self.preview_size.get())}",
            bg="#163731", fg="#82EBC7", font=("Segoe UI Semibold", -12), cursor="hand2",
        )
        pct_pill_lbl.pack()

        # 2x2 Visual layout preview cards
        grid_frame = tk.Frame(outer, bg="#111722")
        grid_frame.pack()

        preset_cards: list[dict] = []

        def _update_card(info: dict, cur_px: int) -> None:
            if abs(cur_px - info["px"]) <= 4:
                desired = "active"
            elif info["hovered"]:
                desired = "hover"
            else:
                desired = "idle"
            if info["rendered_state"] == desired:
                return
            info["rendered_state"] = desired
            info["canvas"].itemconfigure(info["img_id"], image=info["imgs"][desired])

        def _refresh_popover_state() -> None:
            cur_px = self.preview_size.get()
            cur_pct = preview_px_to_pct(cur_px)
            pct_pill_lbl.configure(text=f"%{cur_pct}")
            step_pct_lbl.configure(text=f"%{cur_pct}")
            for info in preset_cards:
                _update_card(info, cur_px)

        def _select_preset(px: int) -> None:
            self._apply_preview_size(px)
            _refresh_popover_state()
            try:
                pop.focus_force()
            except Exception:
                pass

        for idx, (label, pct, px, cols, rows) in enumerate(PREVIEW_PRESETS):
            imgs = {
                st: ImageTk.PhotoImage(
                    render_layout_preview_card(label, pct, cols, rows, state=st, w=142, h=90),
                    master=pop,
                )
                for st in ("idle", "hover", "active")
            }
            pop._refs.extend(imgs.values())  # type: ignore[attr-defined]

            cv = tk.Canvas(
                grid_frame, width=142, height=90, bg="#111722",
                highlightthickness=0, bd=0, cursor="hand2",
            )
            cv.grid(row=idx // 2, column=idx % 2, padx=4, pady=4)
            img_id = cv.create_image(0, 0, image=imgs["idle"], anchor="nw")

            info = {
                "px": px,
                "hovered": False,
                "rendered_state": None,
                "canvas": cv,
                "img_id": img_id,
                "imgs": imgs,
            }
            preset_cards.append(info)

            def _enter(_e, ci=info):
                if not ci["hovered"]:
                    ci["hovered"] = True
                    _update_card(ci, self.preview_size.get())

            def _leave(_e, ci=info):
                if ci["hovered"]:
                    ci["hovered"] = False
                    _update_card(ci, self.preview_size.get())

            cv.bind("<Button-1>", lambda _e, target_px=px: _select_preset(target_px))
            cv.bind("<Enter>", _enter)
            cv.bind("<Leave>", _leave)

        # Divider + Fine % stepper row
        tk.Frame(outer, bg="#1F2B3F", height=1).pack(fill="x", pady=(10, 9))
        stepper = tk.Frame(outer, bg="#111722")
        stepper.pack(fill="x")
        tk.Label(stepper, text="Özel ölçek", bg="#111722", fg="#8EA0B8", font=("Segoe UI", -11)).pack(side="left")

        def _step_pct(delta: int) -> None:
            new_pct = max(67, min(208, preview_px_to_pct(self.preview_size.get()) + delta))
            self._apply_preview_size(preview_pct_to_px(new_pct))
            _refresh_popover_state()
            try:
                pop.focus_force()
            except Exception:
                pass

        controls = tk.Frame(stepper, bg="#111722")
        controls.pack(side="right")
        RoundedButton(
            controls, text="−", height=26, width=28, radius=7, font_size=10, bold=True, pad_x=0,
            bg_color="#161F2E", hover_color=C_CARD_HOVER, fg_color=C_TEXT, border_color="#253349",
            parent_bg="#111722", command=lambda: _step_pct(-10),
        ).pack(side="left")
        step_pct_lbl = tk.Label(
            controls, text=f"%{preview_px_to_pct(self.preview_size.get())}", width=6,
            bg="#111722", fg=C_TEXT, font=("Segoe UI Semibold", -12), cursor="hand2",
        )
        step_pct_lbl.pack(side="left", padx=2)
        RoundedButton(
            controls, text="+", height=26, width=28, radius=7, font_size=10, bold=True, pad_x=0,
            bg_color="#161F2E", hover_color=C_CARD_HOVER, fg_color=C_TEXT, border_color="#253349",
            parent_bg="#111722", command=lambda: _step_pct(10),
        ).pack(side="left")

        for reset_w in (pct_pill, pct_pill_lbl, step_pct_lbl):
            reset_w.bind("<Button-1>", lambda _e: _select_preset(PREVIEW_BASE_PX))

        _refresh_popover_state()

        # Position below anchor, right-aligned and clamped to screen
        pop.update_idletasks()
        anchor.update_idletasks()
        pw = pop.winfo_reqwidth()
        ph = pop.winfo_reqheight()
        x = anchor.winfo_rootx() + anchor.winfo_width() - pw
        y = anchor.winfo_rooty() + anchor.winfo_height() + 6
        x = max(8, min(x, self.root.winfo_screenwidth() - pw - 8))
        if y + ph > self.root.winfo_screenheight() - 48:
            y = max(8, anchor.winfo_rooty() - ph - 6)
        pop.geometry(f"+{x}+{y}")

        def _is_descendant(widget: tk.Misc | None, root_w: tk.Misc) -> bool:
            cur = widget
            while cur is not None:
                if cur is root_w:
                    return True
                cur = getattr(cur, "master", None)
            return False

        def _on_focus_out(_e=None) -> None:
            if _e is not None and _e.widget is not pop:
                return
            if self._preview_popover is not pop:
                return
            def _check() -> None:
                if self._preview_popover is not pop:
                    return
                try:
                    focused = self.root.focus_displayof()
                except Exception:
                    focused = None
                if not _is_descendant(focused, pop):
                    self._close_preview_popover()
            pop.after(80, _check)

        pop.bind("<Escape>", lambda _e: self._close_preview_popover())
        pop.bind("<FocusOut>", _on_focus_out)
        pop.focus_force()

    def _change_preview_size(self, _value):
        self._update_preview_size_buttons()
        self._schedule_gallery_resize()

    def _schedule_gallery_resize(self):
        if self._resize_job is not None:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(90, self._resize_gallery)

    def _gallery_columns(self):
        return max(1, self.thumb_canvas.winfo_width() // (self.preview_size.get() + 30))

    def _resize_gallery(self):
        self._resize_job = None
        size = self.preview_size.get()
        if size != self.app.cfg.get("preview_size", PREVIEW_BASE_PX):
            self.app.cfg["preview_size"] = size
            save_config(self.app.cfg)
        self._update_preview_size_buttons()
        cols = self._gallery_columns()
        if self.selected_session and (cols != self._last_grid_cols or self._preview_width != size):
            self._render_session(self.selected_session, cols=cols)

    def _populate_sidebar_sessions_only(self) -> None:
        for w in self.sess_inner.winfo_children():
            w.destroy()
        self.sessions = []
        self.session_row_widgets = []

        out_root = get_output_root(self.app.cfg)
        if out_root.exists():
            dirs = sorted(
                [d for d in out_root.iterdir() if d.is_dir() and not d.name.startswith(".")],
                key=lambda d: d.name,
                reverse=True,
            )
            for d in dirs:
                imgs = list_session_images(d)
                if imgs:
                    self.sessions.append(d)

        self.sessions_title.configure(text=f"Oturumlar ({len(self.sessions)})")

        if not self.sessions:
            tk.Label(
                self.sess_inner, text="Kayıt yok", bg=C_SIDEBAR, fg=C_DIM, font=("Segoe UI", -13), pady=18
            ).pack()
            return

        for d in self.sessions:
            img_count = len(list_session_images(d))
            date_str, time_str = session_display(d)

            row = tk.Frame(self.sess_inner, bg=C_SIDEBAR, cursor="hand2")
            row.pack(fill="x", padx=4, pady=1)

            accent = tk.Frame(row, bg=C_SIDEBAR, width=2)
            accent.pack(side="left", fill="y", pady=6)

            inner = tk.Frame(row, bg=C_SIDEBAR, padx=10, pady=8)
            inner.pack(side="left", fill="both", expand=True)

            top_line = tk.Frame(inner, bg=C_SIDEBAR)
            top_line.pack(fill="x")
            l_date = tk.Label(top_line, text=date_str, bg=C_SIDEBAR, fg=C_TEXT, font=("Segoe UI Semibold", -13), cursor="hand2")
            l_date.pack(side="left")

            badge = tk.Label(
                top_line, text=f"{img_count}", bg=C_SIDEBAR, fg=C_MUTED,
                font=("Segoe UI Semibold", -12), padx=7, pady=1, cursor="hand2",
            )
            badge.pack(side="right")

            l_time = tk.Label(inner, text=time_str or d.name, bg=C_SIDEBAR, fg=C_DIM, font=("Segoe UI", -12), cursor="hand2")
            l_time.pack(anchor="w", pady=(2, 0))

            for w in (row, accent, inner, top_line, l_date, l_time, badge):
                w.bind("<Button-1>", lambda _e, path=d: self._select_session(path))
                w.bind("<Button-3>", lambda e, path=d: self._session_menu(e, path))
                w.bind("<Double-Button-1>", lambda _e, path=d: self._rename_session(path))
            self.session_row_widgets.append((row, accent, d))

    def _load_sessions(self) -> None:
        self.selected_images.clear()
        self._populate_sidebar_sessions_only()
        if not self.sessions:
            self.selected_session = None
            self._render_empty_gallery()
            return
        target = self.selected_session if (self.selected_session in self.sessions) else self.sessions[0]
        self._select_session(target)

    def _session_menu(self, event: tk.Event, path: Path) -> None:
        date, clock = session_display(path)
        FluentPopupMenu(
            self.root,
            [{"label": "Yeniden Adlandır...", "icon": "settings",
              "command": lambda: self._rename_session(path)},
             {"label": "Sil", "icon": "trash", "danger": True,
              "command": lambda: self._delete_session(path)}],
            event.x_root, event.y_root, title=f"{date}  {clock}".strip(),
        )

    def _rename_session(self, path: Path) -> None:
        if not path.is_dir():
            return
        dlg, body = self._open_vault_dialog_shell("Oturumu Yeniden Adlandır", 396, 278)
        refs = dlg._refs  # type: ignore[attr-defined]
        self._build_dialog_badge(
            body, "folder", icon_color="#7AD9F5", fill_hex="#132234", rim_hex="#264564", size=46, refs_list=refs,
        ).pack(pady=(0, 10))
        tk.Label(body, text="Yeniden Adlandır", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -18)).pack()
        tk.Label(
            body, text="Oturumun yeni adını yazın (boş bırakırsanız tarih görünür)",
            bg=C_BG, fg="#8EA0B8", font=("Segoe UI", -12),
        ).pack(pady=(3, 18))
        name_var = tk.StringVar(value=get_session_custom_name(path))
        name_wrap, ent = self._build_glass_text_pill(
            body, name_var, placeholder="Oturum adı...", icon_kind="folder",
            width=336, height=42, refs_list=refs,
        )
        name_wrap.pack()
        ent.select_range(0, "end")
        ent.focus_set()

        def submit() -> None:
            try:
                set_session_custom_name(path, name_var.get())
            except OSError as exc:
                messagebox.showerror("Ad kaydedilemedi", str(exc), parent=dlg)
                return
            dlg.destroy()
            self.selected_session = path
            self._load_sessions()

        foot = tk.Frame(body, bg=C_BG)
        foot.pack(side="bottom", pady=(10, 0))
        RoundedButton(
            foot, text="İptal", bg_color="#151D2B", hover_color="#1E293B", fg_color="#9AA9BE",
            border_color="#243146", radius=18, height=36, width=96, font_size=9, parent_bg=C_BG,
            command=dlg.destroy,
        ).pack(side="left", padx=(0, 8))
        RoundedButton(
            foot, text="Kaydet", icon_color="#82EBC7",
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7", border_color="#27584B",
            radius=18, height=36, width=130, font_size=9, bold=True, parent_bg=C_BG, command=submit,
        ).pack(side="left")
        dlg.bind("<Return>", lambda _e: submit())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.wait_window()

    def _select_session(self, session_dir: Path) -> None:
        self.selected_session = session_dir
        self.selected_images.clear()
        for row, accent, path in self.session_row_widgets:
            active = path == session_dir
            bg = C_CARD if active else C_SIDEBAR
            accent.configure(bg=C_CYAN if active else C_SIDEBAR)
            row.configure(bg=bg)
            for child in row.winfo_children():
                if child is accent:
                    continue
                child.configure(bg=bg)
                for sub in child.winfo_children():
                    if isinstance(sub, tk.Frame):
                        sub.configure(bg=bg)
                        for leaf in sub.winfo_children():
                            if leaf.cget("bg") != C_GREEN_BG:
                                leaf.configure(bg=bg)
                    elif sub.cget("bg") != C_GREEN_BG:
                        sub.configure(bg=bg)

        self.session_top_btns.pack(side="right")
        self.bulk_bar.pack(fill="x")
        cols = self._gallery_columns()
        self._last_grid_cols = cols
        self._render_session(session_dir, cols=cols)

    def _render_empty_gallery(self) -> None:
        self.session_heading.configure(text="")
        self.session_top_btns.pack_forget()
        self.bulk_bar.pack_forget()
        for w in self.thumb_inner.winfo_children():
            w.destroy()
        self.thumb_refs.clear()
        self.card_widgets.clear()

        box = tk.Frame(self.thumb_inner, bg=C_PANEL, pady=52)
        box.pack(expand=True, fill="both")

        icon_src = ICON_TILE_64_PATH
        if icon_src.exists():
            try:
                ico = Image.open(icon_src).convert("RGBA").resize((52, 52), Image.Resampling.LANCZOS)
                ref = ImageTk.PhotoImage(ico, master=self.root)
                self.thumb_refs.append(ref)
                tk.Label(box, image=ref, bg=C_PANEL).pack(pady=(0, 14))
            except Exception:
                pass

        tk.Label(box, text="Henüz kayıtlı ekran görüntüsü yok", bg=C_PANEL, fg=C_TEXT, font=("Segoe UI Semibold", -18)).pack()
        tk.Label(
            box,
            text="Birden fazla bölgeyi peş peşe seçip tek Ctrl+V ile yapıştırabilirsiniz.",
            bg=C_PANEL, fg=C_MUTED, font=("Segoe UI", -13), pady=6,
        ).pack()

        parts = hotkey_parts(self.app.cfg.get("primary_hotkey", {}))
        if parts:
            hk_row = tk.Frame(box, bg=C_PANEL, pady=10)
            hk_row.pack()
            build_keycap_strip(hk_row, parts, C_PANEL).pack()

        RoundedButton(
            box, text="İlk Görüntüyü Yakala", icon_kind="capture", icon_color=C_BG,
            bg_color=C_GREEN_BTN, hover_color=C_GREEN_HOVER, fg_color=C_BG,
            border_color=None, radius=9, height=38, pad_x=20, bold=True, parent_bg=C_PANEL,
            command=self._trigger_capture,
        ).pack(pady=(12, 0))

    def _current_session_pngs(self) -> list[Path]:
        if not self.selected_session or not self.selected_session.exists():
            return []
        return list_session_images(self.selected_session)

    def _bulk_target_paths(self) -> list[Path]:
        pngs = self._current_session_pngs()
        if self.selected_images:
            return [p for p in pngs if p in self.selected_images]
        return pngs

    def _refresh_bulk_ui(self) -> None:
        pngs = self._current_session_pngs()
        sel_n = len([p for p in pngs if p in self.selected_images])
        if sel_n > 0:
            self.bulk_count_lbl.configure(text=f"{sel_n}/{len(pngs)} seçili", fg=C_CYAN)
        else:
            self.bulk_count_lbl.configure(text="", fg=C_DIM)
        all_sel = bool(pngs) and sel_n == len(pngs)
        self.select_all_btn.set_style(text="Seçimi kaldır" if all_sel else "Tümünü seç")

        for p, (card, chk_lbl) in self.card_widgets.items():
            is_sel = p in self.selected_images
            card.configure(highlightbackground=C_CYAN if is_sel else C_BG, highlightthickness=2 if is_sel else 1)
            chk_lbl.configure(
                text="☑" if is_sel else "☐",
                fg=C_CYAN if is_sel else C_MUTED,
            )

    def _toggle_image_selected(self, path: Path) -> None:
        if path in self.selected_images:
            self.selected_images.discard(path)
        else:
            self.selected_images.add(path)
        self._refresh_bulk_ui()

    def _toggle_select_all(self) -> None:
        pngs = self._current_session_pngs()
        if pngs and len(self.selected_images) == len(pngs):
            self.selected_images.clear()
        else:
            self.selected_images = set(pngs)
        self._refresh_bulk_ui()

    def _render_session(self, session_dir: Path, cols: int = 2) -> None:
        pngs = list_session_images(session_dir)
        date_str, time_str = session_display(session_dir)
        self.session_heading.configure(text=f"{date_str}  {time_str}   •   {len(pngs)} görsel")

        for w in self.thumb_inner.winfo_children():
            w.destroy()
        self.thumb_refs.clear()
        self.card_widgets.clear()

        self._last_grid_cols = cols
        self._preview_width = preview_width = self.preview_size.get()
        for idx, path in enumerate(pngs, start=1):
            is_sel = path in self.selected_images
            card = tk.Frame(
                self.thumb_inner, bg=C_BG, padx=4, pady=5,
                highlightbackground=C_CYAN if is_sel else C_BG,
                highlightthickness=2 if is_sel else 1,
                cursor="hand2",
            )
            card.grid(row=(idx - 1) // cols, column=(idx - 1) % cols, padx=7, pady=7, sticky="nsew")

            # Önizlemenin altında dosya adı, boyut ve seçim kutusu
            top_row = tk.Frame(card, bg=C_BG)
            top_row.pack(side="bottom", fill="x", pady=(7, 0))

            chk_lbl = tk.Label(
                top_row, text="☑" if is_sel else "☐", bg=C_BG,
                fg=C_CYAN if is_sel else C_MUTED, font=("Segoe UI", -17), cursor="hand2",
            )
            chk_lbl.pack(side="left")
            chk_lbl.bind("<Button-1>", lambda _e, p=path: self._toggle_image_selected(p))

            dots_btn = tk.Label(
                top_row, text="⋮", bg=C_BG, fg=C_MUTED, font=("Segoe UI Semibold", -17),
                padx=5, cursor="hand2",
            )
            dots_btn.pack(side="right")

            def _open_editor(p: Path = path, sdir: Path = session_dir) -> None:
                open_image_editor_dialog(self.root, p, on_saved=lambda: self._render_session(sdir, cols=cols))

            def _open_card_menu(ev: tk.Event, p: Path = path, sdir: Path = session_dir) -> None:
                def del_one():
                    if messagebox.askyesno("Görseli Sil", f'"{p.name}" silinsin mi?', parent=self.root):
                        try:
                            p.unlink()
                        except Exception:
                            pass
                        self.selected_images.discard(p)
                        self._load_sessions()
                        self._show_toast(f"{p.name} silindi", color=C_MUTED)

                def copy_one():
                    copy_single_image_to_clipboard(p)
                    self._show_toast(f"{p.name} panoya kopyalandı")

                def copy_path():
                    copy_text_to_clipboard(str(p.resolve()))
                    self._show_toast("Dosya yolu kopyalandı", color=C_CYAN)

                items = [
                    {"label": "Düzenle / Kırp...", "icon": "crop", "accent": True, "command": lambda: _open_editor(p, sdir)},
                    {"label": "Panoya Kopyala", "icon": "copy", "command": copy_one},
                    {"label": "Boyutlandır (px)...", "icon": "settings", "command": lambda: open_image_editor_dialog(self.root, p, resize_mode=True, on_saved=lambda *_: self._render_session(sdir, cols=cols))},
                    {"label": "Farklı Kaydet...", "icon": "save", "command": lambda: save_image_as_dialog(self.root, p)},
                    {"sep": True},
                    {"label": "E-posta ile Paylaş", "icon": "mail", "command": lambda: share_via_email_with_attachment(p)},
                    {"label": "Gmail ile Paylaş", "icon": "share", "command": lambda: share_via_gmail_web(p)},
                    {"label": "Gizli Kasaya Taşı", "icon": "lock", "command": lambda path_item=p: self._move_paths_to_vault([path_item])},
                    {"label": "Klasörde Göster", "icon": "folder", "command": lambda: reveal_in_explorer(p)},
                    {"label": "Dosya Yolunu Kopyala", "icon": "copy", "command": copy_path},
                    {"sep": True},
                    {"label": "Bu Seçimi Sil", "icon": "trash", "danger": True, "command": del_one},
                ]
                FluentPopupMenu(self.root, items, ev.x_root + 4, ev.y_root + 4, title=p.name)

            dots_btn.bind("<Button-1>", _open_card_menu)
            dots_btn.bind("<Enter>", lambda _e, b=dots_btn: b.configure(fg=C_CYAN))
            dots_btn.bind("<Leave>", lambda _e, b=dots_btn: b.configure(fg=C_MUTED))

            def _drag_items_for(p: Path = path) -> list[Path]:
                if p in self.selected_images and len(self.selected_images) > 1:
                    return [x for x in pngs if x in self.selected_images]
                return [p]

            card_thumb: Image.Image | None = None
            try:
                thumb_pil, dims = render_rounded_thumbnail(path, preview_width, round(preview_width * 0.56), radius=13)
                card_thumb = thumb_pil
                photo = ImageTk.PhotoImage(thumb_pil, master=self.root)
                self.thumb_refs.append(photo)
                img_lbl = tk.Label(card, image=photo, bg=C_BG, cursor="hand2")
                img_lbl.pack()
                img_lbl.bind(
                    "<ButtonPress-1>",
                    lambda e, p=path, tp=card_thumb: self._drag_press(
                        e,
                        kind="gallery",
                        items=_drag_items_for(p),
                        label=p.name,
                        thumb_pil=tp,
                        on_click=lambda ev, pp=p: self._toggle_image_selected(pp) if (ev.state & 0x0004) else _open_editor(pp),
                    ),
                )
                img_lbl.bind("<B1-Motion>", self._drag_motion)
                img_lbl.bind("<ButtonRelease-1>", self._drag_release)
                img_lbl.bind("<Button-3>", lambda e, p=path: _open_card_menu(e, p))
            except Exception:
                dims = "?"

            if preview_width >= 192:
                tk.Label(top_row, text=dims, bg=C_BG, fg=C_DIM, font=("Segoe UI", -12)).pack(side="right", padx=3)
            else:
                tk.Label(card, text=dims, bg=C_BG, fg=C_DIM, font=("Segoe UI", -11)).pack(
                    side="bottom", before=top_row, anchor="w", padx=3)

            filename = preview_filename(top_row, path.name, 13)
            filename.configure(cursor="hand2")
            filename.bind(
                "<ButtonPress-1>",
                lambda e, p=path, tp=card_thumb: self._drag_press(
                    e,
                    kind="gallery",
                    items=_drag_items_for(p),
                    label=p.name,
                    thumb_pil=tp,
                    on_click=lambda _ev, pp=p: _open_editor(pp),
                ),
                add="+",
            )
            filename.bind("<B1-Motion>", self._drag_motion, add="+")
            filename.bind("<ButtonRelease-1>", self._drag_release, add="+")
            self.card_widgets[path] = (card, chk_lbl)

            def _bind_hover(frame: tk.Frame, p: Path = path) -> None:
                def enter(_e):
                    if p not in self.selected_images:
                        frame.configure(highlightbackground=C_BORDER_HI)
                def leave(_e):
                    if p not in self.selected_images:
                        frame.configure(highlightbackground=C_BG)
                frame.bind("<Enter>", enter)
                frame.bind("<Leave>", leave)
                frame.bind("<Button-3>", lambda e: _open_card_menu(e, p))

            _bind_hover(card)

        self._refresh_bulk_ui()

    def _open_selected_session(self) -> None:
        if self.selected_session and self.selected_session.exists():
            os.startfile(str(self.selected_session))

    def _bulk_queue(self) -> None:
        paths = self._bulk_target_paths()
        if not paths:
            return
        n = start_sequential_paste_queue(
            paths,
            auto_chain=bool(self.app.cfg.get("auto_chain_paste", True)),
            delay_ms=int(self.app.cfg.get("paste_delay_ms", 350)),
        )
        self._show_toast(f"{n} görsel Ctrl+V kuyruğuna alındı — hedef yerde 1 kez Ctrl+V yapın")

    def _bulk_email(self) -> None:
        paths = self._bulk_target_paths()
        if paths:
            share_files_via_email(paths)

    def _bulk_export(self) -> None:
        paths = self._bulk_target_paths()
        if paths:
            batch_export_images(self.root, paths)

    def _bulk_resize(self) -> None:
        paths = self._bulk_target_paths()
        if paths and self.selected_session:
            sdir = self.selected_session
            def refresh():
                self._render_session(sdir, cols=max(1, self._last_grid_cols))

            if len(paths) == 1:
                open_image_editor_dialog(self.root, paths[0], on_saved=refresh, resize_mode=True)
            else:
                open_batch_resize_dialog(self.root, paths, on_done=refresh)

    def _bulk_delete(self) -> None:
        paths = self._bulk_target_paths()
        if not paths:
            return
        if not messagebox.askyesno(
            "Toplu Silme",
            f"Seçili {len(paths)} ekran görüntüsü kalıcı olarak silinsin mi?",
            parent=self.root,
        ):
            return
        for p in paths:
            try:
                p.unlink()
            except Exception:
                pass
            self.selected_images.discard(p)
        if self.selected_session and self.selected_session.exists() and not list_session_images(self.selected_session):
            shutil.rmtree(self.selected_session, ignore_errors=True)
            self.selected_session = None
        self._load_sessions()

    def _delete_selected_session(self) -> None:
        if self.selected_session:
            self._delete_session(self.selected_session)

    def _delete_session(self, path: Path) -> None:
        if path not in self.sessions or not path.is_dir():
            return
        date, clock = session_display(path)
        if not messagebox.askyesno(
            "Oturumu Sil",
            f"{date}  {clock}\n\nOturum klasörü ve içindeki tüm dosyalar kalıcı olarak silinsin mi?",
            parent=self.root, default="no", icon="warning",
        ):
            return
        try:
            shutil.rmtree(path)
        except OSError as exc:
            messagebox.showerror("Oturum silinemedi", str(exc), parent=self.root)
        self._load_sessions()

    # ---------------------- Surukle-Birak (Drag & Drop) ----------------------
    def _point_in_widget(self, widget: tk.Misc | None, x_root: int, y_root: int) -> bool:
        if widget is None:
            return False
        try:
            if not widget.winfo_exists() or not widget.winfo_ismapped():
                return False
            wx, wy = widget.winfo_rootx(), widget.winfo_rooty()
            ww, wh = widget.winfo_width(), widget.winfo_height()
            return wx <= x_root <= wx + ww and wy <= y_root <= wy + wh
        except Exception:
            return False

    def _style_session_row(self, row: tk.Frame, accent: tk.Frame, bg: str, accent_col: str) -> None:
        try:
            accent.configure(bg=accent_col)
            row.configure(bg=bg)
            for child in row.winfo_children():
                if child is accent:
                    continue
                child.configure(bg=bg)
                for sub in child.winfo_children():
                    if isinstance(sub, tk.Frame):
                        sub.configure(bg=bg)
                        for leaf in sub.winfo_children():
                            if leaf.cget("bg") != C_GREEN_BG:
                                leaf.configure(bg=bg)
                    elif sub.cget("bg") != C_GREEN_BG:
                        sub.configure(bg=bg)
        except Exception:
            pass

    def _restore_drag_highlights(self) -> None:
        for btn, tab_key in (
            (self.nav_gallery_btn, "gallery"),
            (self.nav_vault_btn, "vault"),
            (self.nav_settings_btn, "settings"),
        ):
            if self.current_tab == tab_key:
                btn.set_style(
                    bg_color="#1B3040", hover_color="#223D50", fg_color="#A6E6FC",
                    icon_color=C_CYAN, border_color=None, left_accent=None,
                )
            else:
                btn.set_style(
                    bg_color=C_SIDEBAR, hover_color=C_CARD, fg_color=C_MUTED,
                    icon_color=C_MUTED, border_color=None, left_accent=None,
                )
        for row, accent, path in self.session_row_widgets:
            active = path == self.selected_session
            self._style_session_row(row, accent, C_CARD if active else C_SIDEBAR, C_CYAN if active else C_SIDEBAR)
        if self.vault_back_btn is not None:
            try:
                if self.vault_back_btn.winfo_exists():
                    self.vault_back_btn.set_style(
                        bg_color=C_CARD, hover_color=C_CARD_HOVER, fg_color=C_TEXT,
                        icon_color=C_TEXT, border_color=C_BORDER,
                    )
            except Exception:
                pass
        if self._drag_session_panel_temp and self.current_tab != "gallery":
            try:
                self.session_panel.pack_forget()
            except Exception:
                pass
            self._drag_session_panel_temp = False

    def _create_drag_ghost(self, drag: dict, x_root: int, y_root: int) -> None:
        ghost = tk.Toplevel(self.root)
        ghost.overrideredirect(True)
        ghost.attributes("-topmost", True)
        try:
            ghost.attributes("-alpha", 0.93)
        except Exception:
            pass
        ghost.configure(bg="#131B29")
        card = tk.Frame(
            ghost, bg="#131B29", padx=8, pady=7,
            highlightbackground="#45B89A", highlightthickness=1,
        )
        card.pack()

        top = tk.Frame(card, bg="#131B29")
        top.pack(fill="x")
        thumb_pil = drag.get("thumb_pil")
        if thumb_pil is not None:
            try:
                mini = ImageOps.fit(
                    thumb_pil.convert("RGBA"),
                    (108, 60),
                    method=Image.Resampling.LANCZOS,
                    centering=(0.5, 0.5),
                )
                canvas_img = Image.new("RGBA", (108, 60), _rgba("#111722"))
                canvas_img.alpha_composite(mini)
                out = Image.new("RGBA", (108, 60), (0, 0, 0, 0))
                out.paste(canvas_img, (0, 0), _get_rounded_mask(108, 60, 8))
                photo = ImageTk.PhotoImage(out, master=ghost)
                drag["ghost_photo"] = photo
                tk.Label(top, image=photo, bg="#131B29", bd=0).pack(side="left", padx=(0, 8))
            except Exception:
                pass

        info = tk.Frame(top, bg="#131B29")
        info.pack(side="left", fill="y")
        count = len(drag["items"])
        title = drag["label"] if len(drag["label"]) <= 22 else drag["label"][:19] + "..."
        tk.Label(info, text=title, bg="#131B29", fg=C_TEXT, font=("Segoe UI Semibold", -12), anchor="w").pack(anchor="w")
        if count > 1:
            pill = tk.Frame(info, bg="#163731", padx=6, pady=1, highlightbackground="#27584B", highlightthickness=1)
            pill.pack(anchor="w", pady=(3, 0))
            tk.Label(pill, text=f"{count} görsel", bg="#163731", fg="#82EBC7", font=("Segoe UI Semibold", -11)).pack()

        hint = tk.Label(
            info, text="Hedef klasöre sürükleyin", bg="#131B29", fg="#8EA0B8",
            font=("Segoe UI", -11), anchor="w",
        )
        hint.pack(anchor="w", pady=(4, 0))

        drag["ghost"] = ghost
        drag["ghost_badge_lbl"] = hint
        ghost.geometry(f"+{x_root + 16}+{y_root + 14}")

    def _detect_drop_target(self, kind: str, x_root: int, y_root: int) -> tuple[str, object] | None:
        if kind == "vault":
            if self._point_in_widget(self.nav_gallery_btn, x_root, y_root):
                return ("gallery_nav", None)
            if self._point_in_widget(self.sess_canvas, x_root, y_root):
                for row, _accent, sdir in self.session_row_widgets:
                    if self._point_in_widget(row, x_root, y_root):
                        return ("session", sdir)
            if (
                self.vault_back_btn is not None
                and len(self.app.vault.list_folders()) > 1
                and self._point_in_widget(self.vault_back_btn, x_root, y_root)
            ):
                return ("vault_back", None)
        elif kind == "gallery":
            if self._point_in_widget(self.nav_vault_btn, x_root, y_root):
                return ("vault_nav", None)
            if self._point_in_widget(self.sess_canvas, x_root, y_root):
                for row, _accent, sdir in self.session_row_widgets:
                    if sdir != self.selected_session and self._point_in_widget(row, x_root, y_root):
                        return ("session", sdir)
        return None

    def _update_drag_visuals(self, drag: dict) -> None:
        kind = drag["kind"]
        target = drag.get("hover_target")

        # Drag-ready state
        if kind == "vault":
            self.nav_gallery_btn.set_style(
                bg_color="#132A27", hover_color="#1A423A", fg_color="#82EBC7",
                icon_color="#82EBC7", border_color="#27584B", left_accent=None,
            )
            self.nav_vault_btn.set_style(
                bg_color="#1B3040", hover_color="#223D50", fg_color="#A6E6FC",
                icon_color=C_CYAN, border_color=None, left_accent=None,
            )
        else:
            self.nav_vault_btn.set_style(
                bg_color="#132A27", hover_color="#1A423A", fg_color="#82EBC7",
                icon_color="#82EBC7", border_color="#27584B", left_accent=None,
            )
            self.nav_gallery_btn.set_style(
                bg_color="#1B3040", hover_color="#223D50", fg_color="#A6E6FC",
                icon_color=C_CYAN, border_color=None, left_accent=None,
            )
        for row, accent, path in self.session_row_widgets:
            active = path == self.selected_session and self.current_tab == "gallery"
            self._style_session_row(row, accent, C_CARD if active else C_SIDEBAR, C_CYAN if active else C_SIDEBAR)
        if self.vault_back_btn is not None:
            try:
                if self.vault_back_btn.winfo_exists():
                    self.vault_back_btn.set_style(
                        bg_color=C_CARD, hover_color=C_CARD_HOVER, fg_color=C_TEXT,
                        icon_color=C_TEXT, border_color=C_BORDER,
                    )
            except Exception:
                pass

        hint_lbl = drag.get("ghost_badge_lbl")
        if target == ("gallery_nav", None):
            self.nav_gallery_btn.set_style(
                bg_color="#1A423A", hover_color="#1A423A", fg_color="#82EBC7",
                icon_color="#51E5AF", border_color="#51E5AF", left_accent=None,
            )
            if hint_lbl is not None:
                hint_lbl.configure(text="→ Galeri'ye (normal klasör) taşı", fg="#82EBC7")
        elif target == ("vault_nav", None):
            self.nav_vault_btn.set_style(
                bg_color="#1A423A", hover_color="#1A423A", fg_color="#82EBC7",
                icon_color="#51E5AF", border_color="#51E5AF", left_accent=None,
            )
            if hint_lbl is not None:
                hint_lbl.configure(text="→ Gizli Kasa'ya şifrele ve taşı", fg="#82EBC7")
        elif target is not None and target[0] == "session":
            tdir: Path = target[1]  # type: ignore[assignment]
            for row, accent, path in self.session_row_widgets:
                if path == tdir:
                    self._style_session_row(row, accent, "#163731", "#51E5AF")
                    break
            d_str, t_str = session_display(tdir)
            if hint_lbl is not None:
                hint_lbl.configure(text=f"→ {d_str} {t_str} klasörüne taşı", fg="#82EBC7")
        elif target == ("vault_back", None):
            if self.vault_back_btn is not None:
                try:
                    if self.vault_back_btn.winfo_exists():
                        self.vault_back_btn.set_style(
                            bg_color="#132234", hover_color="#132234", fg_color="#7AD9F5",
                            icon_color="#7AD9F5", border_color="#45B8D8",
                        )
                except Exception:
                    pass
            if hint_lbl is not None:
                hint_lbl.configure(text="→ Başka gizli klasöre taşı...", fg="#7AD9F5")
        else:
            if hint_lbl is not None:
                hint_lbl.configure(text="Hedef klasöre sürükleyin", fg="#8EA0B8")

    def _drag_press(self, event: tk.Event, kind: str, items: list[Path], label: str, thumb_pil: Image.Image | None, on_click) -> None:
        if not items:
            return
        self._cancel_drag()
        self._drag = {
            "kind": kind,
            "items": list(items),
            "label": label,
            "thumb_pil": thumb_pil,
            "on_click": on_click,
            "start_x": event.x_root,
            "start_y": event.y_root,
            "active": False,
            "ghost": None,
            "ghost_badge_lbl": None,
            "ghost_photo": None,
            "hover_target": None,
        }

    def _drag_motion(self, event: tk.Event) -> None:
        drag = self._drag
        if drag is None:
            return
        if not drag["active"]:
            if abs(event.x_root - drag["start_x"]) < 8 and abs(event.y_root - drag["start_y"]) < 8:
                return
            drag["active"] = True
            if drag["kind"] == "vault" and not self.session_panel.winfo_ismapped():
                self._populate_sidebar_sessions_only()
                self.session_panel.pack(fill="both", expand=True, pady=(14, 0))
                self._drag_session_panel_temp = True
                self.root.update_idletasks()
            self._create_drag_ghost(drag, event.x_root, event.y_root)
            try:
                self.root.configure(cursor="fleur")
            except Exception:
                pass
            self._update_drag_visuals(drag)

        ghost = drag.get("ghost")
        if ghost is not None:
            try:
                ghost.geometry(f"+{event.x_root + 16}+{event.y_root + 14}")
            except Exception:
                pass
        target = self._detect_drop_target(drag["kind"], event.x_root, event.y_root)
        if target != drag.get("hover_target"):
            drag["hover_target"] = target
            self._update_drag_visuals(drag)

    def _cancel_drag(self) -> None:
        drag = self._drag
        if drag is None:
            return
        self._drag = None
        ghost = drag.get("ghost")
        if ghost is not None:
            try:
                ghost.destroy()
            except Exception:
                pass
        try:
            self.root.configure(cursor="")
        except Exception:
            pass
        if drag.get("active"):
            self._restore_drag_highlights()

    def _drag_release(self, event: tk.Event) -> None:
        drag = self._drag
        if drag is None:
            return
        if not drag["active"]:
            self._drag = None
            cb = drag.get("on_click")
            if callable(cb):
                cb(event)
            return

        kind = drag["kind"]
        items = list(drag["items"])
        target = self._detect_drop_target(kind, event.x_root, event.y_root)
        self._cancel_drag()

        if target is None:
            return
        if kind == "vault":
            if target == ("gallery_nav", None):
                self._move_vault_items_to_normal_folder(items, target_session=None)
            elif target[0] == "session":
                self._move_vault_items_to_normal_folder(items, target_session=target[1])  # type: ignore[arg-type]
            elif target == ("vault_back", None):
                cur_id = self.active_vault_folder["id"] if self.active_vault_folder else None
                others = [f for f in self.app.vault.list_folders() if f["id"] != cur_id]
                if not others:
                    return
                chosen = others[0] if len(others) == 1 else self._pick_vault_folder_dialog(others)
                if chosen:
                    self._move_vault_items_to_vault_folder(items, chosen)
        elif kind == "gallery":
            if target == ("vault_nav", None):
                self._move_paths_to_vault(items)
            elif target[0] == "session":
                self._move_gallery_items_to_session(items, target[1])  # type: ignore[arg-type]

    def _move_vault_items_to_normal_folder(self, msv_paths: list[Path], target_session: Path | None = None) -> None:
        valid = [p for p in msv_paths if p.exists()]
        if not valid:
            return
        out_root = get_output_root(self.app.cfg)
        if target_session is not None and target_session.exists():
            dest_dir = target_session
        elif self.selected_session is not None and self.selected_session.exists():
            dest_dir = self.selected_session
        else:
            existing = (
                sorted(
                    [d for d in out_root.iterdir() if d.is_dir() and not d.name.startswith(".")],
                    key=lambda d: d.name,
                    reverse=True,
                )
                if out_root.exists()
                else []
            )
            dest_dir = existing[0] if existing else (out_root / datetime.now().strftime("%Y-%m-%d_%H-%M-%S"))
        dest_dir.mkdir(parents=True, exist_ok=True)

        moved_names: list[str] = []
        for mp in valid:
            try:
                out = self.app.vault.restore_item_to_dir(mp, dest_dir)
                moved_names.append(out.name)
            except Exception:
                log_info(f"Kasadan normal klasore tasima hatasi ({mp}):\n{traceback.format_exc()}")
        if not moved_names:
            return
        self.selected_session = dest_dir
        self._render_vault()
        d_str, _t_str = session_display(dest_dir)
        if len(moved_names) == 1:
            self._show_toast(f'"{moved_names[0]}" normal klasöre taşındı ({d_str})', color=C_GREEN)
        else:
            self._show_toast(f"{len(moved_names)} görsel normal klasöre taşındı ({d_str})", color=C_GREEN)

    def _move_gallery_items_to_session(self, paths: list[Path], target_session: Path) -> None:
        if not target_session.exists():
            return
        moved = 0
        out_root = get_output_root(self.app.cfg)
        for p in paths:
            if not p.exists():
                continue
            try:
                if p.parent.resolve() == target_session.resolve():
                    continue
            except Exception:
                pass
            dest = target_session / p.name
            idx = 2
            while dest.exists():
                dest = target_session / f"{p.stem}_{idx}{p.suffix}"
                idx += 1
            src_parent = p.parent
            try:
                shutil.move(str(p), str(dest))
                self.selected_images.discard(p)
                moved += 1
                if src_parent.exists() and src_parent != out_root and not src_parent.name.startswith("."):
                    if not any(src_parent.iterdir()):
                        src_parent.rmdir()
            except Exception:
                log_info(f"Oturumlar arasi tasima hatasi ({p}):\n{traceback.format_exc()}")
        if moved:
            self._load_sessions()
            d_str, _t_str = session_display(target_session)
            if moved == 1:
                self._show_toast(f"Görsel taşındı ({d_str})", color=C_GREEN)
            else:
                self._show_toast(f"{moved} görsel taşındı ({d_str})", color=C_GREEN)

    def _move_vault_items_to_vault_folder(self, msv_paths: list[Path], target_folder: dict) -> None:
        moved = 0
        for mp in msv_paths:
            try:
                self.app.vault.move_item_to_folder(mp, target_folder["id"])
                moved += 1
            except Exception:
                log_info(f"Kasa klasorleri arasi tasima hatasi ({mp}):\n{traceback.format_exc()}")
        if moved:
            self._render_vault()
            if moved == 1:
                self._show_toast(f'Görsel "{target_folder["name"]}" klasörüne taşındı', color=C_GREEN)
            else:
                self._show_toast(f'{moved} görsel "{target_folder["name"]}" klasörüne taşındı', color=C_GREEN)

    # ---------------------- Gizli Kasa (Vault) ----------------------
    def _build_vault(self, parent: tk.Frame) -> None:
        self.active_vault_folder: dict | None = None
        self.vault_refs: list[ImageTk.PhotoImage] = []

        self.vault_topbar = tk.Frame(parent, bg=C_BG)
        self.vault_topbar.pack(fill="x", pady=(0, 12))

        self.vault_canvas = tk.Canvas(parent, bg=C_BG, highlightthickness=0, bd=0)
        self.vault_scroll = DarkSlimScrollbar(parent, self.vault_canvas.yview, bg=C_BG)
        self.vault_inner = tk.Frame(self.vault_canvas, bg=C_BG)
        self.vault_inner.bind(
            "<Configure>", lambda _e: self.vault_canvas.configure(scrollregion=self.vault_canvas.bbox("all"))
        )
        self._vault_win = self.vault_canvas.create_window((0, 0), window=self.vault_inner, anchor="nw")
        self.vault_canvas.bind(
            "<Configure>", lambda e: self.vault_canvas.itemconfigure(self._vault_win, width=e.width)
        )
        self.vault_canvas.configure(yscrollcommand=self.vault_scroll.set)
        self.vault_canvas.pack(side="left", fill="both", expand=True)
        self.vault_scroll.pack(side="right", fill="y")

    def _clear_vault_view(self) -> None:
        self.vault_back_btn = None
        self.vault_preview_btn = None
        for w in self.vault_topbar.winfo_children():
            w.destroy()
        for w in self.vault_inner.winfo_children():
            w.destroy()
        self.vault_refs.clear()

    def _render_vault(self) -> None:
        self._clear_vault_view()
        vault = self.app.vault
        if not vault.is_initialized():
            self._render_vault_uninitialized()
            return
        if not vault.is_unlocked():
            self._render_vault_locked()
            return
        if self.active_vault_folder is not None:
            folders = vault.list_folders()
            match = next((f for f in folders if f["id"] == self.active_vault_folder["id"]), None)
            if match is not None:
                self.active_vault_folder = match
                self._render_vault_folder_items(match)
                return
            self.active_vault_folder = None
        self._render_vault_folders()

    def _build_glass_password_pill(
        self,
        parent: tk.Misc,
        pw_var: tk.StringVar,
        placeholder: str = "Kasa şifresini girin...",
        width: int = 340,
        height: int = 42,
        refs_list: list | None = None,
    ) -> tuple[tk.Canvas, tk.Entry]:
        """2x supersampled narin koyu cam sifre alani (sol kilit ikonu + placeholder + goster/gizle goz)."""
        target_refs = refs_list if refs_list is not None else self.vault_refs
        pill_bg = "#131A26"
        radius = 13
        img_normal = ImageTk.PhotoImage(
            render_rounded_rect_img(width, height, radius, pill_bg, "#243147", border_width=1),
            master=self.root,
        )
        img_focus = ImageTk.PhotoImage(
            render_rounded_rect_img(width, height, radius, pill_bg, "#45B89A", border_width=1),
            master=self.root,
        )
        ico_lock = ImageTk.PhotoImage(render_vector_icon("lock", 16, "#7F93AD"), master=self.root)
        ico_eye = ImageTk.PhotoImage(render_vector_icon("eye", 16, "#7F93AD"), master=self.root)
        ico_eye_hov = ImageTk.PhotoImage(render_vector_icon("eye", 16, "#82EBC7"), master=self.root)
        ico_eye_off = ImageTk.PhotoImage(render_vector_icon("eye_off", 16, "#7F93AD"), master=self.root)
        ico_eye_off_hov = ImageTk.PhotoImage(render_vector_icon("eye_off", 16, "#82EBC7"), master=self.root)
        target_refs.extend([img_normal, img_focus, ico_lock, ico_eye, ico_eye_hov, ico_eye_off, ico_eye_off_hov])

        wrap = tk.Canvas(parent, width=width, height=height, bg=parent.cget("bg"), highlightthickness=0, bd=0)
        bg_id = wrap.create_image(0, 0, image=img_normal, anchor="nw")
        wrap.create_image(20, height // 2, image=ico_lock, anchor="center")

        entry = tk.Entry(
            wrap,
            textvariable=pw_var,
            show="•",
            bg=pill_bg,
            fg=C_TEXT,
            insertbackground="#82EBC7",
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=("Segoe UI", -14),
        )
        wrap.create_window(40, height // 2, window=entry, anchor="w", width=width - 82, height=height - 14)

        ph_lbl = tk.Label(
            wrap,
            text=placeholder,
            bg=pill_bg,
            fg=C_DIM,
            font=("Segoe UI", -13),
            cursor="xterm",
        )
        ph_win = wrap.create_window(42, height // 2, window=ph_lbl, anchor="w")

        def sync_placeholder(*_args) -> None:
            wrap.itemconfigure(ph_win, state="hidden" if pw_var.get() else "normal")

        pw_var.trace_add("write", sync_placeholder)
        sync_placeholder()
        ph_lbl.bind("<Button-1>", lambda _e: entry.focus_set())

        revealed = {"on": False, "hov": False}
        eye_id = wrap.create_image(width - 22, height // 2, image=ico_eye, anchor="center")

        def refresh_eye() -> None:
            if revealed["on"]:
                wrap.itemconfigure(eye_id, image=ico_eye_off_hov if revealed["hov"] else ico_eye_off)
            else:
                wrap.itemconfigure(eye_id, image=ico_eye_hov if revealed["hov"] else ico_eye)

        def on_canvas_move(e: tk.Event) -> None:
            over_eye = (width - 38) <= e.x <= (width - 6) and 6 <= e.y <= (height - 6)
            if over_eye != revealed["hov"]:
                revealed["hov"] = over_eye
                wrap.configure(cursor="hand2" if over_eye else "xterm")
                refresh_eye()

        def on_canvas_click(e: tk.Event) -> None:
            if (width - 38) <= e.x <= (width - 6):
                revealed["on"] = not revealed["on"]
                entry.configure(show="" if revealed["on"] else "•")
                refresh_eye()
            entry.focus_set()

        wrap.bind("<Motion>", on_canvas_move)
        wrap.bind("<Leave>", lambda _e: (revealed.update(hov=False), refresh_eye()))
        wrap.bind("<Button-1>", on_canvas_click)
        entry.bind("<FocusIn>", lambda _e: wrap.itemconfigure(bg_id, image=img_focus))
        entry.bind("<FocusOut>", lambda _e: wrap.itemconfigure(bg_id, image=img_normal))
        return wrap, entry

    def _build_glass_text_pill(
        self,
        parent: tk.Misc,
        text_var: tk.StringVar,
        placeholder: str = "",
        icon_kind: str = "folder",
        width: int = 336,
        height: int = 42,
        refs_list: list | None = None,
    ) -> tuple[tk.Canvas, tk.Entry]:
        """2x supersampled narin koyu cam metin alani (sol vektor ikon + placeholder)."""
        target_refs = refs_list if refs_list is not None else self.vault_refs
        pill_bg = "#131A26"
        radius = 13
        img_normal = ImageTk.PhotoImage(
            render_rounded_rect_img(width, height, radius, pill_bg, "#243147", border_width=1),
            master=self.root,
        )
        img_focus = ImageTk.PhotoImage(
            render_rounded_rect_img(width, height, radius, pill_bg, "#45B89A", border_width=1),
            master=self.root,
        )
        ico_left = ImageTk.PhotoImage(render_vector_icon(icon_kind, 16, "#7F93AD"), master=self.root)
        target_refs.extend([img_normal, img_focus, ico_left])

        wrap = tk.Canvas(parent, width=width, height=height, bg=parent.cget("bg"), highlightthickness=0, bd=0)
        bg_id = wrap.create_image(0, 0, image=img_normal, anchor="nw")
        wrap.create_image(20, height // 2, image=ico_left, anchor="center")

        entry = tk.Entry(
            wrap,
            textvariable=text_var,
            bg=pill_bg,
            fg=C_TEXT,
            insertbackground="#82EBC7",
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=("Segoe UI", -14),
        )
        wrap.create_window(40, height // 2, window=entry, anchor="w", width=width - 54, height=height - 14)

        ph_lbl = tk.Label(
            wrap,
            text=placeholder,
            bg=pill_bg,
            fg=C_DIM,
            font=("Segoe UI", -13),
            cursor="xterm",
        )
        ph_win = wrap.create_window(42, height // 2, window=ph_lbl, anchor="w")

        def sync_placeholder(*_args) -> None:
            wrap.itemconfigure(ph_win, state="hidden" if text_var.get() else "normal")

        text_var.trace_add("write", sync_placeholder)
        sync_placeholder()
        ph_lbl.bind("<Button-1>", lambda _e: entry.focus_set())
        wrap.bind("<Button-1>", lambda _e: entry.focus_set())
        entry.bind("<FocusIn>", lambda _e: wrap.itemconfigure(bg_id, image=img_focus))
        entry.bind("<FocusOut>", lambda _e: wrap.itemconfigure(bg_id, image=img_normal))
        return wrap, entry

    def _build_dialog_badge(
        self,
        parent: tk.Misc,
        icon_kind: str,
        icon_color: str = "#82EBC7",
        fill_hex: str = "#122726",
        rim_hex: str = "#265549",
        size: int = 46,
        refs_list: list | None = None,
    ) -> tk.Label:
        """2x supersampled yuvarlak koyu cam ikon madalyonu."""
        target_refs = refs_list if refs_list is not None else self.vault_refs
        scale = 2
        W = size * scale
        img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse([1, 1, W - 2, W - 2], fill=_rgba(fill_hex, 255), outline=_rgba(rim_hex, 255), width=scale)
        inset = 2 * scale
        d.ellipse([inset, inset, W - 1 - inset, W - 1 - inset], outline=(255, 255, 255, 14), width=1)
        badge = img.resize((size, size), Image.Resampling.LANCZOS)
        icon_sz = max(14, round(size * 0.42))
        ico = render_vector_icon(icon_kind, icon_sz, icon_color)
        pos = ((size - icon_sz) // 2, (size - icon_sz) // 2)
        badge.alpha_composite(ico, dest=pos)
        photo = ImageTk.PhotoImage(badge, master=self.root)
        target_refs.append(photo)
        return tk.Label(parent, image=photo, bg=parent.cget("bg"), bd=0, highlightthickness=0)

    def _render_vault_uninitialized(self) -> None:
        box = tk.Frame(self.vault_inner, bg=C_BG, pady=42)
        box.pack(fill="both", expand=True)

        GlassFolderCard(
            box,
            title="Gizli Kasa",
            subtitle="Şifreli ve gizli klasör",
            locked=True,
            width=282,
            height=208,
            bg=C_BG,
            on_open=self._open_vault_setup_dialog,
        ).pack(pady=(0, 14))

        tk.Label(
            box, text="Gizli Kasanızı Oluşturun", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -20)
        ).pack()
        tk.Label(
            box,
            text="Seçtiğiniz ekran görüntüleri Windows'ta gizli (.multisnap_vault) bir klasörde\n"
                 "şifrelenerek saklanır. Uygulama gizlendiğinde veya kapandığında otomatik kilitlenir.",
            bg=C_BG, fg=C_MUTED, font=("Segoe UI", -13), justify="center", pady=8,
        ).pack()

        RoundedButton(
            box, text="Kasa Oluştur ve Şifre Belirle", icon_kind="lock", icon_color="#82EBC7",
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7", border_color="#27584B",
            radius=19, height=40, pad_x=24, bold=True, parent_bg=C_BG,
            command=self._open_vault_setup_dialog,
        ).pack(pady=(14, 0))

    def _render_vault_locked(self) -> None:
        vault = self.app.vault
        folders = vault.list_folders()
        total_items = sum(f["count"] for f in folders)

        # Ust bar bos kalir; tum ekran dengeli bir merkez sahne olarak sunulur
        stage = tk.Frame(self.vault_inner, bg=C_BG, pady=28)
        stage.pack(fill="both", expand=True)

        # Merkez odak: kilitli cam klasor(ler)
        cards_wrap = tk.Frame(stage, bg=C_BG)
        cards_wrap.pack(pady=(8, 12))

        pw_var = tk.StringVar()
        pill_wrap, pw_entry = self._build_glass_password_pill(stage, pw_var, width=340, height=44)

        if len(folders) == 1:
            f = folders[0]
            sub = f"{f['count']} şifreli görsel" if f["count"] else "Boş klasör"
            GlassFolderCard(
                cards_wrap,
                title=f["name"],
                subtitle=sub,
                locked=True,
                width=282,
                height=208,
                bg=C_BG,
                on_open=lambda: pw_entry.focus_set(),
            ).pack()
        else:
            row_frame = tk.Frame(cards_wrap, bg=C_BG)
            row_frame.pack()
            for idx, f in enumerate(folders):
                if idx > 0 and idx % 3 == 0:
                    row_frame = tk.Frame(cards_wrap, bg=C_BG)
                    row_frame.pack()
                sub = f"{f['count']} şifreli görsel" if f["count"] else "Boş klasör"
                GlassFolderCard(
                    row_frame,
                    title=f["name"],
                    subtitle=sub,
                    locked=True,
                    width=236,
                    height=176,
                    bg=C_BG,
                    on_open=lambda: pw_entry.focus_set(),
                ).pack(side="left", padx=8, pady=6)

        tk.Label(
            stage, text="Kasa Şifre Korumalı", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -19)
        ).pack(pady=(2, 2))
        tk.Label(
            stage,
            text=f"{len(folders)} klasör  •  {total_items} şifreli görsel",
            bg=C_BG, fg=C_MUTED, font=("Segoe UI", -13),
        ).pack(pady=(0, 18))

        pill_wrap.pack()

        err_lbl = tk.Label(stage, text="", bg=C_BG, fg="#FDA4AF", font=("Segoe UI Semibold", -12))
        err_lbl.pack(pady=(6, 8))

        def try_unlock() -> None:
            pw = pw_var.get()
            if not pw:
                err_lbl.configure(text="Lütfen kasa şifrenizi girin.")
                pw_entry.focus_set()
                return
            if vault.unlock(pw):
                self._show_toast("Gizli Kasa açıldı", color=C_GREEN)
                self._render_vault()
            else:
                err_lbl.configure(text="Şifre hatalı — tekrar deneyin.")
                pw_var.set("")
                pw_entry.focus_set()

        RoundedButton(
            stage, text="Kilidi Aç", icon_kind="unlock", icon_color="#82EBC7",
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7", border_color="#27584B",
            radius=19, height=40, width=180, bold=True, parent_bg=C_BG, command=try_unlock,
        ).pack(pady=(2, 6))

        pw_entry.bind("<Return>", lambda _e: try_unlock())
        pw_entry.focus_set()

    def _render_vault_folders(self) -> None:
        vault = self.app.vault
        folders = vault.list_folders()

        status_pill = tk.Frame(
            self.vault_topbar, bg="#0D291C", padx=12, pady=6,
            highlightbackground="#1F4D37", highlightthickness=1,
        )
        status_pill.pack(side="left")
        tk.Label(status_pill, text="●  Kasa açık", bg="#0D291C", fg=C_GREEN, font=("Segoe UI Semibold", -12)).pack()

        tk.Label(
            self.vault_topbar, text=f"{len(folders)} gizli klasör", bg=C_BG, fg=C_DIM, font=("Segoe UI", -13)
        ).pack(side="left", padx=(12, 0))

        RoundedButton(
            self.vault_topbar, text="Kilitle", icon_kind="lock",
            bg_color=C_BG, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=None,
            radius=8, height=34, font_size=9, pad_x=10, parent_bg=C_BG, command=self._lock_vault_now,
        ).pack(side="right", padx=(2, 0))

        RoundedButton(
            self.vault_topbar, text="Şifre değiştir", icon_kind="settings",
            bg_color=C_BG, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=None,
            radius=8, height=34, font_size=9, pad_x=10, parent_bg=C_BG, command=self._open_vault_change_pw_dialog,
        ).pack(side="right", padx=(2, 6))

        RoundedButton(
            self.vault_topbar, text="Yeni klasör", icon_kind="plus", icon_color="#82EBC7",
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7", border_color="#27584B",
            radius=17, height=34, font_size=9, pad_x=14, bold=True, parent_bg=C_BG,
            command=self._open_vault_new_folder_dialog,
        ).pack(side="right", padx=(0, 8))

        grid = tk.Frame(self.vault_inner, bg=C_BG, pady=8)
        grid.pack(fill="both", expand=True)
        cols = 3
        for idx, f in enumerate(folders):
            items = vault.list_items(f["id"])
            previews: list[Image.Image] = []
            for it in items[:3]:
                try:
                    previews.append(vault.read_image(it["path"]))
                except Exception:
                    pass
            sub = f"{len(items)} görsel" if items else "Boş klasör"

            def _open_f(folder=f):
                self.active_vault_folder = folder
                self._render_vault()

            def _menu_f(ev: tk.Event, folder=f):
                menu_items = [
                    {"label": "Klasörü Aç", "icon": "folder", "accent": True, "command": lambda fo=folder: _open_f(fo)},
                    {"label": "Yeniden Adlandır...", "icon": "settings", "command": lambda fo=folder: self._rename_vault_folder(fo)},
                    {"label": "Tümünü Dışa Aktar...", "icon": "save", "command": lambda fo=folder: self._export_vault_folder(fo)},
                    {"sep": True},
                    {"label": "Klasörü Sil", "icon": "trash", "danger": True, "command": lambda fo=folder: self._delete_vault_folder(fo)},
                ]
                FluentPopupMenu(self.root, menu_items, ev.x_root + 4, ev.y_root + 4, title=folder["name"])

            card = GlassFolderCard(
                grid,
                title=f["name"],
                subtitle=sub,
                previews=previews,
                locked=False,
                width=252,
                height=188,
                bg=C_BG,
                on_open=_open_f,
                on_menu=_menu_f,
            )
            card.grid(row=idx // cols, column=idx % cols, padx=10, pady=10, sticky="n")

    def _render_vault_folder_items(self, folder: dict) -> None:
        vault = self.app.vault
        items = vault.list_items(folder["id"])

        self.vault_back_btn = RoundedButton(
            self.vault_topbar, text="Kasaya Dön", icon_kind="back",
            bg_color=C_CARD, hover_color=C_CARD_HOVER, fg_color=C_TEXT, border_color=C_BORDER,
            radius=8, height=34, font_size=9, pad_x=12, parent_bg=C_BG,
            command=self._vault_back_to_folders,
        )
        self.vault_back_btn.pack(side="left", padx=(0, 12))

        tk.Label(
            self.vault_topbar, text=f"{folder['name']}   •   {len(items)} şifreli görsel",
            bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -16),
        ).pack(side="left")

        RoundedButton(
            self.vault_topbar, text="Kilitle", icon_kind="lock",
            bg_color=C_CARD, hover_color=C_CARD_HOVER, fg_color=C_TEXT, border_color=C_BORDER,
            radius=8, height=34, font_size=9, pad_x=12, parent_bg=C_BG, command=self._lock_vault_now,
        ).pack(side="right", padx=(6, 0))

        RoundedButton(
            self.vault_topbar, text="Görsel Ekle...", icon_kind="plus",
            bg_color=C_CYAN_BG, hover_color="#0E3B52", fg_color=C_CYAN, border_color=C_CYAN,
            radius=8, height=34, font_size=9, pad_x=12, bold=True, parent_bg=C_BG,
            command=lambda: self._add_external_to_vault(folder["id"]),
        ).pack(side="right")

        cur_px = self.preview_size.get() if hasattr(self, "preview_size") else PREVIEW_BASE_PX
        self.vault_preview_btn = RoundedButton(
            self.vault_topbar,
            text=f"Önizleme  %{preview_px_to_pct(cur_px)}  ▾",
            icon_kind="gallery",
            icon_color="#7AD9F5",
            bg_color="#131B29",
            hover_color=C_CARD_HOVER,
            fg_color=C_TEXT,
            border_color="#253349",
            height=34,
            font_size=9,
            pad_x=11,
            radius=9,
            parent_bg=C_BG,
            command=lambda: self._toggle_preview_popover(self.vault_preview_btn),
        )
        self.vault_preview_btn.pack(side="right", padx=(0, 6))

        if not items:
            empty = tk.Frame(self.vault_inner, bg=C_BG, pady=56)
            empty.pack(fill="both", expand=True)
            tk.Label(empty, text="Bu gizli klasör henüz boş", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -16)).pack()
            tk.Label(
                empty, text="Galerideki görsellerden 'Kasaya taşı' diyebilir veya yukarıdan görsel ekleyebilirsiniz.",
                bg=C_BG, fg=C_MUTED, font=("Segoe UI", -13), pady=6,
            ).pack()
            return

        grid = tk.Frame(self.vault_inner, bg=C_BG)
        grid.pack(fill="both", expand=True)
        pw = self.preview_size.get() if hasattr(self, "preview_size") else 192
        cols = max(1, max(400, self.vault_canvas.winfo_width()) // (pw + 30))

        for idx, it in enumerate(items):
            msv_path = it["path"]
            orig_name = it["orig_name"]
            card = tk.Frame(
                grid, bg=C_BG, padx=4, pady=5, highlightbackground=C_BG, highlightthickness=1, cursor="hand2"
            )
            card.grid(row=idx // cols, column=idx % cols, padx=7, pady=7, sticky="nsew")

            card_thumb: Image.Image | None = None
            try:
                raw_img = vault.read_image(msv_path)
                dims = f"{raw_img.width} × {raw_img.height}"
                tw, th = pw, round(pw * 0.56)
                fitted = ImageOps.fit(raw_img, (tw, th), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
                bg_img = Image.new("RGBA", (tw, th), _rgba("#111722"))
                bg_img.alpha_composite(fitted)
                out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
                out.paste(bg_img, (0, 0), _get_rounded_mask(tw, th, 13))
                card_thumb = out
                photo = ImageTk.PhotoImage(out, master=self.root)
                self.vault_refs.append(photo)
                img_lbl = tk.Label(card, image=photo, bg=C_BG, cursor="hand2")
                img_lbl.pack()
            except Exception:
                dims = "Şifre/dosya hatası"
                img_lbl = tk.Label(card, text=dims, bg=C_CARD, fg="#FDA4AF", width=22, height=6)
                img_lbl.pack()

            row = tk.Frame(card, bg=C_BG)
            row.pack(fill="x", pady=(6, 0))
            dots = tk.Label(row, text="⋮", bg=C_BG, fg=C_MUTED, font=("Segoe UI Semibold", -16), padx=5, cursor="hand2")
            dots.pack(side="right")
            if pw >= 168:
                tk.Label(row, text=dims, bg=C_BG, fg=C_DIM, font=("Segoe UI", -11)).pack(side="right", padx=4)
            else:
                tk.Label(card, text=dims, bg=C_BG, fg=C_DIM, font=("Segoe UI", -11)).pack(anchor="w")
            fn_lbl = preview_filename(row, orig_name)

            def _edit_item(mp: Path = msv_path):
                tmp_path = vault.decrypt_to_temp(mp)
                def on_saved():
                    vault.save_decrypted_back(mp, tmp_path)
                    self._render_vault()
                open_image_editor_dialog(self.root, tmp_path, on_saved=on_saved)

            def _copy_item(mp: Path = msv_path):
                tmp_path = vault.decrypt_to_temp(mp)
                copy_single_image_to_clipboard(tmp_path)
                self._show_toast("Şifreli görsel panoya kopyalandı")

            def _export_one(mp: Path = msv_path):
                dest = filedialog.askdirectory(parent=self.root, title="Şifresiz Dışa Aktarma Klasörü Seçin")
                if dest:
                    out_p = vault.export_item(mp, Path(dest))
                    self._show_toast(f"Dışa aktarıldı: {out_p.name}")

            def _delete_one(mp: Path = msv_path, nm: str = orig_name):
                if messagebox.askyesno("Kasadan Sil", f'"{nm}" kalıcı olarak silinsin mi?', parent=self.root):
                    vault.delete_item(mp)
                    self._render_vault()
                    self._show_toast(f"{nm} silindi", color=C_MUTED)

            def _open_item_menu(ev: tk.Event, mp: Path = msv_path, nm: str = orig_name):
                m_items = [
                    {"label": "Düzenle / Kırp...", "icon": "crop", "accent": True, "command": lambda: _edit_item(mp)},
                    {"label": "Panoya Kopyala", "icon": "copy", "command": lambda: _copy_item(mp)},
                    {"label": "Normal Klasöre Taşı (Galeri)", "icon": "folder", "command": lambda: self._move_vault_items_to_normal_folder([mp])},
                    {"label": "Şifresiz Dışa Aktar...", "icon": "save", "command": lambda: _export_one(mp)},
                    {"sep": True},
                    {"label": "Kalıcı Olarak Sil", "icon": "trash", "danger": True, "command": lambda: _delete_one(mp, nm)},
                ]
                FluentPopupMenu(self.root, m_items, ev.x_root + 4, ev.y_root + 4, title=nm)

            img_lbl.bind(
                "<ButtonPress-1>",
                lambda e, mp=msv_path, nm=orig_name, tp=card_thumb: self._drag_press(
                    e, kind="vault", items=[mp], label=nm, thumb_pil=tp,
                    on_click=lambda _ev, m=mp: _edit_item(m),
                ),
            )
            img_lbl.bind("<B1-Motion>", self._drag_motion)
            img_lbl.bind("<ButtonRelease-1>", self._drag_release)
            img_lbl.bind("<Button-3>", lambda e, mp=msv_path, nm=orig_name: _open_item_menu(e, mp, nm))
            fn_lbl.configure(cursor="hand2")
            fn_lbl.bind(
                "<ButtonPress-1>",
                lambda e, mp=msv_path, nm=orig_name, tp=card_thumb: self._drag_press(
                    e, kind="vault", items=[mp], label=nm, thumb_pil=tp,
                    on_click=lambda _ev, m=mp: _edit_item(m),
                ),
                add="+",
            )
            fn_lbl.bind("<B1-Motion>", self._drag_motion, add="+")
            fn_lbl.bind("<ButtonRelease-1>", self._drag_release, add="+")
            dots.bind("<Button-1>", lambda e, mp=msv_path, nm=orig_name: _open_item_menu(e, mp, nm))
            dots.bind("<Enter>", lambda _e, b=dots: b.configure(fg=C_CYAN))
            dots.bind("<Leave>", lambda _e, b=dots: b.configure(fg=C_MUTED))

    def _vault_back_to_folders(self) -> None:
        self.active_vault_folder = None
        self._render_vault()

    def _lock_vault_now(self) -> None:
        self.app.vault.lock()
        self.active_vault_folder = None
        self._render_vault()
        self._show_toast("Gizli Kasa kilitlendi", color=C_CYAN)

    def _open_vault_dialog_shell(self, title: str, width: int = 400, height: int = 270) -> tuple[tk.Toplevel, tk.Frame]:
        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.geometry(f"{width}x{height}")
        dlg.resizable(False, False)
        dlg.configure(bg=C_BG)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg._refs = []  # type: ignore[attr-defined]
        apply_window_icon_everywhere(dlg)
        apply_win11_dark_chrome(dlg, caption_hex=C_BG, border_hex="#233046")
        dlg.update_idletasks()
        self.root.update_idletasks()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        if rw > 100 and rh > 100:
            x = self.root.winfo_rootx() + (rw - width) // 2
            y = self.root.winfo_rooty() + (rh - height) // 2
        else:
            sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
            x, y = (sw - width) // 2, (sh - height) // 2
        dlg.geometry(f"+{x}+{y}")
        body = tk.Frame(dlg, bg=C_BG, padx=28)
        body.pack(fill="both", expand=True, pady=(14, 22))
        return dlg, body

    def _open_vault_setup_dialog(self, on_done=None) -> bool:
        dlg, body = self._open_vault_dialog_shell("Gizli Kasa Oluştur", 412, 378)
        refs = dlg._refs  # type: ignore[attr-defined]
        self._build_dialog_badge(
            body, "lock", icon_color="#82EBC7", fill_hex="#122726", rim_hex="#265549", size=46, refs_list=refs,
        ).pack(pady=(0, 10))
        tk.Label(body, text="Gizli Kasa Şifresi Belirle", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -18)).pack()
        tk.Label(
            body, text="Şifre unutulursa şifrelenmiş görseller kurtarılamaz.",
            bg=C_BG, fg="#8EA0B8", font=("Segoe UI", -12),
        ).pack(pady=(3, 18))

        pw1, pw2 = tk.StringVar(), tk.StringVar()
        p1_wrap, p1_ent = self._build_glass_password_pill(
            body, pw1, placeholder=f"Yeni şifre (en az {MIN_PASSWORD_LEN} karakter)", width=352, height=42, refs_list=refs,
        )
        p1_wrap.pack()
        p2_wrap, _p2_ent = self._build_glass_password_pill(
            body, pw2, placeholder="Şifreyi tekrar girin", width=352, height=42, refs_list=refs,
        )
        p2_wrap.pack(pady=(10, 0))
        p1_ent.focus_set()

        err = tk.Label(body, text="", bg=C_BG, fg="#FDA4AF", font=("Segoe UI", -12))
        err.pack(pady=(7, 0))
        res = {"ok": False}

        def submit() -> None:
            a, b = pw1.get(), pw2.get()
            if len(a) < MIN_PASSWORD_LEN:
                err.configure(text=f"Şifre en az {MIN_PASSWORD_LEN} karakter olmalıdır.")
                p1_ent.focus_set()
                return
            if a != b:
                err.configure(text="Şifreler eşleşmiyor.")
                return
            self.app.vault.setup(a)
            res["ok"] = True
            dlg.destroy()
            self._show_toast("Gizli Kasa oluşturuldu ve açıldı", color=C_GREEN)
            if callable(on_done):
                on_done()
            elif self.current_tab == "vault":
                self._render_vault()

        foot = tk.Frame(body, bg=C_BG)
        foot.pack(side="bottom", pady=(10, 0))
        RoundedButton(
            foot, text="İptal", bg_color="#151D2B", hover_color="#1E293B", fg_color="#9AA9BE",
            border_color="#243146", radius=18, height=36, width=96, font_size=9, parent_bg=C_BG,
            command=dlg.destroy,
        ).pack(side="left", padx=(0, 8))
        RoundedButton(
            foot, text="Kasa Oluştur", icon_kind="lock", icon_color="#82EBC7",
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7", border_color="#27584B",
            radius=18, height=36, width=148, font_size=9, bold=True, parent_bg=C_BG, command=submit,
        ).pack(side="left")
        dlg.bind("<Return>", lambda _e: submit())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.wait_window()
        return res["ok"]

    def _open_vault_unlock_modal(self) -> bool:
        dlg, body = self._open_vault_dialog_shell("Gizli Kasa Kilidini Aç", 396, 288)
        refs = dlg._refs  # type: ignore[attr-defined]
        self._build_dialog_badge(
            body, "lock", icon_color="#82EBC7", fill_hex="#122726", rim_hex="#265549", size=46, refs_list=refs,
        ).pack(pady=(0, 10))
        tk.Label(body, text="Gizli Kasa Kilidini Aç", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -18)).pack()
        tk.Label(
            body, text="Devam etmek için kasa şifrenizi girin",
            bg=C_BG, fg="#8EA0B8", font=("Segoe UI", -12),
        ).pack(pady=(3, 18))
        pw_var = tk.StringVar()
        pill_wrap, ent = self._build_glass_password_pill(
            body, pw_var, placeholder="Kasa şifrenizi girin...", width=336, height=42, refs_list=refs,
        )
        pill_wrap.pack()
        ent.focus_set()
        err = tk.Label(body, text="", bg=C_BG, fg="#FDA4AF", font=("Segoe UI", -12))
        err.pack(pady=(7, 0))
        res = {"ok": False}

        def submit() -> None:
            if self.app.vault.unlock(pw_var.get()):
                res["ok"] = True
                dlg.destroy()
            else:
                err.configure(text="Şifre hatalı — tekrar deneyin.")
                pw_var.set("")
                ent.focus_set()

        foot = tk.Frame(body, bg=C_BG)
        foot.pack(side="bottom", pady=(10, 0))
        RoundedButton(
            foot, text="İptal", bg_color="#151D2B", hover_color="#1E293B", fg_color="#9AA9BE",
            border_color="#243146", radius=18, height=36, width=96, font_size=9, parent_bg=C_BG,
            command=dlg.destroy,
        ).pack(side="left", padx=(0, 8))
        RoundedButton(
            foot, text="Kilidi Aç", icon_kind="unlock", icon_color="#82EBC7",
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7", border_color="#27584B",
            radius=18, height=36, width=136, font_size=9, bold=True, parent_bg=C_BG, command=submit,
        ).pack(side="left")
        dlg.bind("<Return>", lambda _e: submit())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.wait_window()
        return res["ok"]

    def _open_vault_change_pw_dialog(self) -> None:
        dlg, body = self._open_vault_dialog_shell("Kasa Şifresini Değiştir", 412, 430)
        refs = dlg._refs  # type: ignore[attr-defined]
        self._build_dialog_badge(
            body, "lock", icon_color="#82EBC7", fill_hex="#122726", rim_hex="#265549", size=46, refs_list=refs,
        ).pack(pady=(0, 10))
        tk.Label(body, text="Kasa Şifresini Değiştir", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -18)).pack()
        tk.Label(
            body, text="Mevcut şifrenizi doğrulayıp yeni şifre belirleyin",
            bg=C_BG, fg="#8EA0B8", font=("Segoe UI", -12),
        ).pack(pady=(3, 18))
        old_v, n1_v, n2_v = tk.StringVar(), tk.StringVar(), tk.StringVar()
        old_wrap, old_ent = self._build_glass_password_pill(
            body, old_v, placeholder="Mevcut şifreniz", width=352, height=42, refs_list=refs,
        )
        old_wrap.pack()
        n1_wrap, _n1_ent = self._build_glass_password_pill(
            body, n1_v, placeholder=f"Yeni şifre (en az {MIN_PASSWORD_LEN} karakter)", width=352, height=42, refs_list=refs,
        )
        n1_wrap.pack(pady=(10, 0))
        n2_wrap, _n2_ent = self._build_glass_password_pill(
            body, n2_v, placeholder="Yeni şifre (tekrar)", width=352, height=42, refs_list=refs,
        )
        n2_wrap.pack(pady=(10, 0))
        old_ent.focus_set()

        err = tk.Label(body, text="", bg=C_BG, fg="#FDA4AF", font=("Segoe UI", -12))
        err.pack(pady=(7, 0))

        def submit() -> None:
            if len(n1_v.get()) < MIN_PASSWORD_LEN:
                err.configure(text=f"Yeni şifre en az {MIN_PASSWORD_LEN} karakter olmalıdır.")
                return
            if n1_v.get() != n2_v.get():
                err.configure(text="Yeni şifreler eşleşmiyor.")
                return
            if self.app.vault.change_password(old_v.get(), n1_v.get()):
                dlg.destroy()
                self._show_toast("Kasa şifresi güncellendi ve dosyalar yeniden şifrelendi", color=C_GREEN)
            else:
                err.configure(text="Mevcut şifre hatalı.")
                old_ent.focus_set()

        foot = tk.Frame(body, bg=C_BG)
        foot.pack(side="bottom", pady=(10, 0))
        RoundedButton(
            foot, text="İptal", bg_color="#151D2B", hover_color="#1E293B", fg_color="#9AA9BE",
            border_color="#243146", radius=18, height=36, width=96, font_size=9, parent_bg=C_BG,
            command=dlg.destroy,
        ).pack(side="left", padx=(0, 8))
        RoundedButton(
            foot, text="Güncelle", icon_kind="lock", icon_color="#82EBC7",
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7", border_color="#27584B",
            radius=18, height=36, width=136, font_size=9, bold=True, parent_bg=C_BG, command=submit,
        ).pack(side="left")
        dlg.bind("<Return>", lambda _e: submit())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.wait_window()

    def _open_vault_new_folder_dialog(self) -> None:
        dlg, body = self._open_vault_dialog_shell("Yeni Gizli Klasör", 396, 278)
        refs = dlg._refs  # type: ignore[attr-defined]
        self._build_dialog_badge(
            body, "folder", icon_color="#7AD9F5", fill_hex="#132234", rim_hex="#264564", size=46, refs_list=refs,
        ).pack(pady=(0, 10))
        tk.Label(body, text="Yeni Gizli Klasör", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -18)).pack()
        tk.Label(
            body, text="Gizli klasörünüz için bir ad belirleyin",
            bg=C_BG, fg="#8EA0B8", font=("Segoe UI", -12),
        ).pack(pady=(3, 18))
        name_var = tk.StringVar()
        name_wrap, ent = self._build_glass_text_pill(
            body, name_var, placeholder="Örn: Belgeler, Kişisel...", icon_kind="folder",
            width=336, height=42, refs_list=refs,
        )
        name_wrap.pack()
        ent.focus_set()

        def submit() -> None:
            name = name_var.get().strip()
            if not name:
                return
            self.app.vault.create_folder(name)
            dlg.destroy()
            self._render_vault()
            self._show_toast(f'"{name}" klasörü oluşturuldu', color=C_GREEN)

        foot = tk.Frame(body, bg=C_BG)
        foot.pack(side="bottom", pady=(10, 0))
        RoundedButton(
            foot, text="İptal", bg_color="#151D2B", hover_color="#1E293B", fg_color="#9AA9BE",
            border_color="#243146", radius=18, height=36, width=96, font_size=9, parent_bg=C_BG,
            command=dlg.destroy,
        ).pack(side="left", padx=(0, 8))
        RoundedButton(
            foot, text="Oluştur", icon_kind="plus", icon_color="#82EBC7",
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7", border_color="#27584B",
            radius=18, height=36, width=130, font_size=9, bold=True, parent_bg=C_BG, command=submit,
        ).pack(side="left")
        dlg.bind("<Return>", lambda _e: submit())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.wait_window()

    def _rename_vault_folder(self, folder: dict) -> None:
        dlg, body = self._open_vault_dialog_shell("Klasörü Yeniden Adlandır", 396, 278)
        refs = dlg._refs  # type: ignore[attr-defined]
        self._build_dialog_badge(
            body, "folder", icon_color="#7AD9F5", fill_hex="#132234", rim_hex="#264564", size=46, refs_list=refs,
        ).pack(pady=(0, 10))
        tk.Label(body, text="Yeniden Adlandır", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -18)).pack()
        tk.Label(
            body, text="Klasörün yeni adını yazın",
            bg=C_BG, fg="#8EA0B8", font=("Segoe UI", -12),
        ).pack(pady=(3, 18))
        name_var = tk.StringVar(value=folder["name"])
        name_wrap, ent = self._build_glass_text_pill(
            body, name_var, placeholder="Klasör adı...", icon_kind="folder",
            width=336, height=42, refs_list=refs,
        )
        name_wrap.pack()
        ent.select_range(0, "end")
        ent.focus_set()

        def submit() -> None:
            if name_var.get().strip():
                self.app.vault.rename_folder(folder["id"], name_var.get().strip())
                dlg.destroy()
                self._render_vault()

        foot = tk.Frame(body, bg=C_BG)
        foot.pack(side="bottom", pady=(10, 0))
        RoundedButton(
            foot, text="İptal", bg_color="#151D2B", hover_color="#1E293B", fg_color="#9AA9BE",
            border_color="#243146", radius=18, height=36, width=96, font_size=9, parent_bg=C_BG,
            command=dlg.destroy,
        ).pack(side="left", padx=(0, 8))
        RoundedButton(
            foot, text="Kaydet", icon_color="#82EBC7",
            bg_color="#163731", hover_color="#205044", fg_color="#82EBC7", border_color="#27584B",
            radius=18, height=36, width=130, font_size=9, bold=True, parent_bg=C_BG, command=submit,
        ).pack(side="left")
        dlg.bind("<Return>", lambda _e: submit())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.wait_window()

    def _export_vault_folder(self, folder: dict) -> None:
        dest = filedialog.askdirectory(parent=self.root, title=f'"{folder["name"]}" Klasörünü Şifresiz Dışa Aktar')
        if not dest:
            return
        items = self.app.vault.list_items(folder["id"])
        for it in items:
            self.app.vault.export_item(it["path"], Path(dest))
        self._show_toast(f"{len(items)} görsel dışa aktarıldı", color=C_GREEN)

    def _delete_vault_folder(self, folder: dict) -> None:
        if messagebox.askyesno(
            "Gizli Klasörü Sil",
            f'"{folder["name"]}" ve içindeki tüm şifreli görseller kalıcı olarak silinsin mi?',
            parent=self.root,
        ):
            self.app.vault.delete_folder(folder["id"])
            if self.active_vault_folder and self.active_vault_folder["id"] == folder["id"]:
                self.active_vault_folder = None
            self._render_vault()
            self._show_toast(f'"{folder["name"]}" silindi', color=C_MUTED)

    def _add_external_to_vault(self, folder_id: str) -> None:
        files = filedialog.askopenfilenames(
            parent=self.root,
            title="Kasaya Şifreleyerek Eklenecek Görselleri Seçin",
            filetypes=[("Görseller", "*.png;*.jpg;*.jpeg;*.webp;*.bmp")],
        )
        if not files:
            return
        for fp in files:
            self.app.vault.add_file(folder_id, Path(fp), delete_source=False)
        self._render_vault()
        self._show_toast(f"{len(files)} görsel kasaya şifrelenerek eklendi", color=C_GREEN)

    def _pick_vault_folder_dialog(self, folders: list[dict]) -> dict | None:
        if not folders:
            return None
        if len(folders) == 1:
            return folders[0]
        dlg, body = self._open_vault_dialog_shell("Hedef Gizli Klasör", 388, min(440, 178 + len(folders) * 48))
        refs = dlg._refs  # type: ignore[attr-defined]
        self._build_dialog_badge(
            body, "folder", icon_color="#7AD9F5", fill_hex="#132234", rim_hex="#264564", size=46, refs_list=refs,
        ).pack(pady=(0, 10))
        tk.Label(body, text="Hedef Gizli Klasör", bg=C_BG, fg=C_TEXT, font=("Segoe UI Semibold", -18)).pack()
        tk.Label(
            body, text="Görseller hangi gizli klasöre şifrelensin?",
            bg=C_BG, fg="#8EA0B8", font=("Segoe UI", -12),
        ).pack(pady=(3, 14))
        chosen: dict = {"folder": None}
        for f in folders:
            def _pick(fo=f):
                chosen["folder"] = fo
                dlg.destroy()
            RoundedButton(
                body, text=f"{f['name']}  ({f['count']})", icon_kind="folder", icon_color="#7AD9F5",
                align="left", pad_x=14,
                bg_color="#131A26", hover_color="#1C273A", fg_color=C_TEXT, border_color="#243147",
                radius=12, height=40, parent_bg=C_BG, command=_pick,
            ).pack(fill="x", pady=4)
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.wait_window()
        return chosen["folder"]

    def _move_paths_to_vault(self, paths: list[Path]) -> None:
        valid = [p for p in paths if p.exists()]
        if not valid:
            return
        vault = self.app.vault
        if not vault.is_initialized():
            if not self._open_vault_setup_dialog():
                return
        elif not vault.is_unlocked():
            if not self._open_vault_unlock_modal():
                return
        folders = vault.list_folders()
        target = self._pick_vault_folder_dialog(folders) if folders else vault.create_folder("Gizli Kasa")
        if not target:
            return
        count = 0
        for p in valid:
            try:
                vault.add_file(target["id"], p, delete_source=True)
                self.selected_images.discard(p)
                count += 1
            except Exception:
                log_info(f"Kasaya tasima hatasi ({p}):\n{traceback.format_exc()}")
        self._load_sessions()
        self._show_toast(f"{count} görsel \"{target['name']}\" kasasına şifrelendi", color=C_GREEN)

    def _bulk_move_to_vault(self) -> None:
        self._move_paths_to_vault(self._bulk_target_paths())

    # ---------------------- Ayarlar (Kaydirilabilir + Kayit Klasoru) ----------------------
    def _build_settings(self, parent: tk.Frame) -> None:
        self.settings_canvas = tk.Canvas(parent, bg=C_BG, highlightthickness=0, bd=0)
        self.settings_scroll = DarkSlimScrollbar(parent, self.settings_canvas.yview, bg=C_BG)
        body = tk.Frame(self.settings_canvas, bg=C_BG)
        body.bind(
            "<Configure>", lambda _e: self.settings_canvas.configure(scrollregion=self.settings_canvas.bbox("all"))
        )
        swin = self.settings_canvas.create_window((0, 0), window=body, anchor="nw")
        self.settings_canvas.bind("<Configure>", lambda e: self.settings_canvas.itemconfigure(swin, width=e.width - 6))
        self.settings_canvas.configure(yscrollcommand=self.settings_scroll.set)
        self.settings_canvas.pack(side="left", fill="both", expand=True)
        self.settings_scroll.pack(side="right", fill="y")

        # Kart 1: Global Kisayollar
        card1 = tk.Frame(body, bg=C_CARD, padx=22, pady=18, highlightbackground=C_BORDER, highlightthickness=1)
        card1.pack(fill="x", pady=(0, 14))

        tk.Label(card1, text="Global Kısayollar", bg=C_CARD, fg=C_TEXT, font=("Segoe UI Semibold", -17)).pack(anchor="w")
        tk.Label(
            card1, text="Değiştiricilere tıklayın veya tuş kutusuna tıklayıp klavyeden istediğiniz tuşa/kombinasyona basın.",
            bg=C_CARD, fg=C_MUTED, font=("Segoe UI", -13),
        ).pack(anchor="w", pady=(2, 14))

        self.pri_mods_state: dict[str, bool] = {}
        self.pri_mod_btns: dict[str, RoundedButton] = {}
        self.pri_key_var = tk.StringVar(value="F")
        self.pri_vk: int = 0x46

        self.bkp_enabled_var = tk.BooleanVar(value=True)
        self.bkp_mods_state: dict[str, bool] = {}
        self.bkp_mod_btns: dict[str, RoundedButton] = {}
        self.bkp_key_var = tk.StringVar(value="F")
        self.bkp_vk: int = 0x46

        self._recording_which: str | None = None
        self._rec_press_id: str | None = None
        self._rec_release_id: str | None = None

        r1 = tk.Frame(card1, bg=C_CARD)
        r1.pack(fill="x", pady=(0, 12))
        tk.Label(r1, text="Ana Kısayol", bg=C_CARD, fg=C_TEXT, width=14, anchor="w", font=("Segoe UI Semibold", -14)).pack(side="left")
        for m in MOD_OPTIONS:
            btn = RoundedButton(
                r1, text=m.capitalize(), width=62, height=32, radius=7, font_size=9, bold=True,
                bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=C_BORDER,
                parent_bg=C_CARD, command=lambda mod=m: self._toggle_mod("pri", mod),
            )
            btn.pack(side="left", padx=(0, 6))
            self.pri_mod_btns[m] = btn
        tk.Label(r1, text="+", bg=C_CARD, fg=C_DIM, font=("Segoe UI Semibold", -14)).pack(side="left", padx=6)
        self.pri_key_btn, self.pri_quick_btn = self._create_key_recorder(r1, "pri")
        self.pri_key_btn.pack(side="left")
        self.pri_quick_btn.pack(side="left", padx=(4, 0))

        tk.Frame(card1, bg=C_BORDER, height=1).pack(fill="x", pady=(2, 12))

        r2 = tk.Frame(card1, bg=C_CARD)
        r2.pack(fill="x")
        r2_lbl = tk.Frame(r2, bg=C_CARD, width=118, height=34)
        r2_lbl.pack(side="left")
        r2_lbl.pack_propagate(False)
        ToggleSwitch(r2_lbl, self.bkp_enabled_var, parent_bg=C_CARD).pack(side="left", padx=(0, 8))
        tk.Label(r2_lbl, text="Yedek", bg=C_CARD, fg=C_MUTED, font=("Segoe UI", -14)).pack(side="left")

        for m in MOD_OPTIONS:
            btn = RoundedButton(
                r2, text=m.capitalize(), width=62, height=32, radius=7, font_size=9, bold=True,
                bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=C_BORDER,
                parent_bg=C_CARD, command=lambda mod=m: self._toggle_mod("bkp", mod),
            )
            btn.pack(side="left", padx=(0, 6))
            self.bkp_mod_btns[m] = btn
        tk.Label(r2, text="+", bg=C_CARD, fg=C_DIM, font=("Segoe UI Semibold", -14)).pack(side="left", padx=6)
        self.bkp_key_btn, self.bkp_quick_btn = self._create_key_recorder(r2, "bkp")
        self.bkp_key_btn.pack(side="left")
        self.bkp_quick_btn.pack(side="left", padx=(4, 0))

        # Kart 2: Kayit Klasoru
        card_dir = tk.Frame(body, bg=C_CARD, padx=22, pady=18, highlightbackground=C_BORDER, highlightthickness=1)
        card_dir.pack(fill="x", pady=(0, 14))
        tk.Label(card_dir, text="Kayıt Klasörü", bg=C_CARD, fg=C_TEXT, font=("Segoe UI Semibold", -17)).pack(anchor="w")
        tk.Label(
            card_dir, text="Yeni ekran görüntülerinin kaydedileceği ve galerinin okuyacağı ana klasör.",
            bg=C_CARD, fg=C_MUTED, font=("Segoe UI", -13),
        ).pack(anchor="w", pady=(2, 12))

        self.output_dir_var = tk.StringVar(value=str(OUTPUT_ROOT))
        dir_row = tk.Frame(card_dir, bg=C_CARD)
        dir_row.pack(fill="x")
        dir_entry = tk.Entry(
            dir_row, textvariable=self.output_dir_var, bg=C_PANEL, fg=C_TEXT, insertbackground=C_CYAN,
            relief="flat", bd=0, highlightbackground=C_BORDER_HI, highlightthickness=1, font=("Segoe UI", -13),
        )
        dir_entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))

        RoundedButton(
            dir_row, text="Klasör Seç...", icon_kind="folder", icon_color=C_TEXT,
            bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_TEXT, border_color=C_BORDER_HI,
            radius=7, height=34, font_size=9, pad_x=12, parent_bg=C_CARD,
            command=self._browse_output_dir,
        ).pack(side="left", padx=(0, 6))

        RoundedButton(
            dir_row, text="Varsayılan", bg_color=C_PANEL, hover_color=C_CARD_HOVER, fg_color=C_MUTED,
            border_color=C_BORDER, radius=7, height=34, font_size=8, pad_x=10, parent_bg=C_CARD,
            command=lambda: self.output_dir_var.set(str(OUTPUT_ROOT)),
        ).pack(side="left")

        # Kart 3: Davranis ve Baslangic
        card2 = tk.Frame(body, bg=C_CARD, padx=22, pady=18, highlightbackground=C_BORDER, highlightthickness=1)
        card2.pack(fill="x", pady=(0, 16))
        tk.Label(card2, text="Davranış ve Başlangıç", bg=C_CARD, fg=C_TEXT, font=("Segoe UI Semibold", -17)).pack(anchor="w", pady=(0, 12))

        mail_row = tk.Frame(card2, bg=C_CARD)
        mail_row.pack(fill="x", pady=(0, 12))
        tk.Label(mail_row, text="E-posta hizmeti", font=("Segoe UI Semibold", -14),
                 bg=C_CARD, fg=C_TEXT).pack(side="left", padx=(0, 16))
        self.mail_service = tk.StringVar(self.root, "Gmail")
        mail_menu = tk.OptionMenu(mail_row, self.mail_service, *webmail.SERVICES, "Masaüstü")
        mail_menu.configure(bg=C_PANEL, fg=C_TEXT, activebackground=C_CARD_HOVER,
                            activeforeground=C_TEXT, relief="flat", width=16,
                            font=("Segoe UI", -14), highlightthickness=0)
        mail_menu["menu"].configure(bg=C_PANEL, fg=C_TEXT, activebackground=C_BLUE_BTN,
                                    activeforeground=C_TEXT, font=("Segoe UI", -14))
        mail_menu.pack(side="left")

        self.auto_chain_var = tk.BooleanVar(value=True)
        self.open_folder_var = tk.BooleanVar(value=True)
        self.startup_var = tk.BooleanVar(value=True)
        self.delay_ms_val = 350
        self.delay_btns: dict[int, RoundedButton] = {}

        self._add_setting_row(
            card2,
            "Tek Ctrl+V ile otomatik toplu yapıştırma",
            "Çekilen tüm görselleri tek Ctrl+V sonrası peş peşe ekler.",
            self.auto_chain_var,
        )

        drow = tk.Frame(card2, bg=C_CARD)
        drow.pack(fill="x", pady=(4, 12))
        tk.Label(drow, text="Yapıştırmalar arası bekleme", bg=C_CARD, fg=C_MUTED, font=("Segoe UI", -13)).pack(side="left")
        dpills = tk.Frame(drow, bg=C_CARD)
        dpills.pack(side="right")
        for ms in (200, 350, 500, 750):
            b = RoundedButton(
                dpills, text=f"{ms} ms", width=66, height=28, radius=7, font_size=8, bold=True,
                bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=C_BORDER,
                parent_bg=C_CARD, command=lambda v=ms: self._set_delay(v),
            )
            b.pack(side="left", padx=(6, 0))
            self.delay_btns[ms] = b

        tk.Frame(card2, bg=C_BORDER, height=1).pack(fill="x", pady=(0, 12))
        self._add_setting_row(
            card2,
            "Yakalama bitince oturum klasörünü aç",
            "ESC veya sağ tık sonrası kaydedilen klasörü Dosya Gezgini'nde açar.",
            self.open_folder_var,
        )

        tk.Frame(card2, bg=C_BORDER, height=1).pack(fill="x", pady=(8, 12))
        self._add_setting_row(
            card2,
            "Windows açılışında arka planda başlat",
            "shell:startup klasörüne sessiz (--hidden) başlangıç kısayolu ekler.",
            self.startup_var,
        )

        # Kaydet cubugu
        sbar = tk.Frame(body, bg=C_BG, pady=4)
        sbar.pack(fill="x")
        RoundedButton(
            sbar, text="Değişiklikleri Kaydet", bg_color=C_BLUE_BTN, hover_color=C_BLUE_HOVER,
            fg_color="#FFFFFF", border_color=None, radius=9, height=40, pad_x=22, bold=True,
            parent_bg=C_BG, command=self._save_settings,
        ).pack(side="left")
        self.save_feedback = tk.Label(sbar, text="", bg=C_BG, fg=C_GREEN, font=("Segoe UI Semibold", -13))
        self.save_feedback.pack(side="left", padx=16)

    def _browse_output_dir(self) -> None:
        initial = self.output_dir_var.get().strip() or str(OUTPUT_ROOT)
        chosen = filedialog.askdirectory(parent=self.root, title="Kayıt Klasörü Seçin", initialdir=initial)
        if chosen:
            self.output_dir_var.set(str(Path(chosen)))

    def _add_setting_row(self, parent: tk.Frame, title: str, subtitle: str, var: tk.BooleanVar) -> None:
        row = tk.Frame(parent, bg=C_CARD)
        row.pack(fill="x", pady=(0, 6))
        left = tk.Frame(row, bg=C_CARD)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text=title, bg=C_CARD, fg=C_TEXT, font=("Segoe UI Semibold", -14)).pack(anchor="w")
        tk.Label(left, text=subtitle, bg=C_CARD, fg=C_DIM, font=("Segoe UI", -12)).pack(anchor="w", pady=(1, 0))
        ToggleSwitch(row, var, parent_bg=C_CARD).pack(side="right", padx=(12, 0))

    def _create_key_recorder(self, parent: tk.Frame, which: str) -> tuple[RoundedButton, RoundedButton]:
        key_btn = RoundedButton(
            parent, text="F", width=96, height=32, radius=7, font_size=9, bold=True,
            bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_CYAN, border_color=C_BORDER_HI,
            parent_bg=C_CARD, command=lambda w=which: self._start_key_record(w),
        )
        quick_btn = RoundedButton(
            parent, text="▾", width=30, height=32, radius=7, font_size=9, bold=True, pad_x=0,
            bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=C_BORDER_HI,
            parent_bg=C_CARD,
        )
        quick_btn._command = lambda w=which, b=quick_btn: self._open_quick_key_menu(w, b)
        return key_btn, quick_btn

    def _open_quick_key_menu(self, which: str, anchor_btn: RoundedButton) -> None:
        self._stop_key_record()
        ax = anchor_btn.winfo_rootx()
        ay = anchor_btn.winfo_rooty() + anchor_btn.winfo_height() + 4
        items = [
            {
                "label": display,
                "accent": (vk == 0x2C),
                "command": lambda w=which, k=key_lbl, code=vk: self._apply_quick_key(w, k, code),
            }
            for display, key_lbl, vk in QUICK_SPECIAL_KEYS
        ]
        FluentPopupMenu(self.root, items, ax, ay, title="Özel Tuş Seç")

    def _apply_quick_key(self, which: str, label: str, vk: int) -> None:
        if which == "pri":
            self.pri_vk = vk
            self.pri_key_var.set(label)
            self.pri_key_btn.set_style(text=label, bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_CYAN, border_color=C_BORDER_HI)
        else:
            self.bkp_vk = vk
            self.bkp_key_var.set(label)
            self.bkp_key_btn.set_style(text=label, bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_CYAN, border_color=C_BORDER_HI)
        self._show_toast(f"Tuş seçildi: {label}", color=C_CYAN, duration_ms=1600)

    def _start_key_record(self, which: str) -> None:
        if self._recording_which == which:
            self._stop_key_record()
            return
        self._stop_key_record()
        self._recording_which = which
        self.app._recording_hotkey = True
        btn = self.pri_key_btn if which == "pri" else self.bkp_key_btn
        btn.set_style(
            text="Tuşa bas...",
            bg_color=C_CYAN_BG,
            hover_color=C_CYAN_BG,
            fg_color=C_CYAN,
            border_color=C_CYAN,
        )
        self.save_feedback.configure(
            text="İstediğiniz tuşa veya kombinasyona basın (iptal: Esc)",
            fg=C_CYAN,
        )
        self._rec_press_id = self.root.bind("<KeyPress>", self._on_record_key_press, add="+")
        self._rec_release_id = self.root.bind("<KeyRelease>", self._on_record_key_release, add="+")
        try:
            self.root.focus_force()
        except Exception:
            pass

    def _stop_key_record(self) -> None:
        which = getattr(self, "_recording_which", None)
        self._recording_which = None
        if hasattr(self, "app"):
            self.app._recording_hotkey = False
        if getattr(self, "_rec_press_id", None):
            try:
                self.root.unbind("<KeyPress>", self._rec_press_id)
            except Exception:
                pass
            self._rec_press_id = None
        if getattr(self, "_rec_release_id", None):
            try:
                self.root.unbind("<KeyRelease>", self._rec_release_id)
            except Exception:
                pass
            self._rec_release_id = None
        if which == "pri" and hasattr(self, "pri_key_btn"):
            self.pri_key_btn.set_style(
                text=self.pri_key_var.get(), bg_color=C_KEYCAP, hover_color=C_CARD_HOVER,
                fg_color=C_CYAN, border_color=C_BORDER_HI,
            )
        elif which == "bkp" and hasattr(self, "bkp_key_btn"):
            self.bkp_key_btn.set_style(
                text=self.bkp_key_var.get(), bg_color=C_KEYCAP, hover_color=C_CARD_HOVER,
                fg_color=C_CYAN, border_color=C_BORDER_HI,
            )

    def _capture_recorded_vk(self, vk: int) -> None:
        which = self._recording_which
        if not which:
            return
        if vk in MODIFIER_VKS:
            return
        if vk == 0x1B:  # Escape -> iptal
            self._stop_key_record()
            self.save_feedback.configure(text="Tuş kaydı iptal edildi.", fg=C_MUTED)
            return

        label = vk_to_key_name(vk)
        held_mods: list[str] = []
        if _is_key_down(0x5B) or _is_key_down(0x5C):
            held_mods.append("WIN")
        if _is_key_down(0x11):
            held_mods.append("CTRL")
        if _is_key_down(0x12):
            held_mods.append("ALT")
        if _is_key_down(0x10):
            held_mods.append("SHIFT")

        state_map = self.pri_mods_state if which == "pri" else self.bkp_mods_state
        if held_mods:
            for m in MOD_OPTIONS:
                state_map[m] = m in held_mods
            self._refresh_mod_buttons(which)
        elif vk in SINGLE_KEY_ALLOWED_VKS:
            for m in MOD_OPTIONS:
                state_map[m] = False
            self._refresh_mod_buttons(which)

        if which == "pri":
            self.pri_vk = vk
            self.pri_key_var.set(label)
        else:
            self.bkp_vk = vk
            self.bkp_key_var.set(label)

        self._stop_key_record()
        active_mods = [m.capitalize() for m in MOD_OPTIONS if state_map.get(m)]
        combo_txt = " + ".join(active_mods + [label])
        self.save_feedback.configure(
            text=f"Algılandı: {combo_txt}  —  kaydetmek için 'Değişiklikleri Kaydet'",
            fg=C_CYAN,
        )
        self._show_toast(f"Kısayol algılandı: {combo_txt}", color=C_CYAN, duration_ms=1900)

    def _on_record_key_press(self, event: tk.Event) -> str | None:
        if not self._recording_which:
            return None
        vk = int(getattr(event, "keycode", 0) or 0)
        if vk:
            self._capture_recorded_vk(vk)
        return "break"

    def _on_record_key_release(self, event: tk.Event) -> str | None:
        if not self._recording_which:
            return None
        vk = int(getattr(event, "keycode", 0) or 0)
        if vk == 0x2C:  # PrintScreen cogu zaman yalnizca KeyRelease uretir
            self._capture_recorded_vk(vk)
            return "break"
        return None

    def _toggle_mod(self, which: str, mod: str) -> None:
        state_map = self.pri_mods_state if which == "pri" else self.bkp_mods_state
        state_map[mod] = not state_map.get(mod, False)
        self._refresh_mod_buttons(which)

    def _refresh_mod_buttons(self, which: str) -> None:
        state_map = self.pri_mods_state if which == "pri" else self.bkp_mods_state
        btn_map = self.pri_mod_btns if which == "pri" else self.bkp_mod_btns
        for mod, btn in btn_map.items():
            active = state_map.get(mod, False)
            if active:
                btn.set_style(bg_color=C_CYAN_BG, hover_color="#0E3B52", fg_color=C_CYAN, border_color=C_CYAN)
            else:
                btn.set_style(bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=C_BORDER)

    def _set_delay(self, ms: int) -> None:
        self.delay_ms_val = ms
        for val, btn in self.delay_btns.items():
            if val == ms:
                btn.set_style(bg_color=C_CYAN_BG, hover_color="#0E3B52", fg_color=C_CYAN, border_color=C_CYAN)
            else:
                btn.set_style(bg_color=C_KEYCAP, hover_color=C_CARD_HOVER, fg_color=C_MUTED, border_color=C_BORDER)

    def _sync_settings_vars(self) -> None:
        self._stop_key_record()
        cfg = self.app.cfg
        p_cfg = cfg.get("primary_hotkey", {})
        p_mods = set(p_cfg.get("mods", []))
        self.pri_mods_state = {m: (m in p_mods) for m in MOD_OPTIONS}
        self._refresh_mod_buttons("pri")
        p_parsed = parse_hotkey(p_cfg)
        self.pri_vk = p_parsed[1] if p_parsed else KEY_OPTIONS.get(str(p_cfg.get("key", "F")).upper(), 0x46)
        p_label = str(p_cfg.get("key", "")).strip() or vk_to_key_name(self.pri_vk)
        self.pri_key_var.set(p_label)
        self.pri_key_btn.set_style(
            text=p_label, bg_color=C_KEYCAP, hover_color=C_CARD_HOVER,
            fg_color=C_CYAN, border_color=C_BORDER_HI,
        )

        b_cfg = cfg.get("backup_hotkey", {})
        self.bkp_enabled_var.set(bool(b_cfg.get("enabled", True)))
        b_mods = set(b_cfg.get("mods", []))
        self.bkp_mods_state = {m: (m in b_mods) for m in MOD_OPTIONS}
        self._refresh_mod_buttons("bkp")
        b_parsed = parse_hotkey(b_cfg)
        self.bkp_vk = b_parsed[1] if b_parsed else KEY_OPTIONS.get(str(b_cfg.get("key", "F")).upper(), 0x46)
        b_label = str(b_cfg.get("key", "")).strip() or vk_to_key_name(self.bkp_vk)
        self.bkp_key_var.set(b_label)
        self.bkp_key_btn.set_style(
            text=b_label, bg_color=C_KEYCAP, hover_color=C_CARD_HOVER,
            fg_color=C_CYAN, border_color=C_BORDER_HI,
        )

        self.mail_service.set(cfg.get("mail_service", "Gmail"))
        self.auto_chain_var.set(bool(cfg.get("auto_chain_paste", True)))
        cur_delay = int(cfg.get("paste_delay_ms", 350))
        self._set_delay(cur_delay if cur_delay in self.delay_btns else 350)
        self.open_folder_var.set(bool(cfg.get("open_folder_on_exit", True)))
        self.output_dir_var.set(str(get_output_root(cfg)))
        self.startup_var.set(is_startup_enabled())
        self.save_feedback.configure(text="")

    def _save_settings(self) -> None:
        self._stop_key_record()
        pri_mods = [m for m in MOD_OPTIONS if self.pri_mods_state.get(m)]
        bkp_mods = [m for m in MOD_OPTIONS if self.bkp_mods_state.get(m)]
        if not pri_mods and self.pri_vk not in SINGLE_KEY_ALLOWED_VKS:
            messagebox.showwarning(
                "Eksik Kısayol",
                "Harf ve rakamlar için en az bir değiştirici tuş (Win, Ctrl, Alt veya Shift) seçin.\n"
                "Tek başına tuş atama F1–F24, PrtSc, Insert, Pause ve Numpad tuşlarıyla kullanılabilir.",
                parent=self.root,
            )
            return
        if self.bkp_enabled_var.get() and not bkp_mods and self.bkp_vk not in SINGLE_KEY_ALLOWED_VKS:
            messagebox.showwarning(
                "Eksik Kısayol",
                "Yedek kısayolda harf ve rakamlar için en az bir değiştirici tuş seçin.\n"
                "Tek başına tuş atama F1–F24, PrtSc, Insert, Pause ve Numpad tuşlarıyla kullanılabilir.",
                parent=self.root,
            )
            return

        chosen_dir = self.output_dir_var.get().strip()
        if chosen_dir:
            try:
                Path(chosen_dir).mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                messagebox.showerror("Geçersiz Klasör", f"Kayıt klasörü oluşturulamadı:\n{exc}", parent=self.root)
                return

        new_cfg = {
            "primary_hotkey": {"mods": pri_mods, "key": self.pri_key_var.get(), "vk": int(self.pri_vk)},
            "backup_hotkey": {"enabled": self.bkp_enabled_var.get(), "mods": bkp_mods, "key": self.bkp_key_var.get(), "vk": int(self.bkp_vk)},
            "preview_size": self.preview_size.get(),
            "mail_service": self.mail_service.get(),
            "auto_chain_paste": self.auto_chain_var.get(),
            "paste_delay_ms": self.delay_ms_val,
            "open_folder_on_exit": self.open_folder_var.get(),
            "output_dir": chosen_dir if chosen_dir and Path(chosen_dir).resolve() != OUTPUT_ROOT.resolve() else "",
        }
        save_config(new_cfg)
        self.app.cfg = new_cfg
        self.app.vault.set_output_root(get_output_root(new_cfg))
        ok_p, ok_b = self.app.reregister_hotkeys()
        set_startup_enabled(self.startup_var.get())
        self._refresh_header_shortcut()
        self.app.tray.refresh()

        parts = [f"Ana: {'Aktif' if ok_p else 'Meşgul'}"]
        if new_cfg["backup_hotkey"]["enabled"]:
            parts.append(f"Yedek: {'Aktif' if ok_b else 'Meşgul'}")
        self.save_feedback.configure(
            text="Kaydedildi  —  " + ", ".join(parts),
            fg=C_GREEN if (ok_p or ok_b) else C_RED,
        )
        self._show_toast("Ayarlar kaydedildi ve uygulandı", color=C_GREEN if (ok_p or ok_b) else C_RED)

    def _hide_to_bg(self) -> None:
        self._stop_key_record()
        self.app.vault.lock()
        self.app.tray.on_hidden()
        self.action = "hide"
        self.root.destroy()

    def _quit_app(self) -> None:
        self._stop_key_record()
        self.app.vault.lock()
        self.action = "quit"
        self.root.destroy()

    def _trigger_capture(self) -> None:
        self._stop_key_record()
        self.action = "capture"
        self.root.destroy()

    def _trigger_capture_from_hotkey(self) -> None:
        self._stop_key_record()
        self.action = "capture_hotkey"
        self.root.destroy()

    def bring_to_front(self) -> None:
        try:
            self.root.deiconify()
            self.root.lift()
            hwnd = get_hwnd(self.root)
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            self.root.focus_force()
        except Exception:
            pass

    def run(self) -> str:
        self.root.mainloop()
        return self.action


# ---------------------------------------------------------------------------
# 11. Windows Sistem Tepsisi (System Tray) Ikonu - Shell_NotifyIconW
# ---------------------------------------------------------------------------
class MultiSnapTrayIcon:
    """Sag alt bildirim alaninda (System Tray) MultiSnap ikonu ve sag tik menusu."""

    WM_TRAY = 0x8020
    WM_ENSURE_ICON = 0x8021
    WM_LBUTTONUP = 0x0202
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205
    WM_CONTEXTMENU = 0x007B
    WM_DESTROY = 0x0002
    WM_CLOSE = 0x0010

    NIM_ADD = 0x00000000
    NIM_MODIFY = 0x00000001
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004
    NIF_INFO = 0x00000010
    NIIF_INFO = 0x00000001
    NIIF_NOSOUND = 0x00000010

    CMD_OPEN = 1001
    CMD_CAPTURE = 1002
    CMD_FOLDER = 1003
    CMD_QUIT = 1004

    def __init__(self, app: "MultiSnapApp") -> None:
        self.app = app
        self.hwnd: int = 0
        self.hicon: int = 0
        self._thread: threading.Thread | None = None
        self._wndproc_ref = None
        self._notified_hidden = False
        self._icon_added = False
        self._stop_requested = False
        self._lock = threading.Lock()
        self._u32 = ctypes.WinDLL("user32", use_last_error=True)
        self._u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self._u32.PostMessageW.restype = wintypes.BOOL

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_requested = False
            self._thread = threading.Thread(target=self._run, name="MultiSnapTrayThread", daemon=True)
            self._thread.start()

    def refresh(self) -> None:
        hwnd = self.hwnd
        if hwnd:
            try:
                self._u32.PostMessageW(hwnd, self.WM_ENSURE_ICON, 0, 0)
            except Exception:
                pass

    def on_hidden(self) -> None:
        with self._lock:
            alive = self._thread is not None and self._thread.is_alive()
        if not alive:
            self.start()
            return
        hwnd = self.hwnd
        if hwnd:
            try:
                self._u32.PostMessageW(hwnd, self.WM_ENSURE_ICON, 1, 0)
            except Exception:
                pass

    def stop(self) -> None:
        self._stop_requested = True
        hwnd = self.hwnd
        if hwnd:
            try:
                self._u32.PostMessageW(hwnd, self.WM_CLOSE, 0, 0)
            except Exception:
                pass
        th = self._thread
        if th is not None and th.is_alive() and threading.current_thread() is not th:
            th.join(timeout=1.0)

    def _run(self) -> None:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        s32 = ctypes.WinDLL("shell32", use_last_error=True)
        class_name = f"MultiSnapTrayWnd_{os.getpid()}_{id(self)}"
        hinst = None
        hwnd = 0
        registered = False

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT),
                ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD),
                ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256),
                ("uVersion", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", ctypes.c_byte * 16),
                ("hBalloonIcon", wintypes.HICON),
            ]

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HCURSOR),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON),
            ]

        class POINT(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        try:
            k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            k32.GetModuleHandleW.restype = wintypes.HMODULE
            u32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
            u32.RegisterWindowMessageW.restype = wintypes.UINT
            u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            u32.DefWindowProcW.restype = ctypes.c_ssize_t
            u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
            u32.RegisterClassExW.restype = wintypes.ATOM
            u32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
            u32.UnregisterClassW.restype = wintypes.BOOL
            u32.CreateWindowExW.argtypes = [
                wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
            ]
            u32.CreateWindowExW.restype = wintypes.HWND
            u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            u32.GetMessageW.restype = ctypes.c_int
            u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            u32.TranslateMessage.restype = wintypes.BOOL
            u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            u32.DispatchMessageW.restype = ctypes.c_ssize_t
            u32.PostQuitMessage.argtypes = [ctypes.c_int]
            u32.PostQuitMessage.restype = None
            u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            u32.PostMessageW.restype = wintypes.BOOL
            u32.DestroyWindow.argtypes = [wintypes.HWND]
            u32.DestroyWindow.restype = wintypes.BOOL
            u32.DestroyIcon.argtypes = [wintypes.HICON]
            u32.DestroyIcon.restype = wintypes.BOOL
            u32.SetForegroundWindow.argtypes = [wintypes.HWND]
            u32.SetForegroundWindow.restype = wintypes.BOOL
            u32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
            u32.GetCursorPos.restype = wintypes.BOOL
            u32.CreatePopupMenu.argtypes = []
            u32.CreatePopupMenu.restype = wintypes.HMENU
            u32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
            u32.AppendMenuW.restype = wintypes.BOOL
            u32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
            u32.SetMenuDefaultItem.restype = wintypes.BOOL
            u32.TrackPopupMenu.argtypes = [
                wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
            ]
            u32.TrackPopupMenu.restype = wintypes.UINT
            u32.DestroyMenu.argtypes = [wintypes.HMENU]
            u32.DestroyMenu.restype = wintypes.BOOL
            s32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
            s32.Shell_NotifyIconW.restype = wintypes.BOOL

            wm_taskbar_created = int(u32.RegisterWindowMessageW("TaskbarCreated"))
            nid = NOTIFYICONDATAW()

            def _build_tooltip() -> str:
                hk = format_hotkey(self.app.cfg.get("primary_hotkey", {}))
                tip = f"MultiSnap — {hk}" if hk else "MultiSnap — Çoklu Ekran Görüntüsü"
                return tip[:127]

            def _init_nid(target_hwnd: int) -> None:
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = target_hwnd
                nid.uID = 1
                nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP
                nid.uCallbackMessage = self.WM_TRAY
                nid.hIcon = self.hicon
                nid.szTip = _build_tooltip()

            def _add_icon(retries: int = 5) -> bool:
                if not hwnd:
                    return False
                _init_nid(hwnd)
                for attempt in range(max(1, retries)):
                    if self._stop_requested:
                        return False
                    ctypes.set_last_error(0)
                    ok = bool(s32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(nid)))
                    if ok:
                        self._icon_added = True
                        log_info(f"Tray ikonu eklendi (hwnd={hwnd}, hicon={self.hicon})")
                        return True
                    err = ctypes.get_last_error()
                    log_info(f"Tray NIM_ADD deneme {attempt + 1}/{retries} basarisiz (err={err})")
                    if attempt + 1 < retries:
                        time.sleep(0.5)
                return False

            def _ensure_icon(notify_hidden: bool = False) -> None:
                if not hwnd:
                    return
                if not self._icon_added:
                    _add_icon(retries=2)
                else:
                    _init_nid(hwnd)
                    ctypes.set_last_error(0)
                    if not s32.Shell_NotifyIconW(self.NIM_MODIFY, ctypes.byref(nid)):
                        self._icon_added = False
                        _add_icon(retries=2)

                if notify_hidden and not self._notified_hidden and self._icon_added:
                    self._notified_hidden = True
                    hk = format_hotkey(self.app.cfg.get("primary_hotkey", {}))
                    tip_info = NOTIFYICONDATAW()
                    tip_info.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                    tip_info.hWnd = hwnd
                    tip_info.uID = 1
                    tip_info.uFlags = self.NIF_INFO
                    tip_info.szInfoTitle = "MultiSnap arka planda"
                    if hk:
                        tip_info.szInfo = f"Sistem tepsisine gizlendi. Açmak için ikona tıklayın ({hk})."
                    else:
                        tip_info.szInfo = "Sistem tepsisine gizlendi. Açmak için ikona tıklayın."
                    tip_info.dwInfoFlags = self.NIIF_INFO | self.NIIF_NOSOUND
                    s32.Shell_NotifyIconW(self.NIM_MODIFY, ctypes.byref(tip_info))

            def show_menu(target_hwnd: int) -> None:
                hmenu = u32.CreatePopupMenu()
                if not hmenu:
                    return
                try:
                    MF_STRING = 0x0000
                    MF_SEPARATOR = 0x0800
                    hk = format_hotkey(self.app.cfg.get("primary_hotkey", {}))
                    cap_label = f"Yeni Ekran Görüntüsü Al  ({hk})" if hk else "Yeni Ekran Görüntüsü Al"
                    u32.AppendMenuW(hmenu, MF_STRING, self.CMD_OPEN, "MultiSnap'i Aç")
                    u32.AppendMenuW(hmenu, MF_STRING, self.CMD_CAPTURE, cap_label)
                    u32.AppendMenuW(hmenu, MF_STRING, self.CMD_FOLDER, "Klasörü Aç")
                    u32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                    u32.AppendMenuW(hmenu, MF_STRING, self.CMD_QUIT, "Tamamen Çıkış")
                    u32.SetMenuDefaultItem(hmenu, self.CMD_OPEN, False)

                    pt = POINT()
                    u32.GetCursorPos(ctypes.byref(pt))
                    u32.SetForegroundWindow(target_hwnd)
                    TPM_LEFTALIGN = 0x0000
                    TPM_BOTTOMALIGN = 0x0020
                    TPM_RIGHTBUTTON = 0x0002
                    TPM_RETURNCMD = 0x0100
                    cmd = u32.TrackPopupMenu(
                        hmenu,
                        TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON | TPM_RETURNCMD,
                        pt.x,
                        pt.y,
                        0,
                        target_hwnd,
                        None,
                    )
                    u32.PostMessageW(target_hwnd, 0, 0, 0)
                    if cmd == self.CMD_OPEN:
                        self.app.request_show_ui()
                    elif cmd == self.CMD_CAPTURE:
                        self.app.request_capture()
                    elif cmd == self.CMD_FOLDER:
                        try:
                            out_dir = get_output_root(self.app.cfg)
                            out_dir.mkdir(parents=True, exist_ok=True)
                            os.startfile(str(out_dir))
                        except Exception:
                            pass
                    elif cmd == self.CMD_QUIT:
                        self.app.request_quit()
                finally:
                    u32.DestroyMenu(hmenu)

            def wndproc(cb_hwnd, msg, wparam, lparam):
                if msg == self.WM_TRAY:
                    ev = int(lparam) & 0xFFFF
                    if ev in (self.WM_LBUTTONUP, self.WM_LBUTTONDBLCLK):
                        self.app.request_show_ui()
                    elif ev in (self.WM_RBUTTONUP, self.WM_CONTEXTMENU):
                        show_menu(cb_hwnd)
                    return 0
                if msg == self.WM_ENSURE_ICON:
                    _ensure_icon(notify_hidden=bool(wparam))
                    return 0
                if wm_taskbar_created and msg == wm_taskbar_created:
                    self._icon_added = False
                    _add_icon(retries=3)
                    return 0
                if msg == self.WM_CLOSE:
                    u32.DestroyWindow(cb_hwnd)
                    return 0
                if msg == self.WM_DESTROY:
                    u32.PostQuitMessage(0)
                    return 0
                return u32.DefWindowProcW(cb_hwnd, msg, wparam, lparam)

            self._wndproc_ref = WNDPROC(wndproc)
            hinst = k32.GetModuleHandleW(None)

            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinst
            wc.lpszClassName = class_name
            ctypes.set_last_error(0)
            atom = u32.RegisterClassExW(ctypes.byref(wc))
            if not atom:
                err = ctypes.get_last_error()
                if err != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                    log_info(f"Tray RegisterClassExW basarisiz (err={err})")
                    return
            else:
                registered = True

            # Invisible top-level window (WS_OVERLAPPED=0, parent=None) so TaskbarCreated broadcasts arrive
            ctypes.set_last_error(0)
            hwnd_val = u32.CreateWindowExW(0, class_name, "MultiSnapTray", 0, 0, 0, 0, 0, None, None, hinst, None)
            if not hwnd_val:
                log_info(f"Tray CreateWindowExW basarisiz (err={ctypes.get_last_error()})")
                return
            hwnd = int(hwnd_val)
            self.hwnd = hwnd
            self.hicon = load_tray_hicon()

            _add_icon(retries=5)

            msg = wintypes.MSG()
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            log_info(f"MultiSnapTrayIcon hatasi:\n{traceback.format_exc()}")
        finally:
            try:
                if hwnd and self._icon_added:
                    del_nid = NOTIFYICONDATAW()
                    del_nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                    del_nid.hWnd = hwnd
                    del_nid.uID = 1
                    s32.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(del_nid))
            except Exception:
                pass
            if self.hicon:
                try:
                    u32.DestroyIcon(self.hicon)
                except Exception:
                    pass
                self.hicon = 0
            if registered and hinst:
                try:
                    u32.UnregisterClassW(class_name, hinst)
                except Exception:
                    pass
            self.hwnd = 0
            self._icon_added = False


# ---------------------------------------------------------------------------
# 11b. Ozel Global Hotkey Dinleyici Thread (Tkinter mainloop'tan tamamen bagimsiz)
# ---------------------------------------------------------------------------
class HotkeyListenerThread:
    """
    RegisterHotKey ve GetMessageW dongusunu kendi ozel Win32 thread'inde calistirir.
    Boylece MultiSnap arayuzu (Tkinter mainloop) acikken bile global kisayollar
    (Win+Shift+F / Ctrl+Alt+F) asla yutulmaz ve her uygulamada kesintisiz calisir.
    """

    WM_RELOAD = 0x8010
    WM_STOP = 0x8011

    def __init__(self, app: "MultiSnapApp") -> None:
        self.app = app
        self.thread_id: int = 0
        self._ready = threading.Event()
        self._reload_done = threading.Event()
        self._ok_primary = False
        self._ok_backup = False
        self._thread: threading.Thread | None = None

    def start(self) -> tuple[bool, bool]:
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._ok_primary, self._ok_backup

    def reload(self) -> tuple[bool, bool]:
        if not self.thread_id:
            return self._ok_primary, self._ok_backup
        self._reload_done.clear()
        user32.PostThreadMessageW(self.thread_id, self.WM_RELOAD, 0, 0)
        self._reload_done.wait(timeout=2.0)
        return self._ok_primary, self._ok_backup

    def stop(self) -> None:
        if self.thread_id:
            try:
                user32.PostThreadMessageW(self.thread_id, self.WM_STOP, 0, 0)
            except Exception:
                pass

    def _unregister(self) -> None:
        if self._ok_primary:
            user32.UnregisterHotKey(None, HOTKEY_ID_PRIMARY)
            self._ok_primary = False
        if self._ok_backup:
            user32.UnregisterHotKey(None, HOTKEY_ID_BACKUP)
            self._ok_backup = False

    def _register_from_cfg(self) -> None:
        self._unregister()
        cfg = self.app.cfg
        p = parse_hotkey(cfg.get("primary_hotkey", {}))
        if p:
            self._ok_primary = bool(user32.RegisterHotKey(None, HOTKEY_ID_PRIMARY, p[0], p[1]))
        b_cfg = cfg.get("backup_hotkey", {})
        if b_cfg.get("enabled", True):
            b = parse_hotkey(b_cfg)
            if b:
                self._ok_backup = bool(user32.RegisterHotKey(None, HOTKEY_ID_BACKUP, b[0], b[1]))
        self.app.ok_primary = self._ok_primary
        self.app.ok_backup = self._ok_backup
        log_info(
            f"Kisayollar aktif (dedike thread): Ana={format_hotkey(cfg.get('primary_hotkey', {}))} ({self._ok_primary}), "
            f"Yedek={format_hotkey(b_cfg)} ({self._ok_backup})"
        )

    def _run(self) -> None:
        self.thread_id = int(kernel32.GetCurrentThreadId())
        # Mesaj kuyrugunu olustur
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

        self._register_from_cfg()
        self._ready.set()

        try:
            while True:
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res == 0 or res == -1:
                    break
                if msg.message == WM_HOTKEY and msg.wParam in (HOTKEY_ID_PRIMARY, HOTKEY_ID_BACKUP):
                    self.app.request_capture()
                elif msg.message == self.WM_RELOAD:
                    self._register_from_cfg()
                    self._reload_done.set()
                elif msg.message == self.WM_STOP:
                    break
        finally:
            self._unregister()
            self.thread_id = 0


# ---------------------------------------------------------------------------
# 12. Ana Uygulama ve Win32 Mesaj Dongusu
# ---------------------------------------------------------------------------
class MultiSnapApp:
    def __init__(self, start_hidden: bool = False) -> None:
        self.cfg = load_config()
        self.start_hidden = start_hidden
        self.ok_primary = False
        self.ok_backup = False
        self.main_thread_id = int(kernel32.GetCurrentThreadId())
        self.stop_watcher = threading.Event()
        self._state_lock = threading.Lock()
        self._active_ui: MultiSnapControlUI | None = None
        self._capturing = False
        self._recording_hotkey = False
        self.vault = VaultManager(get_output_root(self.cfg))
        self.hotkeys = HotkeyListenerThread(self)
        self.tray = MultiSnapTrayIcon(self)

    def reregister_hotkeys(self) -> tuple[bool, bool]:
        self.ok_primary, self.ok_backup = self.hotkeys.reload()
        return self.ok_primary, self.ok_backup

    def request_capture(self) -> None:
        with self._state_lock:
            if self._capturing or self._recording_hotkey:
                return
            ui = self._active_ui
        if ui is not None:
            try:
                ui.root.after(0, ui._trigger_capture_from_hotkey)
                return
            except Exception:
                pass
        user32.PostThreadMessageW(self.main_thread_id, WM_APP_CAPTURE, 0, 0)

    def request_show_ui(self) -> None:
        with self._state_lock:
            ui = self._active_ui
        if ui is not None:
            try:
                ui.root.after(0, ui.bring_to_front)
                return
            except Exception:
                pass
        user32.PostThreadMessageW(self.main_thread_id, WM_APP_SHOW_UI, 0, 0)

    def request_quit(self) -> None:
        with self._state_lock:
            ui = self._active_ui
        if ui is not None:
            try:
                ui.root.after(0, ui._quit_app)
                return
            except Exception:
                pass
        user32.PostThreadMessageW(self.main_thread_id, WM_APP_QUIT, 0, 0)

    def _start_show_ui_watcher(self) -> None:
        def watch() -> None:
            while not self.stop_watcher.is_set():
                if _SHOW_UI_EVENT:
                    res = kernel32.WaitForSingleObject(_SHOW_UI_EVENT, 300)
                    if res == 0:
                        self.request_show_ui()
                else:
                    time.sleep(0.3)

        threading.Thread(target=watch, daemon=True).start()

    def _run_capture_session(self) -> None:
        with self._state_lock:
            if self._capturing:
                return
            self._capturing = True
        try:
            _cancel_paste_queue()
            session = CaptureOverlaySession(self.cfg)
            session.run()
        except Exception:
            log_info(f"CaptureOverlaySession hatasi:\n{traceback.format_exc()}")
        finally:
            with self._state_lock:
                self._capturing = False
            peek_msg = wintypes.MSG()
            while user32.PeekMessageW(ctypes.byref(peek_msg), None, WM_APP_CAPTURE, WM_APP_CAPTURE, 1):
                pass

    def _open_ui(self) -> bool:
        while True:
            ui = MultiSnapControlUI(self)
            with self._state_lock:
                self._active_ui = ui
            try:
                action = ui.run()
            finally:
                with self._state_lock:
                    if self._active_ui is ui:
                        self._active_ui = None

            if action == "quit":
                return True
            if action == "capture":
                time.sleep(0.15)
                self._run_capture_session()
                continue
            if action == "capture_hotkey":
                time.sleep(0.12)
                self._run_capture_session()
                return False
            return False

    def run(self) -> int:
        # Ana thread mesaj kuyrugunu olustur
        init_msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(init_msg), None, 0, 0, 0)

        self.ok_primary, self.ok_backup = self.hotkeys.start()
        self._start_show_ui_watcher()
        self.tray.start()

        if not self.start_hidden:
            if self._open_ui():
                self.tray.stop()
                self.stop_watcher.set()
                self.hotkeys.stop()
                return 0

        msg = wintypes.MSG()
        try:
            while True:
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res == 0 or res == -1:
                    break
                if msg.message == WM_APP_CAPTURE:
                    self._run_capture_session()
                elif msg.message == WM_APP_SHOW_UI:
                    if self._open_ui():
                        break
                elif msg.message == WM_APP_QUIT:
                    break
        finally:
            self.vault.lock()
            self.tray.stop()
            self.stop_watcher.set()
            self.hotkeys.stop()
            log_info("MultiSnap kapatildi.")
        return 0


def main() -> int:
    start_hidden = "--hidden" in sys.argv
    if not acquire_single_instance():
        if not start_hidden:
            signal_existing_instance_show_ui()
        return 0
    return MultiSnapApp(start_hidden=start_hidden).run()


if __name__ == "__main__":
    sys.exit(main())
