#!/usr/bin/env python3
"""
VEVA 4K V96+ Automated HD `s/` Picon 7-Layer Super-Aggregator (`sync_hd_picons_auto.py`)
Works identically BOTH locally on Windows (`sync_hd_picons.bat`) AND in the cloud
via GitHub Actions (`.github/workflows/auto_sync_picons.yml`)!

7-Layer Non-Destructive Live Sync (Strict `s/`-ONLY, 148x126 True-Alpha VPI1 <= 14 KB):
  - Base    : Keeps all existing `s/*.vpi` (Logo_20240613 foundation — NEVER deleted!)
  - Layer 1 : `tar1971/picon-nilesat` — Dedicated MENA / Nilesat 7.0W packs (.zip + .tar.gz)
  - Layer 2 : `dreamboxone/online-picons` — 40 orbital satellites (.tar.gz via GitHub API)
  - Layer 3 : `jungla-team/Picon-enigma2-Movistar` — Astra 19.2E Movistar+ transparent (.zip)
  - Layer 4 : `ChocholousekPicons` (`picon.cz`) — 46+ orbital satellites 220x132 transparent (.7z)
  - Layer 5 : `picons/picons` Official Latest GitHub Release (`srp-full 220x132 light.on.transparent`)
  - Layer 6 : `OwnerPlugins/logos` Smart Gap-Filler (`src_mapping.txt` — fills MISSING keys ONLY!)
  - Layer 7 : Personal `custom_srp/` PNG overrides (highest priority — ALWAYS wins!)
"""
import os
import re
import sys
import json
import time
import calendar
import struct
import shutil
import hashlib
import tarfile
import zipfile
import tempfile
import argparse
import subprocess
import urllib.parse
import urllib.request
from collections import Counter
from io import BytesIO
from datetime import datetime, timezone
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from PIL import Image

# VEVA 4K V96+ HD VPI1 Specifications (strictly matching firmware V96..V98!)
HD_W             = 148
HD_H             = 126
BG_RGB           = (0x15, 0x14, 0x18)  # Royal Obsidian InfoBar BG (#151418) for edge AA
MAX_HD_VPI_BYTES = 14000               # Safe headroom under V96 16,304 B HTTP RX & 16 KB slot
DEFAULT_COLORS   = 63

# Upstream Source Endpoints
TAR1971_URLS = (
    "https://raw.githubusercontent.com/tar1971/picon-nilesat/main/picon.zip",
    "https://raw.githubusercontent.com/tar1971/picon-nilesat/main/picon1.tar.gz",
    "https://raw.githubusercontent.com/tar1971/picon-nilesat/main/picon2.tar.gz",
)
DREAMBOXONE_CONTENTS_API  = "https://api.github.com/repos/dreamboxone/online-picons/contents/picons"
JUNGLA_RELEASES_API       = "https://api.github.com/repos/jungla-team/Picon-enigma2-Movistar/releases/latest"
CHOCHO_PERMALINK_PRIMARY  = "https://picon.cz/download/7337/"
CHOCHO_PERMALINK_FALLBACK = "https://raw.githubusercontent.com/s3n0/e2plugins/master/ChocholousekPicons/src/id_for_permalinks(240501).log"
CHOCHO_DL_TEMPLATE        = "https://picon.cz/download/{id}/"
CHOCHO_UA                 = "Enigma2-Plugin/5.0.240624"
PICONS_RELEASES_API       = "https://api.github.com/repos/picons/picons/releases/latest"
OWNERPLUGINS_MAPPING_URL  = "https://raw.githubusercontent.com/OwnerPlugins/logos/main/src_mapping.txt"
OWNERPLUGINS_LOGO_TMPL    = "https://raw.githubusercontent.com/OwnerPlugins/logos/main/logos/{snp}.png"


# ==============================================================================
# VPI1 TRUE-ALPHA HD ENCODER (100% bit-compatible with VEVA 4K V96..V98)
# ==============================================================================
def rle_encode(data: bytes) -> bytes:
    out = bytearray()
    n = len(data)
    i = 0
    while i < n:
        run = 1
        while i + run < n and data[i + run] == data[i] and run < 129:
            run += 1
        if run >= 3:
            out.append(128 + (run - 2))
            out.append(data[i])
            i += run
        else:
            lit_start = i
            lit_len = 0
            while i < n and lit_len < 128:
                r = 1
                while i + r < n and data[i + r] == data[i] and r < 3:
                    r += 1
                if r >= 3 and lit_len > 0:
                    break
                i += 1
                lit_len += 1
            out.append(lit_len - 1)
            out.extend(data[lit_start : lit_start + lit_len])
    return bytes(out)


