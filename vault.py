"""
MultiSnap Gizli Kasa (Encrypted Vault) & GlassFolderCard
- Windows'ta gizli (.multisnap_vault, FILE_ATTRIBUTE_HIDDEN) klasorde tutulur.
- PBKDF2-HMAC-SHA256 (yeni kasalarda 600.000 tur, eski kasalarda 200.000) + Encrypt-then-MAC (MSV1).
- Duz metin sifre hicbir zaman diske yazilmaz; cozulen onizlemeler yalnizca RAM'de tutulur.
- Duzenleme icin acilan gecici dosyalar kilitlenme, cikis ve sonraki acilista silinir.
- 2x supersampled, hover animasyonlu 3D buzlu koyu cam klasor karti (GlassFolderCard).
"""

from __future__ import annotations

import atexit
import base64
import ctypes
from ctypes import wintypes
from datetime import datetime
import hashlib
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import shutil
import struct
import tempfile
import uuid

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageTk
import tkinter as tk

VAULT_DIR_NAME = ".multisnap_vault"
META_FILE_NAME = "vault.meta"
MAGIC_HEADER = b"MSV1"
VERIFIER_MSG = b"MULTISNAP_VAULT_V1_CHECK"
PBKDF2_ITERS = 600_000        # Yeni kasalar ve sifre degisikligi (OWASP 2023 onerisi)
PBKDF2_ITERS_LEGACY = 200_000  # meta'da "kdf_iters" olmayan eski kasalar
MIN_PASSWORD_LEN = 8
FILE_ATTRIBUTE_HIDDEN = 0x02

_TMP_VAULT_DIR = Path(tempfile.gettempdir()) / "multisnap_vault_tmp"


def _purge_tmp_dir() -> None:
    """Gecici klasordeki tum sifresiz kopyalari siler (onceki cokmelerden kalanlar dahil)."""
    if not _TMP_VAULT_DIR.exists():
        return
    for p in _TMP_VAULT_DIR.iterdir():
        try:
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink()
        except Exception:
            pass
    try:
        _TMP_VAULT_DIR.rmdir()
    except Exception:
        pass


def _set_hidden_windows(path: Path) -> None:
    try:
        if os.name == "nt" and path.exists():
            kernel32 = ctypes.windll.kernel32
            kernel32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
            kernel32.SetFileAttributesW.restype = wintypes.BOOL
            kernel32.SetFileAttributesW(str(path), FILE_ATTRIBUTE_HIDDEN)
    except Exception:
        pass


def _derive_keys(password: str, salt: bytes, iters: int = PBKDF2_ITERS) -> tuple[bytes, bytes]:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters, dklen=64)
    return dk[:32], dk[32:]


def _meta_iters(meta: dict) -> int:
    try:
        return max(PBKDF2_ITERS_LEGACY, int(meta.get("kdf_iters", PBKDF2_ITERS_LEGACY)))
    except (TypeError, ValueError):
        return PBKDF2_ITERS_LEGACY


def _make_verifier(mac_key: bytes) -> bytes:
    return hmac.new(mac_key, VERIFIER_MSG, hashlib.sha256).digest()


def _keystream_xor(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    n = len(data)
    if n == 0:
        return b""
    # 32-byte bloklardan olusan deterministik keystream (HMAC-SHA256 CTR)
    blocks = (n + 31) // 32
    ks = bytearray(blocks * 32)
    base_mac = hmac.new(enc_key, nonce, hashlib.sha256)
    pos = 0
    for counter in range(blocks):
        h = base_mac.copy()
        h.update(struct.pack(">Q", counter))
        ks[pos:pos + 32] = h.digest()
        pos += 32
    ks_trim = bytes(ks[:n])
    return (int.from_bytes(data, "big") ^ int.from_bytes(ks_trim, "big")).to_bytes(n, "big")


def _encrypt_bytes(plaintext: bytes, enc_key: bytes, mac_key: bytes) -> bytes:
    nonce = secrets.token_bytes(16)
    ciphertext = _keystream_xor(plaintext, enc_key, nonce)
    payload = MAGIC_HEADER + nonce + ciphertext
    tag = hmac.new(mac_key, payload, hashlib.sha256).digest()
    return payload + tag


def _decrypt_bytes(blob: bytes, enc_key: bytes, mac_key: bytes) -> bytes:
    if len(blob) < 4 + 16 + 32 or blob[:4] != MAGIC_HEADER:
        raise ValueError("Sifre hatali veya dosya bozuk")
    payload = blob[:-32]
    tag = blob[-32:]
    expected_tag = hmac.new(mac_key, payload, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Sifre hatali veya dosya bozuk")
    nonce = payload[4:20]
    ciphertext = payload[20:]
    return _keystream_xor(ciphertext, enc_key, nonce)


class VaultManager:
    """Cok klasorlu, sifreli ve Windows'ta gizli MultiSnap kasasi."""

    def __init__(self, output_root: Path) -> None:
        self.output_root = Path(output_root)
        self._enc_key: bytes | None = None
        self._mac_key: bytes | None = None
        self._temp_files: set[Path] = set()
        _purge_tmp_dir()  # onceki oturum cokmusse kalan sifresiz kopyalari temizle
        atexit.register(self.cleanup_temp)

    @property
    def vault_dir(self) -> Path:
        return self.output_root / VAULT_DIR_NAME

    @property
    def meta_path(self) -> Path:
        return self.vault_dir / META_FILE_NAME

    def set_output_root(self, output_root: Path) -> None:
        new_root = Path(output_root)
        if new_root != self.output_root:
            self.lock()
            self.output_root = new_root

    def is_initialized(self) -> bool:
        return self.meta_path.exists()

    def is_unlocked(self) -> bool:
        return self._enc_key is not None and self._mac_key is not None

    def _read_meta(self) -> dict:
        if not self.meta_path.exists():
            return {"version": 1, "salt": "", "verifier": "", "folders": []}
        try:
            data = json.loads(self.meta_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("folders", [])
                return data
        except Exception:
            pass
        return {"version": 1, "salt": "", "verifier": "", "folders": []}

    def _write_meta(self, meta: dict) -> None:
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        _set_hidden_windows(self.vault_dir)
        tmp = self.vault_dir / (META_FILE_NAME + ".tmp")
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.meta_path)
        _set_hidden_windows(self.vault_dir)

    def _folder_dir(self, folder_id: str) -> Path:
        return self.vault_dir / "data" / folder_id

    def setup(self, password: str) -> None:
        if not password or len(password) < MIN_PASSWORD_LEN:
            raise ValueError(f"Şifre en az {MIN_PASSWORD_LEN} karakter olmalıdır.")
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        _set_hidden_windows(self.vault_dir)

        salt = secrets.token_bytes(16)
        enc_key, mac_key = _derive_keys(password, salt, PBKDF2_ITERS)
        verifier = _make_verifier(mac_key)

        default_id = uuid.uuid4().hex[:12]
        self._folder_dir(default_id).mkdir(parents=True, exist_ok=True)
        meta = {
            "version": 1,
            "salt": base64.b64encode(salt).decode("ascii"),
            "verifier": base64.b64encode(verifier).decode("ascii"),
            "kdf_iters": PBKDF2_ITERS,
            "folders": [
                {
                    "id": default_id,
                    "name": "Gizli Kasa",
                    "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
                }
            ],
        }
        self._write_meta(meta)
        self._enc_key = enc_key
        self._mac_key = mac_key

    def unlock(self, password: str) -> bool:
        if not self.is_initialized():
            return False
        meta = self._read_meta()
        try:
            salt = base64.b64decode(meta["salt"])
            stored_verifier = base64.b64decode(meta["verifier"])
        except Exception:
            return False
        enc_key, mac_key = _derive_keys(password, salt, _meta_iters(meta))
        if hmac.compare_digest(_make_verifier(mac_key), stored_verifier):
            self._enc_key = enc_key
            self._mac_key = mac_key
            _set_hidden_windows(self.vault_dir)
            return True
        return False

    def lock(self) -> None:
        self._enc_key = None
        self._mac_key = None
        self.cleanup_temp()

    def change_password(self, old_password: str, new_password: str) -> bool:
        if not self.is_initialized():
            return False
        if not new_password or len(new_password) < MIN_PASSWORD_LEN:
            raise ValueError(f"Yeni şifre en az {MIN_PASSWORD_LEN} karakter olmalıdır.")
        meta = self._read_meta()
        try:
            old_salt = base64.b64decode(meta["salt"])
            old_verifier = base64.b64decode(meta["verifier"])
        except Exception:
            return False
        old_enc, old_mac = _derive_keys(old_password, old_salt, _meta_iters(meta))
        if not hmac.compare_digest(_make_verifier(old_mac), old_verifier):
            return False

        new_salt = secrets.token_bytes(16)
        new_enc, new_mac = _derive_keys(new_password, new_salt, PBKDF2_ITERS)

        # 1) Once tum dosyalari yeni anahtarla .tmp olarak hazirla. Herhangi biri
        #    cozulemezse hicbir dosyaya dokunmadan vazgec (yarim kalan kasa olmasin).
        pending: list[tuple[Path, Path]] = []
        try:
            for folder in meta.get("folders", []):
                fdir = self._folder_dir(folder["id"])
                if not fdir.exists():
                    continue
                for msv in fdir.glob("*.msv"):
                    plain = _decrypt_bytes(msv.read_bytes(), old_enc, old_mac)
                    tmp = msv.with_suffix(".msv.tmp")
                    tmp.write_bytes(_encrypt_bytes(plain, new_enc, new_mac))
                    pending.append((tmp, msv))
        except Exception:
            for tmp, _msv in pending:
                tmp.unlink(missing_ok=True)
            raise

        # 2) Hepsi hazirsa yerlerine koy
        for tmp, msv in pending:
            tmp.replace(msv)

        meta["salt"] = base64.b64encode(new_salt).decode("ascii")
        meta["verifier"] = base64.b64encode(_make_verifier(new_mac)).decode("ascii")
        meta["kdf_iters"] = PBKDF2_ITERS
        self._write_meta(meta)
        self._enc_key = new_enc
        self._mac_key = new_mac
        return True

    def _require_unlocked(self) -> tuple[bytes, bytes]:
        if self._enc_key is None or self._mac_key is None:
            raise RuntimeError("Kasa kilitli.")
        return self._enc_key, self._mac_key

    def list_folders(self) -> list[dict]:
        if not self.is_initialized():
            return []
        meta = self._read_meta()
        result: list[dict] = []
        for f in meta.get("folders", []):
            fdir = self._folder_dir(f["id"])
            count = len(list(fdir.glob("*.msv"))) if fdir.exists() else 0
            result.append(
                {
                    "id": f["id"],
                    "name": f["name"],
                    "created": f.get("created", ""),
                    "count": count,
                }
            )
        return result

    def create_folder(self, name: str) -> dict:
        self._require_unlocked()
        clean = name.strip() or "Yeni Klasör"
        fid = uuid.uuid4().hex[:12]
        self._folder_dir(fid).mkdir(parents=True, exist_ok=True)
        entry = {
            "id": fid,
            "name": clean,
            "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        meta = self._read_meta()
        meta.setdefault("folders", []).append(entry)
        self._write_meta(meta)
        return {**entry, "count": 0}

    def rename_folder(self, folder_id: str, new_name: str) -> bool:
        self._require_unlocked()
        clean = new_name.strip()
        if not clean:
            return False
        meta = self._read_meta()
        found = False
        for f in meta.get("folders", []):
            if f["id"] == folder_id:
                f["name"] = clean
                found = True
                break
        if found:
            self._write_meta(meta)
        return found

    def delete_folder(self, folder_id: str) -> bool:
        self._require_unlocked()
        meta = self._read_meta()
        before = len(meta.get("folders", []))
        meta["folders"] = [f for f in meta.get("folders", []) if f["id"] != folder_id]
        if len(meta["folders"]) == before:
            return False
        fdir = self._folder_dir(folder_id)
        if fdir.exists():
            shutil.rmtree(fdir, ignore_errors=True)
        self._write_meta(meta)
        return True

    def list_items(self, folder_id: str) -> list[dict]:
        fdir = self._folder_dir(folder_id)
        if not fdir.exists():
            return []
        items: list[dict] = []
        for p in sorted(fdir.glob("*.msv"), key=lambda x: x.stat().st_mtime, reverse=True):
            stem = p.stem  # <YYYYMMDDHHMMSSffffff>_<orig_name>
            parts = stem.split("_", 1)
            orig_name = parts[1] if len(parts) == 2 else stem
            st = p.stat()
            items.append(
                {
                    "path": p,
                    "name": p.name,
                    "orig_name": orig_name,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                }
            )
        return items

    def add_file(self, folder_id: str, src_path: Path, delete_source: bool = True) -> Path:
        enc_key, mac_key = self._require_unlocked()
        src = Path(src_path)
        if not src.exists():
            raise FileNotFoundError(str(src))
        fdir = self._folder_dir(folder_id)
        fdir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d%H%M%S%f")
        safe_name = src.name.replace(os.sep, "_")
        if not safe_name.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
            safe_name += ".png"
        dest = fdir / f"{ts}_{safe_name}.msv"
        plain = src.read_bytes()
        dest.write_bytes(_encrypt_bytes(plain, enc_key, mac_key))
        _set_hidden_windows(self.vault_dir)

        if delete_source:
            parent = src.parent
            try:
                src.unlink()
                if parent.exists() and parent != self.output_root and parent != self.vault_dir:
                    if not any(parent.iterdir()):
                        parent.rmdir()
            except Exception:
                pass
        return dest

    def read_image(self, msv_path: Path) -> Image.Image:
        enc_key, mac_key = self._require_unlocked()
        plain = _decrypt_bytes(Path(msv_path).read_bytes(), enc_key, mac_key)
        with Image.open(BytesIO(plain)) as img:
            return img.convert("RGBA").copy()

    def decrypt_to_temp(self, msv_path: Path) -> Path:
        enc_key, mac_key = self._require_unlocked()
        src = Path(msv_path)
        plain = _decrypt_bytes(src.read_bytes(), enc_key, mac_key)
        _TMP_VAULT_DIR.mkdir(parents=True, exist_ok=True)
        parts = src.stem.split("_", 1)
        orig = parts[1] if len(parts) == 2 else "image.png"
        tmp_path = _TMP_VAULT_DIR / f"{uuid.uuid4().hex[:8]}_{orig}"
        tmp_path.write_bytes(plain)
        self._temp_files.add(tmp_path)
        return tmp_path

    def save_decrypted_back(self, msv_path: Path, edited_png_path: Path) -> None:
        enc_key, mac_key = self._require_unlocked()
        plain = Path(edited_png_path).read_bytes()
        target = Path(msv_path)
        tmp = target.with_suffix(".msv.tmp")
        tmp.write_bytes(_encrypt_bytes(plain, enc_key, mac_key))
        tmp.replace(target)

    def export_item(self, msv_path: Path, dest_dir: Path) -> Path:
        enc_key, mac_key = self._require_unlocked()
        src = Path(msv_path)
        plain = _decrypt_bytes(src.read_bytes(), enc_key, mac_key)
        parts = src.stem.split("_", 1)
        orig = parts[1] if len(parts) == 2 else f"{src.stem}.png"
        out_dir = Path(dest_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / orig
        idx = 2
        while target.exists():
            t = Path(orig)
            target = out_dir / f"{t.stem}_{idx}{t.suffix}"
            idx += 1
        target.write_bytes(plain)
        return target

    def restore_item_to_dir(self, msv_path: Path, dest_dir: Path) -> Path:
        """Sifreli gorseli hedef normal klasore cozer ve dogrulandiktan sonra kasadan siler."""
        out = self.export_item(msv_path, dest_dir)
        if out.exists():
            self.delete_item(msv_path)
        return out

    def move_item_to_folder(self, msv_path: Path, target_folder_id: str) -> Path:
        """Sifreli gorseli kasa icinde baska bir gizli klasore tasir."""
        self._require_unlocked()
        src = Path(msv_path)
        if not src.exists():
            raise FileNotFoundError(str(src))
        dest_dir = self._folder_dir(target_folder_id)
        if src.parent.resolve() == dest_dir.resolve():
            return src
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        idx = 2
        while dest.exists():
            base = src.name[:-4] if src.name.lower().endswith(".msv") else src.stem
            dest = dest_dir / f"{base}_{idx}.msv"
            idx += 1
        shutil.move(str(src), str(dest))
        _set_hidden_windows(self.vault_dir)
        return dest

    def delete_item(self, msv_path: Path) -> None:
        self._require_unlocked()
        p = Path(msv_path)
        if p.exists():
            p.unlink()

    def cleanup_temp(self) -> None:
        for p in list(self._temp_files):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        self._temp_files.clear()
        _purge_tmp_dir()


# ---------------------------------------------------------------------------
# 2. 2x Supersampled 3D Buzlu Koyu Cam Klasor Karti (GlassFolderCard)
# ---------------------------------------------------------------------------
def _rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def _lerp_rgb(c1: str, c2: str, t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    h1, h2 = c1.lstrip("#"), c2.lstrip("#")
    return (
        round(int(h1[0:2], 16) + (int(h2[0:2], 16) - int(h1[0:2], 16)) * t),
        round(int(h1[2:4], 16) + (int(h2[2:4], 16) - int(h1[2:4], 16)) * t),
        round(int(h1[4:6], 16) + (int(h2[4:6], 16) - int(h1[4:6], 16)) * t),
    )


def _pil_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    windir = Path(os.environ.get("WINDIR", "C:\\Windows")) / "Fonts"
    candidates = ["seguisb.ttf", "segoeuib.ttf", "arialbd.ttf"] if bold else ["segoeui.ttf", "arial.ttf"]
    for name in candidates:
        fp = windir / name
        if fp.exists():
            try:
                return ImageFont.truetype(str(fp), size)
            except Exception:
                pass
    return ImageFont.load_default()


def _make_rounded_mask(w: int, h: int, r: int) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    return mask


def _make_vertical_gradient(w: int, h: int, top_rgba: tuple, bot_rgba: tuple) -> Image.Image:
    grad = Image.new("RGBA", (1, h))
    px = grad.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = tuple(round(top_rgba[i] + (bot_rgba[i] - top_rgba[i]) * t) for i in range(4))
    return grad.resize((w, h), Image.Resampling.NEAREST)


def _build_folder_back_mask(w: int, h: int, top_y: int, tab_w: int, tab_h: int, r: int) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    # Ana alt govde
    d.rounded_rectangle([0, top_y + tab_h - r, w - 1, h - 1], radius=r, fill=255)
    # Ust sol sekme (tab)
    d.rounded_rectangle([0, top_y, tab_w, top_y + tab_h + r], radius=r, fill=255)
    # Sekme sag kenarini govdeye yumusak egriyle bagla
    d.polygon(
        [(tab_w - r // 2, top_y + 2), (tab_w + int(tab_h * 1.15), top_y + tab_h), (tab_w - r // 2, top_y + tab_h)],
        fill=255,
    )
    return mask


def _build_folder_front_mask(w: int, h: int, top_y: int, notch_x: int, notch_h: int, r: int) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    # Sol yuksek dudak + sag hafif asagi inen modern cep formu
    d.rounded_rectangle([0, top_y + notch_h - r, w - 1, h - 1], radius=r, fill=255)
    d.rounded_rectangle([0, top_y, notch_x, top_y + notch_h + r], radius=r, fill=255)
    d.polygon(
        [(notch_x - r // 2, top_y + 2), (notch_x + int(notch_h * 1.3), top_y + notch_h), (notch_x - r // 2, top_y + notch_h)],
        fill=255,
    )
    return mask


def _make_mini_card(
    cw: int,
    ch: int,
    r: int,
    preview: Image.Image | None,
    locked: bool,
    is_center: bool,
    scale: int,
) -> Image.Image:
    card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    if preview is not None and not locked:
        fitted = ImageOps.fit(preview.convert("RGBA"), (cw, ch), Image.Resampling.LANCZOS)
        card.paste(fitted, (0, 0), _make_rounded_mask(cw, ch, r))
    else:
        bg_top = _rgba("#263652" if is_center else "#1C2940", 248)
        bg_bot = _rgba("#162136" if is_center else "#121C2E", 248)
        grad = _make_vertical_gradient(cw, ch, bg_top, bg_bot)
        card.paste(grad, (0, 0), _make_rounded_mask(cw, ch, r))
        d = ImageDraw.Draw(card)
        if locked and is_center:
            # Ortadaki kartta zarif parlak asma kilit simgesi
            cx, cy = cw // 2, int(ch * 0.42)
            lw = 2 * scale
            sh_r = 7 * scale
            d.arc([cx - sh_r, cy - 11 * scale, cx + sh_r, cy + 3 * scale], start=180, end=0, fill=_rgba("#00D4FF"), width=lw)
            d.rounded_rectangle(
                [cx - 10 * scale, cy - 3 * scale, cx + 10 * scale, cy + 12 * scale],
                radius=4 * scale,
                fill=_rgba("#0A2B3D", 230),
                outline=_rgba("#00D4FF"),
                width=lw,
            )
            d.ellipse([cx - 2 * scale, cy + 3 * scale, cx + 2 * scale, cy + 7 * scale], fill=_rgba("#00D4FF"))
        else:
            # Minimal belge/kart cizgileri
            lx0, lx1 = 9 * scale, cw - 9 * scale
            for i, frac in enumerate((0.26, 0.44, 0.62)):
                y = int(ch * frac)
                end_x = int(lx0 + (lx1 - lx0) * (0.72 if i == 0 else (0.92 if i == 1 else 0.58)))
                d.rounded_rectangle(
                    [lx0, y, end_x, y + 3 * scale],
                    radius=2 * scale,
                    fill=_rgba("#3A4F73", 170),
                )

    # Ince kenar isigi
    d_border = ImageDraw.Draw(card)
    d_border.rounded_rectangle(
        [0, 0, cw - 1, ch - 1],
        radius=r,
        outline=_rgba("#5A75A0" if is_center else "#3E547A", 165),
        width=max(1, scale),
    )
    return card


def render_glass_folder_frame(
    *,
    width: int,
    height: int,
    title: str,
    subtitle: str,
    previews: list[Image.Image],
    locked: bool,
    hover_t: float,
) -> Image.Image:
    """2x supersampled koyu buzlu cam 3D klasor karesi uretir (hover_t: 0.0 .. 1.0)."""
    s = 2
    W, H = width * s, height * s
    eased = 1.0 - (1.0 - hover_t) ** 2

    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    pad_x = 18 * s
    fw = W - pad_x * 2
    back_top = 26 * s
    back_bot = H - 18 * s
    fh = back_bot - back_top
    r = 16 * s

    # 1. Yumusak alt golge
    shadow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow_layer)
    sd.rounded_rectangle(
        [pad_x + 6 * s, back_bot - 22 * s, pad_x + fw - 6 * s, back_bot + 5 * s],
        radius=12 * s,
        fill=(0, 0, 0, round(115 + 45 * eased)),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=9 * s))
    canvas.alpha_composite(shadow_layer)

    # 2. Arka klasor govdesi
    back_mask = _build_folder_back_mask(fw, fh, 0, int(fw * 0.40), 18 * s, r)
    back_grad = _make_vertical_gradient(
        fw, fh, _rgba("#19263E", 248), _rgba("#0E1729", 252)
    )
    back_layer = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    back_layer.paste(back_grad, (0, 0), back_mask)
    # Ince arka kenar parlakligi
    back_edge = back_mask.filter(ImageFilter.FIND_EDGES)
    rim_col = _lerp_rgb("#314669", "#00D4FF", eased * 0.45)
    rim_img = Image.new("RGBA", (fw, fh), (*rim_col, 145))
    back_layer.paste(rim_img, (0, 0), back_edge)
    canvas.alpha_composite(back_layer, (pad_x, back_top))

    # 3. Iceriden cikan 3 kart (hover'da yukari kalkip yelpaze gibi acilir)
    cw, ch = int(fw * 0.40), int(fh * 0.62)
    base_cx = W // 2
    base_cy = back_top + int(fh * 0.46)
    lift = int(14 * s * eased)
    spread = int((34 + 14 * eased) * s)
    angles = (-(8 + 6 * eased), 0, (8 + 6 * eased))
    offsets_x = (-spread, 0, spread)
    order = [0, 2, 1]  # Orta kart en onde

    for i in order:
        img_src = None
        if not locked and previews:
            # 1 veya 2 gorsel varsa ortada ve yanlarda akilli yerlestir
            if len(previews) == 1:
                img_src = previews[0] if i == 1 else None
            elif len(previews) == 2:
                img_src = previews[0] if i == 0 else (previews[1] if i == 1 else None)
            else:
                img_src = previews[i]
        mini = _make_mini_card(cw, ch, 9 * s, img_src, locked, is_center=(i == 1), scale=s)
        rotated = mini.rotate(angles[i], resample=Image.Resampling.BICUBIC, expand=True)
        cx = base_cx + offsets_x[i]
        cy = base_cy - (lift + (6 * s if i == 1 else 0))
        canvas.alpha_composite(rotated, (cx - rotated.width // 2, cy - rotated.height // 2))

    # 4. On buzlu koyu cam cep (kartlarin alt yarisini yari saydam orter)
    front_top_rel = int(fh * 0.36)
    front_h = fh - front_top_rel
    front_mask = _build_folder_front_mask(fw, front_h, 0, int(fw * 0.42), 14 * s, r)
    top_rgb = _lerp_rgb("#1C2A44", "#213352", eased)
    front_grad = _make_vertical_gradient(
        fw, front_h, (*top_rgb, 212), _rgba("#0C1322", 246)
    )
    front_layer = Image.new("RGBA", (fw, front_h), (0, 0, 0, 0))
    front_layer.paste(front_grad, (0, 0), front_mask)

    # Ust parlak cam isigi (specular rim)
    front_edge = front_mask.filter(ImageFilter.FIND_EDGES)
    f_rim_col = _lerp_rgb("#425D8A", "#00D4FF" if not locked else "#38BDF8", 0.15 + 0.65 * eased)
    f_rim_img = Image.new("RGBA", (fw, front_h), (*f_rim_col, round(170 + 70 * eased)))
    front_layer.paste(f_rim_img, (0, 0), front_edge)

    # Hafif sol ust cam yansima cizgisi
    sheen = Image.new("RGBA", (fw, front_h), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).polygon(
        [(0, 0), (int(fw * 0.52), 0), (int(fw * 0.22), front_h), (0, front_h)],
        fill=(255, 255, 255, round(11 + 8 * eased)),
    )
    front_layer.paste(sheen, (0, 0), Image.composite(sheen.split()[3], Image.new("L", (fw, front_h), 0), front_mask))

    # 5. Klasor adi, alt yazi ve durum rozeti (Acik / Kilitli)
    fd = ImageDraw.Draw(front_layer)
    f_title = _pil_font(15 * s, bold=True)
    f_sub = _pil_font(11 * s, bold=False)
    f_pill = _pil_font(9 * s, bold=True)

    title_str = title if len(title) <= 20 else (title[:19] + "…")
    tx = 16 * s
    ty = front_h - 42 * s
    fd.text((tx, ty), title_str, font=f_title, fill=_rgba("#F1F5F9"), anchor="lm")
    fd.text((tx, ty + 20 * s), subtitle, font=f_sub, fill=_rgba("#94A3B8"), anchor="lm")

    # Sag alt durum rozeti
    pill_txt = "Kilitli" if locked else "Açık"
    pill_fg = "#00D4FF" if locked else "#22C55E"
    pill_bg = "#0A2B3D" if locked else "#0D291C"
    pw = int(fd.textlength(pill_txt, font=f_pill)) + 16 * s
    ph = 20 * s
    px1 = fw - 14 * s
    px0 = px1 - pw
    py1 = front_h - 14 * s
    py0 = py1 - ph
    fd.rounded_rectangle(
        [px0, py0, px1, py1],
        radius=10 * s,
        fill=_rgba(pill_bg, 235),
        outline=_rgba(pill_fg, 170),
        width=max(1, s),
    )
    fd.text(((px0 + px1) // 2, (py0 + py1) // 2), pill_txt, font=f_pill, fill=_rgba(pill_fg), anchor="mm")

    canvas.alpha_composite(front_layer, (pad_x, back_top + front_top_rel))
    return canvas.resize((width, height), Image.Resampling.LANCZOS)


class GlassFolderCard(tk.Canvas):
    """Hover'da kartlari yukari kaldiran ve yelpaze gibi acan 3D buzlu cam klasor bileseni."""

    _STEPS = 6

    def __init__(
        self,
        parent: tk.Misc,
        *,
        title: str,
        subtitle: str,
        previews: list[Image.Image] | None = None,
        locked: bool = True,
        on_open=None,
        on_menu=None,
        width: int = 252,
        height: int = 188,
        bg: str | None = None,
    ) -> None:
        self._bg = bg or parent.cget("bg")
        self._on_open = on_open
        self._on_menu = on_menu
        self._step = 0
        self._target = 0
        self._job: str | None = None
        super().__init__(parent, width=width, height=height, bg=self._bg, highlightthickness=0, bd=0, cursor="hand2")

        prev_list = previews or []
        self._frames = [
            ImageTk.PhotoImage(
                render_glass_folder_frame(
                    width=width,
                    height=height,
                    title=title,
                    subtitle=subtitle,
                    previews=prev_list,
                    locked=locked,
                    hover_t=i / (self._STEPS - 1),
                ),
                master=self,
            )
            for i in range(self._STEPS)
        ]
        self._item = self.create_image(0, 0, image=self._frames[0], anchor="nw")
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._handle_open)
        self.bind("<Button-3>", self._handle_menu)

    def _on_enter(self, _e: tk.Event) -> None:
        self._animate(self._STEPS - 1)

    def _on_leave(self, _e: tk.Event) -> None:
        self._animate(0)

    def _animate(self, target: int) -> None:
        self._target = target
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

    def _handle_open(self, _e: tk.Event) -> None:
        if callable(self._on_open):
            self._on_open()

    def _handle_menu(self, e: tk.Event) -> None:
        if callable(self._on_menu):
            self._on_menu(e)