def encode_hd_vpi1(img: Image.Image, max_colors: int = DEFAULT_COLORS) -> bytes:
    """True-alpha 148x126 VPI1 encoder with auto-trim, LANCZOS scaling, and <=14 KB adaptive ladder."""
    rgba = img.convert("RGBA")
    alpha_ch = rgba.getchannel("A")
    bbox = alpha_ch.point(lambda a: 255 if a >= 16 else 0).getbbox()
    if bbox:
        rgba = rgba.crop(bbox)

    inner_w, inner_h = HD_W - 4, HD_H - 4  # 144 x 122
    if rgba.width > 0 and rgba.height > 0:
        scale = min(inner_w / rgba.width, inner_h / rgba.height)
        if scale < 1.0:
            new_w = max(1, int(round(rgba.width * scale)))
            new_h = max(1, int(round(rgba.height * scale)))
            rgba = rgba.resize((new_w, new_h), Image.Resampling.LANCZOS)
        elif scale > 1.0:
            s_cap = min(scale, 1.5)
            if s_cap > 1.05:
                new_w = min(inner_w, max(1, int(round(rgba.width * s_cap))))
                new_h = min(inner_h, max(1, int(round(rgba.height * s_cap))))
                rgba = rgba.resize((new_w, new_h), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (HD_W, HD_H), (0, 0, 0, 0))
    ox = (HD_W - rgba.width) // 2
    oy = (HD_H - rgba.height) // 2
    canvas.paste(rgba, (ox, oy))

    raw = canvas.tobytes()
    n_px = HD_W * HD_H
    bg_r, bg_g, bg_b = BG_RGB

    opaque_positions = []
    opaque_rgb = bytearray()
    for i in range(n_px):
        off = i * 4
        a = raw[off + 3]
        if a >= 128:
            opaque_positions.append(i)
            if a == 255:
                opaque_rgb.append(raw[off])
                opaque_rgb.append(raw[off + 1])
                opaque_rgb.append(raw[off + 2])
            else:
                inv = 255 - a
                opaque_rgb.append((raw[off] * a + bg_r * inv) // 255)
                opaque_rgb.append((raw[off + 1] * a + bg_g * inv) // 255)
                opaque_rgb.append((raw[off + 2] * a + bg_b * inv) // 255)

    if not opaque_positions:
        out_px = bytes(n_px)
        rle = rle_encode(out_px)
        return struct.pack("<4sHHHHI", b"VPI1", HD_W, HD_H, 1, 1, 0) + struct.pack("<I", 0) + rle

    op_im = Image.frombytes("RGB", (len(opaque_positions), 1), bytes(opaque_rgb))
    ladder = [c for c in (127, 63, 47, 31, 15) if c <= max_colors]
    if max_colors not in ladder and 1 <= max_colors <= 255:
        ladder.insert(0, max_colors)
    if not ladder:
        ladder = [15]

    best = None
    for cols in ladder:
        pal_im = op_im.quantize(colors=cols, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
        pal_raw = pal_im.getpalette() or []
        qpx = pal_im.tobytes()

        out_px = bytearray(n_px)
        max_q = 0
        for idx, pos in enumerate(opaque_positions):
            v = qpx[idx]
            if v > max_q:
                max_q = v
            out_px[pos] = v + 1

        num_colors = max_q + 2
        pal_bytes = bytearray(struct.pack("<I", 0x00000000))
        for ci in range(max_q + 1):
            r = pal_raw[ci * 3]
            g = pal_raw[ci * 3 + 1]
            b = pal_raw[ci * 3 + 2]
            pal_bytes.extend(struct.pack("<I", 0xFF000000 | (r << 16) | (g << 8) | b))

        out_bytes = bytes(out_px)
        rle_pixels = rle_encode(out_bytes)
        if len(rle_pixels) < len(out_bytes):
            flags = 1
            payload = rle_pixels
        else:
            flags = 0
            payload = out_bytes

        vpi = struct.pack("<4sHHHHI", b"VPI1", HD_W, HD_H, flags, num_colors, 0) + bytes(pal_bytes) + payload
        best = vpi
        if len(vpi) <= MAX_HD_VPI_BYTES:
            return vpi
    return best


# ==============================================================================
# SRP FILENAME PARSER & ORBITAL SATELLITE NORMALIZER
# ==============================================================================
def parse_any_srp_key(filename: str):
    """
    Parse EITHER:
      - Enigma2 10-part SRP: `1_0_19_1005_29_800_DCE0000_0_0_0.png` -> `1005_29_800`
      - Short 3/4-part SRP : `1005_29_800.png` / `1005_29_800_.png` -> `1005_29_800`
    Returns canonical VEVA 4K key `f"{sid:x}_{tsid:x}_{onid:x}"` or None.
    """
    base = os.path.basename(filename)
    if not base.lower().endswith(".png"):
        return None
    stem = base[:-4]
    parts = stem.split("_")

    # Enigma2 full service reference: 1_0_<STYPE>_<SID>_<TSID>_<ONID>_<NS>_0_0_0
    if len(parts) >= 7 and parts[0] in ("1", "4097", "5001", "5002") and parts[1] == "0":
        try:
            sid  = int(parts[3], 16)
            tsid = int(parts[4], 16)
            onid = int(parts[5], 16)
        except ValueError:
            return None
    elif len(parts) >= 3 and parts[0] and parts[1] and parts[2]:
        try:
            sid  = int(parts[0], 16)
            tsid = int(parts[1], 16)
            onid = int(parts[2], 16)
        except ValueError:
            return None
    else:
        return None

    if not (0 <= sid <= 0xFFFF and 0 <= tsid <= 0xFFFF and 0 <= onid <= 0xFFFF):
        return None
    if sid == 0 and tsid == 0 and onid == 0:
        return None
    return f"{sid:x}_{tsid:x}_{onid:x}"


_SAT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([EW])", re.I)


def normalize_sat_code(sat_text: str):
    """Normalize orbital position string (e.g. '7w', '7.0W', '19.2e', '0.8W') -> '7.0W', '19.2E', '0.8W'."""
    if not sat_text:
        return None
    m = _SAT_RE.search(sat_text)
    if not m:
        return None
    try:
        deg = float(m.group(1))
    except ValueError:
        return None
    hemi = m.group(2).upper()
    return f"{deg:.1f}{hemi}"


# Smart Newest-Wins (`mtime` + Bulk-CI Guard) Layer Priorities & Constants
LAYER_PRIORITY = {
    "ownerplugins-gaps": 0,
    "tar1971": 1,
    "dreamboxone": 2,
    "jungla-team": 3,
    "chocholousek": 4,
    "picons/picons": 5,
    "custom_srp": 100,
}
MIN_VALID_MTIME = 1262304000  # 2010-01-01 00:00:00 UTC


def _is_valid_mtime(mt: int, now_ts: int = None) -> bool:
    if now_ts is None:
        now_ts = int(time.time())
    return MIN_VALID_MTIME <= int(mt) <= now_ts + 86400


def detect_bulk_ci(mtimes: list) -> tuple:
    """
    Detect whether an archive's PNG timestamps are real per-file edit mtimes or a
    single-day CI bulk repack.
    Returns `(is_bulk: bool, bulk_ts: int)`:
      - Filter valid epoch timestamps (`2010-01-01 <= mt <= now + 86400`).
      - If `len(valid) >= 20` and the single most-common UTC day accounts for
        `>= 90%` of valid files -> `(True, max(valid))` (`[BULK CI]`).
      - Otherwise -> `(False, 0)` (`[REAL mtimes]`).
    """
    now_ts = int(time.time())
    valid = [int(mt) for mt in mtimes if _is_valid_mtime(mt, now_ts)]
    if len(valid) >= 20:
        day_counts = Counter(mt // 86400 for mt in valid)
        _, top_cnt = day_counts.most_common(1)[0]
        if top_cnt * 100 >= len(valid) * 90:
            return (True, max(valid))
    return (False, 0)


def _should_accept_entry(
    key: str,
    new_prio: int,
    new_mt: int,
    new_real: bool,
    new_bulk_ts: int,
    key_to_sha: dict,
    key_meta: dict,
    priority_only: bool = False,
    newest_wins_stats: dict = None,
) -> bool:
    """Smart Newest-Wins conflict resolution matrix (default ON; --priority-only uses static prio)."""
    if key not in key_to_sha:
        return True
    if key_meta is None or key not in key_meta:
        return True

    cur_prio, cur_mt, cur_real, cur_bulk_ts, _cur_src = key_meta[key]

    # Rule 1: custom_srp (prio == 100) ALWAYS wins and is NEVER overwritten
    if new_prio == 100:
        return True
    if cur_prio == 100:
        return False

    # Rule 2: ownerplugins-gaps (prio == 0) is a STRICT gap-filler — NEVER overwrites existing keys
    if new_prio == 0:
        return False
    if cur_prio == 0:
        return True

    # Rule 3: legacy --priority-only mode
    if priority_only:
        return new_prio >= cur_prio

    # Rule 4: Both have REAL mtimes
    if new_real and cur_real:
        if new_mt > cur_mt + 86400:
            if new_prio < cur_prio and newest_wins_stats is not None:
                newest_wins_stats["overrode_older_higher_prio"] += 1
            return True
        if cur_mt > new_mt + 86400:
            if new_prio > cur_prio and newest_wins_stats is not None:
                newest_wins_stats["blocked_older_higher_prio"] += 1
            return False
        # Within 1-day tie: higher static prio wins
        return new_prio >= cur_prio

    # Rule 5: One REAL mtime, one BULK CI (or non-real)
    if new_real != cur_real:
        recent_cutoff = int(time.time()) - 365 * 86400
        if new_real:
            # Incoming is REAL, current is BULK CI
            if new_mt > cur_bulk_ts or new_mt >= recent_cutoff:
                if new_prio < cur_prio and newest_wins_stats is not None:
                    newest_wins_stats["overrode_older_higher_prio"] += 1
                return True
            return new_prio >= cur_prio
        else:
            # Current is REAL, incoming is BULK CI
            if cur_mt > new_bulk_ts or cur_mt >= recent_cutoff:
                if new_prio > cur_prio and newest_wins_stats is not None:
                    newest_wins_stats["blocked_older_higher_prio"] += 1
                return False
            return new_prio >= cur_prio

    # Rule 6: Both BULK CI (or non-real) -> higher static prio wins
    return new_prio >= cur_prio


def _register_sha(
    key: str,
    sha_hex: str,
    key_to_sha: dict,
    key_source=None,
    source_name: str = "",
    key_meta: dict = None,
    mtime: int = 0,
    is_real_mtime: bool = False,
    bulk_ts: int = 0,
    priority_only: bool = False,
    newest_wins_stats: dict = None,
) -> bool:
    new_prio = LAYER_PRIORITY.get(source_name, 0)
    if not _should_accept_entry(
        key, new_prio, int(mtime), bool(is_real_mtime), int(bulk_ts),
        key_to_sha, key_meta, priority_only=priority_only, newest_wins_stats=newest_wins_stats,
    ):
        return False
    key_to_sha[key] = sha_hex
    if key_source is not None and source_name:
        key_source[key] = source_name
    if key_meta is not None:
        key_meta[key] = (new_prio, int(mtime), bool(is_real_mtime), int(bulk_ts), source_name)
    return True


def _register_png(
    key: str,
    pb: bytes,
    key_to_sha: dict,
    unique_pngs: dict,
    key_source=None,
    source_name: str = "",
    key_meta: dict = None,
    mtime: int = 0,
    is_real_mtime: bool = False,
    bulk_ts: int = 0,
    priority_only: bool = False,
    newest_wins_stats: dict = None,
) -> bool:
    if not pb or not pb.startswith(b"\x89PNG"):
        return False
    h = hashlib.sha256(pb).hexdigest()
    accepted = _register_sha(
        key, h, key_to_sha,
        key_source=key_source, source_name=source_name,
        key_meta=key_meta, mtime=mtime, is_real_mtime=is_real_mtime, bulk_ts=bulk_ts,
        priority_only=priority_only, newest_wins_stats=newest_wins_stats,
    )
    if accepted and h not in unique_pngs:
        unique_pngs[h] = pb
    return accepted


def extract_zip_pngs(
    zip_bytes: bytes,
    key_to_sha: dict,
    unique_pngs: dict,
    key_source=None,
    source_name: str = "",
    key_meta: dict = None,
    priority_only: bool = False,
    newest_wins_stats: dict = None,
    archive_info: dict = None,
) -> int:
    """Extract all SRP PNGs from an in-memory .zip archive with UTC mtime + BULK CI detection."""
    parsed = []
    all_mtimes = []
    now_ts = int(time.time())
    with zipfile.ZipFile(BytesIO(zip_bytes), "r") as zf:
        for zi in zf.infolist():
            if zi.is_dir():
                continue
            key = parse_any_srp_key(zi.filename)
            if not key:
                continue
            try:
                pb = zf.read(zi)
            except Exception:
                continue
            if not pb or not pb.startswith(b"\x89PNG"):
                continue
            try:
                mt = int(calendar.timegm(zi.date_time + (0, 0, 0)))
            except Exception:
                mt = 0
            all_mtimes.append(mt)
            parsed.append((key, pb, mt))

    is_bulk, bulk_ts = detect_bulk_ci(all_mtimes)
    if archive_info is not None:
        archive_info["is_bulk"] = is_bulk
        archive_info["bulk_ts"] = bulk_ts
        archive_info["label"] = "[BULK CI]" if is_bulk else "[REAL mtimes]"

    cnt = 0
    for key, pb, mt in parsed:
        is_real = (not is_bulk) and _is_valid_mtime(mt, now_ts)
        _register_png(
            key, pb, key_to_sha, unique_pngs,
            key_source=key_source, source_name=source_name,
            key_meta=key_meta, mtime=mt, is_real_mtime=is_real, bulk_ts=bulk_ts,
            priority_only=priority_only, newest_wins_stats=newest_wins_stats,
        )
        cnt += 1
    return cnt


def extract_tar_pngs(
    tar_bytes: bytes,
    mode: str,
    key_to_sha: dict,
    unique_pngs: dict,
    key_source=None,
    source_name: str = "",
    key_meta: dict = None,
    priority_only: bool = False,
    newest_wins_stats: dict = None,
    archive_info: dict = None,
):
    """Extract all SRP PNGs (direct files + resolved symlinks/hardlinks) with mtime + BULK CI detection."""
    target_sha = {}
    target_mtime = {}
    direct_entries = []
    pending_links = []
    all_mtimes = []
    now_ts = int(time.time())

    with tarfile.open(fileobj=BytesIO(tar_bytes), mode=mode) as tf:
        for m in tf.getmembers():
            if not m.name.lower().endswith(".png"):
                continue
            norm_name = m.name.lstrip("./")
            if m.isfile():
                try:
                    fobj = tf.extractfile(m)
                    if fobj is None:
                        continue
                    pb = fobj.read()
                except Exception:
                    continue
                if not pb.startswith(b"\x89PNG"):
                    continue
                h = hashlib.sha256(pb).hexdigest()
                if h not in unique_pngs:
                    unique_pngs[h] = pb
                mt = int(m.mtime)
                all_mtimes.append(mt)
                bname = os.path.basename(norm_name)
                target_sha[norm_name] = h
                target_sha[bname] = h
                target_mtime[norm_name] = mt
                target_mtime[bname] = mt
                key = parse_any_srp_key(norm_name)
                if key:
                    direct_entries.append((key, h, mt))
            elif m.issym() or m.islnk():
                key = parse_any_srp_key(norm_name)
                if not key:
                    continue
                if m.issym():
                    base_dir = os.path.dirname(norm_name)
                    resolved = os.path.normpath(os.path.join(base_dir, m.linkname)).replace("\\", "/").lstrip("./")
                else:
                    resolved = m.linkname.lstrip("./")
                pending_links.append((key, resolved, os.path.basename(resolved)))

    is_bulk, bulk_ts = detect_bulk_ci(all_mtimes)
    if archive_info is not None:
        archive_info["is_bulk"] = is_bulk
        archive_info["bulk_ts"] = bulk_ts
        archive_info["label"] = "[BULK CI]" if is_bulk else "[REAL mtimes]"

    direct_keys = 0
    for key, h, mt in direct_entries:
        is_real = (not is_bulk) and _is_valid_mtime(mt, now_ts)
        _register_sha(
            key, h, key_to_sha,
            key_source=key_source, source_name=source_name,
            key_meta=key_meta, mtime=mt, is_real_mtime=is_real, bulk_ts=bulk_ts,
            priority_only=priority_only, newest_wins_stats=newest_wins_stats,
        )
        direct_keys += 1

    link_keys = 0
    for key, resolved, bname in pending_links:
        h = target_sha.get(resolved) or target_sha.get(bname)
        if h:
            mt = target_mtime.get(resolved, target_mtime.get(bname, 0))
            is_real = (not is_bulk) and _is_valid_mtime(mt, now_ts)
            _register_sha(
                key, h, key_to_sha,
                key_source=key_source, source_name=source_name,
                key_meta=key_meta, mtime=mt, is_real_mtime=is_real, bulk_ts=bulk_ts,
                priority_only=priority_only, newest_wins_stats=newest_wins_stats,
            )
            link_keys += 1

    return direct_keys, link_keys


# ==============================================================================
# HTTP HELPERS & 7Z EXTRACTOR
# ==============================================================================
def http_get(url: str, headers=None, timeout: int = 45, retries: int = 2) -> bytes:
    hdrs = {"User-Agent": "VEVA4K-PiconSync/3.0"}
    if headers:
        hdrs.update(headers)
    if "api.github.com" in url:
        tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if tok:
            hdrs["Authorization"] = f"Bearer {tok}"
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise last_err


def find_7z_binary():
    for name in ("7z", "7za", "7zz"):
        p = shutil.which(name)
        if p:
            return p
    for win_p in (
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ):
        if os.path.exists(win_p):
            return win_p
    return None


def extract_7z(archive_path: str, dest_dir: str, seven_z_bin=None) -> bool:
    if seven_z_bin:
        res = subprocess.run(
            [seven_z_bin, "e", "-y", f"-o{dest_dir}", archive_path, "*.png", "-r"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return res.returncode == 0
    try:
        import py7zr
        with py7zr.SevenZipFile(archive_path, mode="r") as z:
            z.extractall(path=dest_dir)
        return True
    except Exception:
        return False


# ==============================================================================
# PARALLEL DEDUPLICATED PNG -> HD VPI1 CONVERTER
# ==============================================================================
def _encode_png_bytes_worker(task):
    sha_hex, png_bytes, max_colors = task
    try:
        with Image.open(BytesIO(png_bytes)) as im:
            vpi = encode_hd_vpi1(im, max_colors=max_colors)
        return (sha_hex, vpi, None)
    except Exception as e:
        return (sha_hex, None, str(e))


def batch_encode_unique_pngs(unique_pngs: dict, max_colors: int, workers: int) -> dict:
    """Encode each unique PNG (keyed by sha256) ONCE across CPU cores."""
    if not unique_pngs:
        return {}
    tasks = [(h, b, max_colors) for h, b in unique_pngs.items()]
    encoded = {}
    errs = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for idx, (h, vpi, err) in enumerate(pool.map(_encode_png_bytes_worker, tasks, chunksize=32), 1):
            if vpi is not None:
                encoded[h] = vpi
            else:
                errs += 1
            if idx % 2000 == 0 or idx == len(tasks):
                print(f"    encoded {idx:,}/{len(tasks):,} unique PNGs (errs={errs})")
    return encoded


# ==============================================================================
# LAYER 1: `tar1971/picon-nilesat` (DEDICATED MENA / NILESAT 7.0W PACK)
# ==============================================================================
def collect_tar1971_nilesat(key_to_sha: dict, unique_pngs: dict, key_source=None,
                            key_meta=None, priority_only: bool = False, newest_wins_stats=None):
    print("\n[LAYER 1] Fetching `tar1971/picon-nilesat` (MENA / Nilesat 7.0W packs)...")
    total = 0
    for url in TAR1971_URLS:
        name = os.path.basename(url)
        try:
            data = http_get(url, timeout=90, retries=2)
            ainfo = {}
            if name.lower().endswith(".zip") or data.startswith(b"PK\x03\x04"):
                cnt = extract_zip_pngs(
                    data, key_to_sha, unique_pngs, key_source, "tar1971",
                    key_meta=key_meta, priority_only=priority_only,
                    newest_wins_stats=newest_wins_stats, archive_info=ainfo,
                )
            else:
                d_cnt, l_cnt = extract_tar_pngs(
                    data, "r:gz", key_to_sha, unique_pngs, key_source, "tar1971",
                    key_meta=key_meta, priority_only=priority_only,
                    newest_wins_stats=newest_wins_stats, archive_info=ainfo,
                )
                cnt = d_cnt + l_cnt
            total += cnt
            print(f"  [OK] {name}: +{cnt:,} SRP icons ({len(data)/(1024*1024):.1f} MB) {ainfo.get('label', '')}")
        except Exception as e:
            print(f"  [WARN] {name} skipped ({e})")
    print(f"[LAYER 1 DONE] tar1971/picon-nilesat contributed {total:,} SRP mappings.")
    return total


# ==============================================================================
# LAYER 2: `dreamboxone/online-picons` (40 ORBITAL SATELLITES .tar.gz)
# ==============================================================================
def collect_dreamboxone(key_to_sha: dict, unique_pngs: dict, sat_filter=None,
                        max_dl_workers: int = 4, key_source=None,
                        key_meta=None, priority_only: bool = False, newest_wins_stats=None):
    print("\n[LAYER 2] Querying `dreamboxone/online-picons` orbital satellite packs...")
    try:
        items = json.loads(http_get(DREAMBOXONE_CONTENTS_API, timeout=30).decode("utf-8"))
        if not isinstance(items, list):
            print("  [WARN] Unexpected GitHub contents response; skipping Layer 2.")
            return 0
    except Exception as e:
        print(f"  [WARN] Could not query dreamboxone/online-picons ({e}); skipping Layer 2.")
        return 0

    packs = []
    for it in items:
        nm = it.get("name", "")
        dl_url = it.get("download_url")
        if not nm.lower().endswith(".tar.gz") or not dl_url:
            continue
        sat_norm = normalize_sat_code(nm)
        if sat_filter and sat_norm and sat_norm not in sat_filter:
            continue
        if sat_filter and not sat_norm:
            continue
        packs.append((nm, sat_norm or nm, dl_url))

    print(f"  [OK] Found {len(packs)} orbital .tar.gz packs -> downloading...")
    total = 0

    def dl_one(item):
        nm, label, url = item
        try:
            data = http_get(url, timeout=90, retries=2)
            return (nm, label, data, None)
        except Exception as e:
            return (nm, label, None, str(e))

    with ThreadPoolExecutor(max_workers=max_dl_workers) as pool:
        for idx, (nm, label, data, err) in enumerate(pool.map(dl_one, packs), 1):
            if err or not data:
                print(f"    [{idx}/{len(packs)}] {label}: skipped ({err})")
                continue
            try:
                ainfo = {}
                d_cnt, l_cnt = extract_tar_pngs(
                    data, "r:gz", key_to_sha, unique_pngs, key_source, "dreamboxone",
                    key_meta=key_meta, priority_only=priority_only,
                    newest_wins_stats=newest_wins_stats, archive_info=ainfo,
                )
                cnt = d_cnt + l_cnt
                total += cnt
                print(f"    [{idx}/{len(packs)}] {label}: +{cnt:,} SRP icons ({len(data)/1024:.0f} KB) {ainfo.get('label', '')}")
            except Exception as e:
                print(f"    [{idx}/{len(packs)}] {label}: tar.gz extract failed ({e})")

    print(f"[LAYER 2 DONE] dreamboxone/online-picons contributed {total:,} SRP mappings.")
    return total


# ==============================================================================
# LAYER 3: `jungla-team/Picon-enigma2-Movistar` (ASTRA 19.2E TRANSPARENT)
# ==============================================================================
def collect_jungla_movistar(key_to_sha: dict, unique_pngs: dict, key_source=None,
                            key_meta=None, priority_only: bool = False, newest_wins_stats=None):
    print("\n[LAYER 3] Checking `jungla-team/Picon-enigma2-Movistar` latest release...")
    try:
        rel = json.loads(http_get(JUNGLA_RELEASES_API, timeout=30).decode("utf-8"))
    except Exception as e:
        print(f"  [WARN] Could not query jungla-team release API ({e}); skipping Layer 3.")
        return 0

    asset = None
    for a in rel.get("assets", []):
        nm = a.get("name", "").lower()
        if "transparente" in nm and nm.endswith(".zip"):
            asset = a
            break
    if not asset:
        for a in rel.get("assets", []):
            nm = a.get("name", "").lower()
            if "transparent" in nm and nm.endswith(".zip"):
                asset = a
                break
    if not asset:
        print("  [WARN] No matching transparent .zip asset found in jungla-team release.")
        return 0

    tag = rel.get("tag_name", "latest")
    print(f"  [DL] Downloading {asset['name']} ({tag}, {asset.get('size', 0)/(1024*1024):.1f} MB)...")
    try:
        zip_bytes = http_get(asset["browser_download_url"], timeout=120, retries=2)
        ainfo = {}
        cnt = extract_zip_pngs(
            zip_bytes, key_to_sha, unique_pngs, key_source, "jungla-team",
            key_meta=key_meta, priority_only=priority_only,
            newest_wins_stats=newest_wins_stats, archive_info=ainfo,
        )
        print(f"[LAYER 3 DONE] jungla-team ({tag}) contributed {cnt:,} SRP mappings {ainfo.get('label', '')}.")
        return cnt
    except Exception as e:
        print(f"  [WARN] jungla-team download/extract failed ({e}); skipping Layer 3.")
        return 0


# ==============================================================================
# LAYER 4: CHOCHOLOUSEK (picon.cz) — ALL 46+ ORBITAL SATELLITES
# ==============================================================================
def collect_chocholousek(key_to_sha: dict, unique_pngs: dict, sat_filter=None,
                         max_dl_workers: int = 4, key_source=None,
                         key_meta=None, priority_only: bool = False, newest_wins_stats=None):
    print("\n[LAYER 4] Fetching ChocholousekPicons (picon.cz) orbital satellite index...")
    seven_z = find_7z_binary()
    has_py7zr = False
    if not seven_z:
        try:
            import py7zr  # noqa: F401
            has_py7zr = True
        except ImportError:
            pass
    if not seven_z and not has_py7zr:
        print("  [WARN] Neither 7z nor py7zr installed — skipping Layer 4 (install `py7zr` or 7-Zip!).")
        return 0

    log_txt = None
    try:
        raw = http_get(CHOCHO_PERMALINK_PRIMARY, headers={"User-Agent": CHOCHO_UA, "Referer": CHOCHO_PERMALINK_PRIMARY}, timeout=25)
        log_txt = raw.decode("utf-8", errors="replace")
        print("  [OK] Loaded live index from picon.cz/download/7337/")
    except Exception as e:
        print(f"  [WARN] picon.cz live index failed ({e}); falling back to GitHub mirror...")
        try:
            raw = http_get(CHOCHO_PERMALINK_FALLBACK, timeout=25)
            log_txt = raw.decode("utf-8", errors="replace")
        except Exception as e2:
            print(f"  [WARN] Chocholousek index unavailable ({e2}); skipping Layer 4.")
            return 0

    packs = []
    pat = re.compile(r"^(\d+)\s+picontransparent-220x132-(\d+(?:\.\d+)?[EW])_by_chocholousek\.7z$", re.I)
    for ln in log_txt.splitlines():
        m = pat.match(ln.strip())
        if not m:
            continue
        pid = m.group(1)
        sat = normalize_sat_code(m.group(2)) or m.group(2).upper()
        if sat_filter and sat not in sat_filter:
            continue
        packs.append((pid, sat))

    print(f"  [OK] Found {len(packs)} orbital satellite 220x132 transparent packs -> downloading...")
    added_keys = 0
    now_ts = int(time.time())

    def dl_one(item):
        pid, sat = item
        url = CHOCHO_DL_TEMPLATE.format(id=pid)
        try:
            data = http_get(url, headers={"User-Agent": CHOCHO_UA, "Referer": url}, timeout=60, retries=2)
            if not data.startswith(b"7z\xbc\xaf'\x1c"):
                return (sat, None, "non-7z response")
            return (sat, data, None)
        except Exception as e:
            return (sat, None, str(e))

    with tempfile.TemporaryDirectory(prefix="veva_chocho_") as tmp:
        with ThreadPoolExecutor(max_workers=max_dl_workers) as dl_pool:
            for idx, (sat, data, err) in enumerate(dl_pool.map(dl_one, packs), 1):
                if err or not data:
                    print(f"    [{idx}/{len(packs)}] {sat}: skipped ({err})")
                    continue
                arch_p = os.path.join(tmp, f"{sat}.7z")
                ext_d  = os.path.join(tmp, f"ext_{sat}")
                os.makedirs(ext_d, exist_ok=True)
                with open(arch_p, "wb") as f:
                    f.write(data)
                ok = extract_7z(arch_p, ext_d, seven_z_bin=seven_z)
                try:
                    os.remove(arch_p)
                except OSError:
                    pass
                if not ok:
                    print(f"    [{idx}/{len(packs)}] {sat}: 7z extract failed")
                    continue

                sat_items = []
                sat_mtimes = []
                for root, _, files in os.walk(ext_d):
                    for fn in files:
                        key = parse_any_srp_key(fn)
                        if not key:
                            continue
                        fp = os.path.join(root, fn)
                        try:
                            with open(fp, "rb") as f:
                                pb = f.read()
                            if not pb or not pb.startswith(b"\x89PNG"):
                                continue
                            mt = int(os.path.getmtime(fp))
                            sat_mtimes.append(mt)
                            sat_items.append((key, pb, mt))
                        except OSError:
                            continue

                is_bulk, bulk_ts = detect_bulk_ci(sat_mtimes)
                label_tag = "[BULK CI]" if is_bulk else "[REAL mtimes]"
                sat_cnt = 0
                for key, pb, mt in sat_items:
                    is_real = (not is_bulk) and _is_valid_mtime(mt, now_ts)
                    _register_png(
                        key, pb, key_to_sha, unique_pngs,
                        key_source=key_source, source_name="chocholousek",
                        key_meta=key_meta, mtime=mt, is_real_mtime=is_real, bulk_ts=bulk_ts,
                        priority_only=priority_only, newest_wins_stats=newest_wins_stats,
                    )
                    sat_cnt += 1
                    added_keys += 1
                shutil.rmtree(ext_d, ignore_errors=True)
                print(f"    [{idx}/{len(packs)}] {sat}: +{sat_cnt:,} SRP icons ({len(data)/1024:.0f} KB) {label_tag}")

    print(f"[LAYER 4 DONE] Chocholousek contributed {added_keys:,} SRP mappings.")
    return added_keys


# ==============================================================================
# LAYER 5: OFFICIAL `picons/picons` LATEST GITHUB RELEASE (.symlink.tar.xz)
# ==============================================================================
def collect_picons_github(key_to_sha: dict, unique_pngs: dict, key_source=None,
                          key_meta=None, priority_only: bool = False, newest_wins_stats=None):
    print("\n[LAYER 5] Checking official `picons/picons` latest GitHub release...")
    try:
        rel = json.loads(http_get(PICONS_RELEASES_API, timeout=30).decode("utf-8"))
    except Exception as e:
        print(f"  [WARN] Could not query picons/picons releases API ({e}); skipping Layer 5.")
        return 0, None

    tag = rel.get("tag_name", "unknown")
    pub = rel.get("published_at", "")
    asset = None
    for a in rel.get("assets", []):
        nm = a.get("name", "").lower()
        if "srp-full" in nm and "220x132" in nm and "light.on.transparent" in nm and nm.endswith("symlink.tar.xz"):
            asset = a
            break
    if not asset:
        for a in rel.get("assets", []):
            nm = a.get("name", "").lower()
            if "srp-full" in nm and "220x132" in nm and "light.on.transparent" in nm and nm.endswith(".tar.xz"):
                asset = a
                break
    if not asset:
        print("  [WARN] No matching srp-full 220x132 light.on.transparent .tar.xz asset found!")
        return 0, tag

    print(f"  [OK] Latest release: {tag} (published {pub})")
    print(f"  [DL] Downloading {asset['name']} ({asset['size']/(1024*1024):.1f} MB)...")
    try:
        tar_bytes = http_get(asset["browser_download_url"], timeout=180, retries=2)
    except Exception as e:
        print(f"  [WARN] Download failed ({e}); skipping Layer 5.")
        return 0, tag

    ainfo = {}
    direct_keys, link_keys = extract_tar_pngs(
        tar_bytes, "r:xz", key_to_sha, unique_pngs, key_source, "picons/picons",
        key_meta=key_meta, priority_only=priority_only,
        newest_wins_stats=newest_wins_stats, archive_info=ainfo,
    )
    total = direct_keys + link_keys
    print(f"[LAYER 5 DONE] picons/picons ({tag}): {total:,} SRP mappings ({direct_keys:,} direct + {link_keys:,} symlinks) {ainfo.get('label', '')}.")
    return total, tag


# ==============================================================================
# LAYER 6: `OwnerPlugins/logos` SMART GAP-FILLER (MISSING KEYS ONLY!)
# ==============================================================================
def parse_ownerplugins_mapping(mapping_text: str, sat_filter=None):
    """
    Parse `src_mapping.txt` lines formatted `1_0_... - <SNP_NAME> - <SAT>`.
    Returns list of `(canonical_key, snp_name)` tuples (skipping UNKN & invalid entries).
    """
    entries = []
    for raw_ln in mapping_text.splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = [p.strip() for p in ln.split(" - ")]
        if len(parts) < 2:
            continue
        ref_str, snp = parts[0], parts[1]
        if not snp or snp.upper() == "UNKN" or "/" in snp or "\\" in snp or ".." in snp:
            continue
        if sat_filter and len(parts) >= 3:
            sat_norm = normalize_sat_code(parts[2])
            if sat_norm and sat_norm not in sat_filter:
                continue
        key = parse_any_srp_key(ref_str if ref_str.lower().endswith(".png") else f"{ref_str}.png")
        if not key:
            continue
        entries.append((key, snp))
    return entries


def collect_ownerplugins_gaps(key_to_sha: dict, unique_pngs: dict, existing_disk_keys: set,
                              max_gaps: int = 1500, sat_filter=None, max_dl_workers: int = 8,
                              key_source=None, key_meta=None, priority_only: bool = False, newest_wins_stats=None):
    print(f"\n[LAYER 6] Checking `OwnerPlugins/logos` smart gap-filler (max {max_gaps:,} missing logos)...")
    if max_gaps <= 0:
        print("  [SKIP] --max-owner-gaps <= 0.")
        return 0
    try:
        mapping_txt = http_get(OWNERPLUGINS_MAPPING_URL, timeout=45, retries=2).decode("utf-8", errors="replace")
    except Exception as e:
        print(f"  [WARN] Could not fetch OwnerPlugins src_mapping.txt ({e}); skipping Layer 6.")
        return 0

    entries = parse_ownerplugins_mapping(mapping_txt, sat_filter=sat_filter)
    snp_to_keys = {}
    seen_missing_keys = set()
    for key, snp in entries:
        # STRICT NON-OVERWRITE: skip any key already covered by Layers 1..5 OR already on disk!
        if key in key_to_sha or key in existing_disk_keys or key in seen_missing_keys:
            continue
        seen_missing_keys.add(key)
        snp_to_keys.setdefault(snp, []).append(key)

    if not snp_to_keys:
        print(f"  [OK] 0 missing keys out of {len(entries):,} mapped entries — already 100% covered!")
        return 0

    # Prioritize SNPs that fill the most missing keys, capped at max_gaps unique logo fetches
    ranked_snps = sorted(snp_to_keys.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:max_gaps]
    print(f"  [OK] Found {len(seen_missing_keys):,} missing SRP keys ({len(snp_to_keys):,} unique logos) -> fetching up to {len(ranked_snps):,}...")

    def dl_snp(item):
        snp, keys = item
        url = OWNERPLUGINS_LOGO_TMPL.format(snp=urllib.parse.quote(snp, safe=""))
        try:
            pb = http_get(url, timeout=20, retries=1)
            if not pb.startswith(b"\x89PNG"):
                return (snp, keys, None)
            return (snp, keys, pb)
        except Exception:
            return (snp, keys, None)

    filled_keys = 0
    fetched_ok = 0
    with ThreadPoolExecutor(max_workers=max_dl_workers) as pool:
        for snp, keys, pb in pool.map(dl_snp, ranked_snps):
            if not pb:
                continue
            fetched_ok += 1
            for k in keys:
                if k in key_to_sha or k in existing_disk_keys:
                    continue
                if _register_png(
                    k, pb, key_to_sha, unique_pngs,
                    key_source=key_source, source_name="ownerplugins-gaps",
                    key_meta=key_meta, mtime=0, is_real_mtime=False, bulk_ts=0,
                    priority_only=priority_only, newest_wins_stats=newest_wins_stats,
                ):
                    filled_keys += 1

    print(f"[LAYER 6 DONE] OwnerPlugins/logos gap-filled {filled_keys:,} missing SRP keys ({fetched_ok:,} logos fetched).")
    return filled_keys


# ==============================================================================
# LAYER 7: PERSONAL `custom_srp/` OVERRIDES (HIGHEST PRIORITY — ALWAYS WINS!)
# ==============================================================================
def collect_custom_srp(custom_dir: str, key_to_sha: dict, unique_pngs: dict, key_source=None,
                       key_meta=None, priority_only: bool = False, newest_wins_stats=None):
    if not custom_dir or not os.path.isdir(custom_dir):
        return 0
    cnt = 0
    now_ts = int(time.time())
    for fn in sorted(os.listdir(custom_dir)):
        key = parse_any_srp_key(fn)
        if not key:
            continue
        fp = os.path.join(custom_dir, fn)
        try:
            with open(fp, "rb") as f:
                pb = f.read()
            mt = int(os.path.getmtime(fp))
            if _register_png(
                key, pb, key_to_sha, unique_pngs,
                key_source=key_source, source_name="custom_srp",
                key_meta=key_meta, mtime=mt, is_real_mtime=_is_valid_mtime(mt, now_ts), bulk_ts=0,
                priority_only=priority_only, newest_wins_stats=newest_wins_stats,
            ):
                cnt += 1
        except OSError:
            continue
    if cnt:
        print(f"\n[LAYER 7 DONE] Personal custom_srp/ overrides applied: {cnt:,} icons.")
    return cnt


# ==============================================================================
# SMART DELTA WRITER & OPTIONAL GIT PUSH
# ==============================================================================
def scan_existing_vpi_keys(s_dir: str) -> set:
    keys = set()
    if not os.path.isdir(s_dir):
        return keys
    with os.scandir(s_dir) as it:
        for e in it:
            if e.is_file() and e.name.endswith(".vpi"):
                keys.add(e.name[:-4])
    return keys


def write_delta_vpi(s_dir: str, key_to_sha: dict, encoded_vpi: dict):
    os.makedirs(s_dir, exist_ok=True)
    added = 0
    updated = 0
    unchanged = 0
    for key, h in sorted(key_to_sha.items()):
        vpi = encoded_vpi.get(h)
        if not vpi:
            continue
        dst = os.path.join(s_dir, f"{key}.vpi")
        if os.path.exists(dst):
            try:
                with open(dst, "rb") as f:
                    old = f.read()
                if old == vpi:
                    unchanged += 1
                    continue
                updated += 1
            except OSError:
                updated += 1
        else:
            added += 1
        with open(dst, "wb") as f:
            f.write(vpi)
    return added, updated, unchanged


def mirror_custom_srp_to_repo(custom_dir: str, repo_dir: str) -> int:
    """Mirror local custom_srp/ PNGs into <repo_dir>/custom_srp/ so GitHub Actions preserves them."""
    if not custom_dir or not os.path.isdir(custom_dir):
        return 0
    src_abs = os.path.abspath(custom_dir)
    dst_abs = os.path.abspath(os.path.join(repo_dir, "custom_srp"))
    if src_abs == dst_abs:
        return 0
    os.makedirs(dst_abs, exist_ok=True)
    src_files = {}
    for fn in sorted(os.listdir(src_abs)):
        if parse_any_srp_key(fn):
            fp = os.path.join(src_abs, fn)
            if os.path.isfile(fp):
                src_files[fn] = fp
    changed = 0
    for fn, src_fp in src_files.items():
        dst_fp = os.path.join(dst_abs, fn)
        need_copy = True
        if os.path.isfile(dst_fp):
            try:
                with open(src_fp, "rb") as f1, open(dst_fp, "rb") as f2:
                    if f1.read() == f2.read():
                        need_copy = False
            except OSError:
                pass
        if need_copy:
            shutil.copy2(src_fp, dst_fp)
            changed += 1
    # Remove any PNG deleted from local custom_srp/ so cloud matches local exactly
    for fn in os.listdir(dst_abs):
        if parse_any_srp_key(fn) and fn not in src_files:
            try:
                os.remove(os.path.join(dst_abs, fn))
                changed += 1
            except OSError:
                pass
    if changed:
        print(f"[SYNC] Mirrored custom_srp/ -> repo ({len(src_files)} PNGs tracked, {changed} changed).")
    return changed


def git_commit_and_push(repo_dir: str, added: int, updated: int, tag_info: str, custom_dir: str = ""):
    if custom_dir:
        mirror_custom_srp_to_repo(custom_dir, repo_dir)
    # Keep repo copy of sync_hd_picons_auto.py in sync when running locally
    local_script = os.path.abspath(__file__)
    repo_script = os.path.abspath(os.path.join(repo_dir, "scripts", "sync_hd_picons_auto.py"))
    if local_script != repo_script and os.path.isdir(os.path.dirname(repo_script)):
        try:
            with open(local_script, "rb") as f1:
                src_b = f1.read()
            dst_b = open(repo_script, "rb").read() if os.path.isfile(repo_script) else b""
            if src_b != dst_b:
                shutil.copy2(local_script, repo_script)
        except OSError:
            pass
    add_paths = [".nojekyll", "s/"]
    has_meta_changes = False
    for extra_rel in ("custom_srp", "scripts/sync_hd_picons_auto.py", ".github/workflows/auto_sync_picons.yml"):
        if os.path.exists(os.path.join(repo_dir, *extra_rel.split("/"))):
            add_paths.append(extra_rel)
            st = subprocess.run(["git", "status", "--porcelain", extra_rel],
                                cwd=repo_dir, capture_output=True, text=True)
            if st.stdout.strip():
                has_meta_changes = True
    if added == 0 and updated == 0 and not has_meta_changes:
        print("\n[GIT] Already 100% up to date — nothing to push!")
        return
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    msg = f"Auto-sync HD s/ picons ({today}): +{added} new, {updated} updated"
    if tag_info:
        msg += f" [{tag_info}]"
    cmds = [
        ["git", "config", "http.postBuffer", "524288000"],
        ["git", "add", "-A"] + add_paths,
        ["git", "commit", "-q", "-m", msg],
        ["git", "fetch", "origin", "main", "--depth=10"],
        ["git", "rebase", "origin/main"],
        ["git", "push", "origin", "main"],
    ]
    for cmd in cmds:
        print(f"[GIT] Running: {' '.join(cmd)}")
        res = subprocess.run(cmd, cwd=repo_dir)
        if res.returncode != 0:
            if cmd[1] == "commit":
                print("[GIT] Nothing staged to commit.")
                return
            if cmd[1] in ("fetch", "rebase"):
                print(f"[GIT] Non-fatal {cmd[1]} warning (continuing to push)...")
                continue
            raise RuntimeError(f"Git command failed: {' '.join(cmd)}")
    print("[GIT] Push complete! GitHub Pages will deploy the updated icons within ~60s.")


def main():
    t0 = time.time()
    ap = argparse.ArgumentParser(description="7-Layer HD (148x126) true-alpha s/ picon super-aggregator for VEVA 4K")
    ap.add_argument("--out-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "output_hd"),
                    help="Repo root directory containing s/ and .nojekyll")
    ap.add_argument("--custom-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "custom_srp"),
                    help="Optional personal custom SRP PNG override directory")
    ap.add_argument("--sats", default="ALL",
                    help="Comma-separated orbital positions (e.g. '7.0W,26.0E,13.0E,19.2E') or ALL")
    ap.add_argument("--skip-nilesat", action="store_true", help="Skip Layer 1 (tar1971/picon-nilesat)")
    ap.add_argument("--skip-dreambox", action="store_true", help="Skip Layer 2 (dreamboxone/online-picons)")
    ap.add_argument("--skip-movistar", action="store_true", help="Skip Layer 3 (jungla-team Movistar+)")
    ap.add_argument("--skip-chocho", action="store_true", help="Skip Layer 4 (Chocholousek picon.cz)")
    ap.add_argument("--skip-picons", action="store_true", help="Skip Layer 5 (official picons/picons GitHub)")
    ap.add_argument("--skip-owner", action="store_true", help="Skip Layer 6 (OwnerPlugins/logos gap-filler)")
    ap.add_argument("--max-owner-gaps", type=int, default=1500,
                    help="Max unique missing logos to fetch from OwnerPlugins/logos per run (default 1500)")
    ap.add_argument("--colors", type=int, default=DEFAULT_COLORS, help="Max palette colors (default 63)")
    ap.add_argument("--workers", type=int, default=0, help="CPU worker processes (0 = auto)")
    ap.add_argument("--priority-only", action="store_true",
                    help="Disable Smart Newest-Wins (mtime) conflict resolution and use static layer priority only")
    ap.add_argument("--git-push", action="store_true", help="Automatically git add/commit/push changes to origin main")
    args = ap.parse_args()

    out_dir = os.path.abspath(args.out_dir)
    s_dir   = os.path.join(out_dir, "s")
    os.makedirs(s_dir, exist_ok=True)
    nojekyll = os.path.join(out_dir, ".nojekyll")
    if not os.path.exists(nojekyll):
        open(nojekyll, "wb").close()

    sat_filter = None
    if args.sats.strip().upper() != "ALL":
        sat_filter = set()
        for raw_s in args.sats.split(","):
            raw_s = raw_s.strip()
            if not raw_s:
                continue
            sat_filter.add(normalize_sat_code(raw_s) or raw_s.upper())

    existing_disk_keys = scan_existing_vpi_keys(s_dir)
    key_to_sha  = {}
    unique_pngs = {}
    key_source  = {}
    key_meta    = {}
    newest_wins_stats = {
        "blocked_older_higher_prio": 0,
        "overrode_older_higher_prio": 0,
    }
    layer_raw   = {
        "tar1971": 0,
        "dreamboxone": 0,
        "jungla-team": 0,
        "chocholousek": 0,
        "picons/picons": 0,
        "ownerplugins-gaps": 0,
        "custom_srp": 0,
    }

    # Layer 1: tar1971/picon-nilesat (MENA / Nilesat 7W)
    if not args.skip_nilesat:
        layer_raw["tar1971"] = collect_tar1971_nilesat(
            key_to_sha, unique_pngs, key_source=key_source,
            key_meta=key_meta, priority_only=args.priority_only, newest_wins_stats=newest_wins_stats,
        )

    # Layer 2: dreamboxone/online-picons (40 orbital satellites .tar.gz)
    if not args.skip_dreambox:
        layer_raw["dreamboxone"] = collect_dreamboxone(
            key_to_sha, unique_pngs, sat_filter=sat_filter, key_source=key_source,
            key_meta=key_meta, priority_only=args.priority_only, newest_wins_stats=newest_wins_stats,
        )

    # Layer 3: jungla-team/Picon-enigma2-Movistar (Astra 19.2E Movistar+ transparent)
    if not args.skip_movistar:
        layer_raw["jungla-team"] = collect_jungla_movistar(
            key_to_sha, unique_pngs, key_source=key_source,
            key_meta=key_meta, priority_only=args.priority_only, newest_wins_stats=newest_wins_stats,
        )

    # Layer 4: ChocholousekPicons (picon.cz 46+ orbital satellites 220x132 transparent)
    if not args.skip_chocho:
        layer_raw["chocholousek"] = collect_chocholousek(
            key_to_sha, unique_pngs, sat_filter=sat_filter, key_source=key_source,
            key_meta=key_meta, priority_only=args.priority_only, newest_wins_stats=newest_wins_stats,
        )

    # Layer 5: Official picons/picons latest GitHub release (freshest global upstream)
    tag_info = None
    if not args.skip_picons:
        layer_raw["picons/picons"], tag_info = collect_picons_github(
            key_to_sha, unique_pngs, key_source=key_source,
            key_meta=key_meta, priority_only=args.priority_only, newest_wins_stats=newest_wins_stats,
        )

    # Layer 6: OwnerPlugins/logos smart gap-filler (strictly missing keys ONLY!)
    if not args.skip_owner:
        layer_raw["ownerplugins-gaps"] = collect_ownerplugins_gaps(
            key_to_sha, unique_pngs, existing_disk_keys,
            max_gaps=args.max_owner_gaps, sat_filter=sat_filter, key_source=key_source,
            key_meta=key_meta, priority_only=args.priority_only, newest_wins_stats=newest_wins_stats,
        )

    # Layer 7: Personal custom_srp/ overrides (highest priority — ALWAYS wins!)
    layer_raw["custom_srp"] = collect_custom_srp(
        args.custom_dir, key_to_sha, unique_pngs, key_source=key_source,
        key_meta=key_meta, priority_only=args.priority_only, newest_wins_stats=newest_wins_stats,
    )

    # Keep only unique PNGs actually referenced by final merged keys
    referenced = set(key_to_sha.values())
    active_pngs = {h: unique_pngs[h] for h in referenced}
    print(f"\n[ENCODE] Merged {len(key_to_sha):,} SRP channel keys -> {len(active_pngs):,} unique PNGs to encode ({HD_W}x{HD_H} VPI1)...")

    n_workers = args.workers or max(1, min(os.cpu_count() or 4, 12))
    encoded_vpi = batch_encode_unique_pngs(active_pngs, max_colors=args.colors, workers=n_workers)

    added, updated, unchanged = write_delta_vpi(s_dir, key_to_sha, encoded_vpi)

    # Compute per-source final wins & final s/ inventory stats
    win_counts = {k: 0 for k in layer_raw}
    for src in key_source.values():
        win_counts[src] = win_counts.get(src, 0) + 1

    tot_files = 0
    tot_bytes = 0
    max_b = 0
    with os.scandir(s_dir) as it:
        for e in it:
            if e.is_file() and e.name.endswith(".vpi"):
                tot_files += 1
                sz = e.stat().st_size
                tot_bytes += sz
                if sz > max_b:
                    max_b = sz

    dt = time.time() - t0
    nw_wins = newest_wins_stats["blocked_older_higher_prio"] + newest_wins_stats["overrode_older_higher_prio"]
    print("\n================ VEVA 4K HD s/ 7-LAYER AUTO-SYNC SUMMARY ================")
    print(f"  {'Source Layer':<22s} | {'Parsed Maps':>12s} | {'Final Wins':>12s}")
    print(f"  {'-'*22}-+-{'-'*12}-+-{'-'*12}")
    for name in ("tar1971", "dreamboxone", "jungla-team", "chocholousek", "picons/picons", "ownerplugins-gaps", "custom_srp"):
        print(f"  {name:<22s} | {layer_raw[name]:>12,d} | {win_counts[name]:>12,d}")
    print(f"  {'-'*52}")
    print(f"  Newest-Wins wins   : {nw_wins:,} (newer lower-layer logos protected/promoted over older higher-layer)")
    print(f"  New icons added    : +{added:,}")
    print(f"  Existing updated   : {updated:,}")
    print(f"  Unchanged skipped  : {unchanged:,}")
    print(f"  Total s/ inventory : {tot_files:,} files | {tot_bytes/(1024*1024):.2f} MB | max={max_b:,} B (<=14,000 B)")
    print(f"  Elapsed            : {dt:.1f}s")
    print("=========================================================================")

    if args.git_push:
        git_commit_and_push(out_dir, added, updated, tag_info or "", custom_dir=args.custom_dir)


if __name__ == "__main__":
    main()
