#!/usr/bin/env python3
"""
VEVA 4K V96+ Automated HD `s/` Picon Sync Engine (`sync_hd_picons_auto.py`)
Works identically BOTH locally on Windows (`sync_hd_picons.bat`) AND in the cloud
via GitHub Actions (`.github/workflows/auto_sync_picons.yml`)!

3-Layer Non-Destructive Live Sync (Strict `s/`-ONLY, 148x126 True-Alpha VPI1 <= 14 KB):
  - Base    : Keeps all existing `s/*.vpi` (Logo_20240613 foundation, 0 lost logos!)
  - Layer 1 : ChocholousekPicons (`picon.cz`) — ALL 46+ orbital satellites
              (7.0W Nilesat, 8.0W, 26.0E Badr, 13.0E Hotbird, 19.2E Astra, 4.0W, 42.0E, ...)
  - Layer 2 : Official `picons/picons` GitHub Releases latest (`srp-full 220x132 light.on.transparent`)
  - Layer 3 : Personal `custom_srp/` PNG overrides (highest priority — always wins!)
"""
import os
import re
import sys
import json
import lzma
import time
import struct
import shutil
import hashlib
import tarfile
import tempfile
import argparse
import subprocess
import urllib.request
from datetime import datetime, timezone
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from PIL import Image

# VEVA 4K V96 HD VPI1 Specifications (strictly matching firmware V96..V98!)
HD_W             = 148
HD_H             = 126
BG_RGB           = (0x15, 0x14, 0x18)  # Royal Obsidian InfoBar BG (#151418) for edge AA
MAX_HD_VPI_BYTES = 14000               # Safe headroom under V96 16,304 B HTTP RX & 16 KB slot
DEFAULT_COLORS   = 63

PICONS_RELEASES_API = "https://api.github.com/repos/picons/picons/releases/latest"
CHOCHO_PERMALINK_PRIMARY  = "https://picon.cz/download/7337/"
CHOCHO_PERMALINK_FALLBACK = "https://raw.githubusercontent.com/s3n0/e2plugins/master/ChocholousekPicons/src/id_for_permalinks(240501).log"
CHOCHO_DL_TEMPLATE        = "https://picon.cz/download/{id}/"
CHOCHO_UA                 = "Enigma2-Plugin/5.0.240624"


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
# SRP FILENAME PARSER (Enigma2 10-part + Logo_20240613 3/4-part -> sid_tsid_onid)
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


# ==============================================================================
# HTTP HELPERS & 7Z EXTRACTOR
# ==============================================================================
def http_get(url: str, headers=None, timeout: int = 45, retries: int = 2) -> bytes:
    hdrs = {"User-Agent": "VEVA4K-PiconSync/2.0"}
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
        from io import BytesIO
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
# LAYER 1: CHOCHOLOUSEK (picon.cz) — ALL 46+ ORBITAL SATELLITES
# ==============================================================================
def collect_chocholousek(key_to_sha: dict, unique_pngs: dict, sat_filter=None, max_dl_workers: int = 4):
    print("\n[LAYER 1] Fetching ChocholousekPicons (picon.cz) orbital satellite index...")
    seven_z = find_7z_binary()
    has_py7zr = False
    if not seven_z:
        try:
            import py7zr  # noqa: F401
            has_py7zr = True
        except ImportError:
            pass
    if not seven_z and not has_py7zr:
        print("  [WARN] Neither 7z nor py7zr installed — skipping Layer 1 (install `py7zr` or 7-Zip!).")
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
            print(f"  [WARN] Chocholousek index unavailable ({e2}); skipping Layer 1.")
            return 0

    packs = []
    pat = re.compile(r"^(\d+)\s+picontransparent-220x132-(\d+(?:\.\d+)?[EW])_by_chocholousek\.7z$", re.I)
    for ln in log_txt.splitlines():
        m = pat.match(ln.strip())
        if not m:
            continue
        pid, sat = m.group(1), m.group(2).upper()
        if sat_filter and sat not in sat_filter:
            continue
        packs.append((pid, sat))

    print(f"  [OK] Found {len(packs)} orbital satellite 220x132 transparent packs -> downloading...")
    added_keys = 0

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

                sat_cnt = 0
                for root, _, files in os.walk(ext_d):
                    for fn in files:
                        key = parse_any_srp_key(fn)
                        if not key:
                            continue
                        fp = os.path.join(root, fn)
                        try:
                            with open(fp, "rb") as f:
                                pb = f.read()
                            if not pb.startswith(b"\x89PNG"):
                                continue
                            h = hashlib.sha256(pb).hexdigest()
                            if h not in unique_pngs:
                                unique_pngs[h] = pb
                            key_to_sha[key] = h
                            sat_cnt += 1
                            added_keys += 1
                        except OSError:
                            continue
                shutil.rmtree(ext_d, ignore_errors=True)
                print(f"    [{idx}/{len(packs)}] {sat}: +{sat_cnt:,} SRP icons ({len(data)/1024:.0f} KB)")

    print(f"[LAYER 1 DONE] Chocholousek contributed {added_keys:,} SRP mappings.")
    return added_keys


# ==============================================================================
# LAYER 2: OFFICIAL `picons/picons` LATEST GITHUB RELEASE (.symlink.tar.xz)
# ==============================================================================
def collect_picons_github(key_to_sha: dict, unique_pngs: dict):
    print("\n[LAYER 2] Checking official `picons/picons` latest GitHub release...")
    try:
        rel = json.loads(http_get(PICONS_RELEASES_API, timeout=30).decode("utf-8"))
    except Exception as e:
        print(f"  [WARN] Could not query picons/picons releases API ({e}); skipping Layer 2.")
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
        print(f"  [WARN] Download failed ({e}); skipping Layer 2.")
        return 0, tag

    from io import BytesIO
    target_sha = {}   # normalized archive member path -> sha256
    pending_links = []  # (key, link_target_normalized)
    direct_keys = 0

    with tarfile.open(fileobj=BytesIO(tar_bytes), mode="r:xz") as tf:
        for m in tf.getmembers():
            if not m.name.lower().endswith(".png"):
                continue
            norm_name = m.name.lstrip("./")
            if m.isfile():
                fobj = tf.extractfile(m)
                if fobj is None:
                    continue
                pb = fobj.read()
                if not pb.startswith(b"\x89PNG"):
                    continue
                h = hashlib.sha256(pb).hexdigest()
                if h not in unique_pngs:
                    unique_pngs[h] = pb
                target_sha[norm_name] = h
                target_sha[os.path.basename(norm_name)] = h
                key = parse_any_srp_key(norm_name)
                if key:
                    key_to_sha[key] = h
                    direct_keys += 1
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

    link_keys = 0
    for key, resolved, bname in pending_links:
        h = target_sha.get(resolved) or target_sha.get(bname)
        if h:
            key_to_sha[key] = h
            link_keys += 1

    total = direct_keys + link_keys
    print(f"[LAYER 2 DONE] picons/picons ({tag}): {total:,} SRP mappings ({direct_keys:,} direct + {link_keys:,} symlinks).")
    return total, tag


# ==============================================================================
# LAYER 3: PERSONAL `custom_srp/` OVERRIDES (HIGHEST PRIORITY!)
# ==============================================================================
def collect_custom_srp(custom_dir: str, key_to_sha: dict, unique_pngs: dict):
    if not custom_dir or not os.path.isdir(custom_dir):
        return 0
    cnt = 0
    for fn in sorted(os.listdir(custom_dir)):
        key = parse_any_srp_key(fn)
        if not key:
            continue
        fp = os.path.join(custom_dir, fn)
        try:
            with open(fp, "rb") as f:
                pb = f.read()
            if not pb.startswith(b"\x89PNG"):
                continue
            h = hashlib.sha256(pb).hexdigest()
            if h not in unique_pngs:
                unique_pngs[h] = pb
            key_to_sha[key] = h
            cnt += 1
        except OSError:
            continue
    if cnt:
        print(f"\n[LAYER 3 DONE] Personal custom_srp/ overrides applied: {cnt:,} icons.")
    return cnt


# ==============================================================================
# SMART DELTA WRITER & OPTIONAL GIT PUSH
# ==============================================================================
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


def git_commit_and_push(repo_dir: str, added: int, updated: int, tag_info: str):
    if added == 0 and updated == 0:
        print("\n[GIT] Already 100% up to date — nothing to push!")
        return
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    msg = f"Auto-sync HD s/ picons ({today}): +{added} new, {updated} updated"
    if tag_info:
        msg += f" [{tag_info}]"
    cmds = [
        ["git", "add", ".nojekyll", "s/"],
        ["git", "commit", "-m", msg],
        ["git", "push", "origin", "main"],
    ]
    for cmd in cmds:
        print(f"[GIT] Running: {' '.join(cmd)}")
        res = subprocess.run(cmd, cwd=repo_dir)
        if res.returncode != 0:
            if cmd[1] == "commit":
                print("[GIT] Nothing staged to commit.")
                return
            raise RuntimeError(f"Git command failed: {' '.join(cmd)}")
    print("[GIT] Push complete! GitHub Pages will deploy the updated icons within ~60s.")


def main():
    t0 = time.time()
    ap = argparse.ArgumentParser(description="Auto-sync latest HD (148x126) true-alpha s/ picons for VEVA 4K")
    ap.add_argument("--out-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "output_hd"),
                    help="Repo root directory containing s/ and .nojekyll")
    ap.add_argument("--custom-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "custom_srp"),
                    help="Optional personal custom SRP PNG override directory")
    ap.add_argument("--sats", default="ALL",
                    help="Comma-separated orbital positions for Chocholousek (e.g. '7.0W,26.0E,13.0E,19.2E') or ALL")
    ap.add_argument("--skip-chocho", action="store_true", help="Skip Chocholousek (picon.cz) layer")
    ap.add_argument("--skip-picons", action="store_true", help="Skip official picons/picons GitHub layer")
    ap.add_argument("--colors", type=int, default=DEFAULT_COLORS, help="Max palette colors (default 63)")
    ap.add_argument("--workers", type=int, default=0, help="CPU worker processes (0 = auto)")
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
        sat_filter = {s.strip().upper() for s in args.sats.split(",") if s.strip()}

    key_to_sha  = {}
    unique_pngs = {}

    # Layer 1: Chocholousek (ALL 46+ orbital satellites: strong on 7.0W Nilesat, 8.0W, 26.0E Badr, etc.)
    if not args.skip_chocho:
        collect_chocholousek(key_to_sha, unique_pngs, sat_filter=sat_filter)

    # Layer 2: Official picons/picons latest release (freshest multi-sat European/MENA transparent PNGs)
    tag_info = None
    if not args.skip_picons:
        _, tag_info = collect_picons_github(key_to_sha, unique_pngs)

    # Layer 3: Personal custom_srp/ overrides (always wins!)
    collect_custom_srp(args.custom_dir, key_to_sha, unique_pngs)

    # Keep only unique PNGs actually referenced by final merged keys
    referenced = set(key_to_sha.values())
    active_pngs = {h: unique_pngs[h] for h in referenced}
    print(f"\n[ENCODE] Merged {len(key_to_sha):,} SRP channel keys -> {len(active_pngs):,} unique PNGs to encode ({HD_W}x{HD_H} VPI1)...")

    n_workers = args.workers or max(1, min(os.cpu_count() or 4, 12))
    encoded_vpi = batch_encode_unique_pngs(active_pngs, max_colors=args.colors, workers=n_workers)

    added, updated, unchanged = write_delta_vpi(s_dir, key_to_sha, encoded_vpi)

    # Compute final s/ inventory stats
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
    print("\n================ VEVA 4K HD s/ AUTO-SYNC SUMMARY ================")
    print(f"  New icons added    : +{added:,}")
    print(f"  Existing updated   : {updated:,}")
    print(f"  Unchanged skipped  : {unchanged:,}")
    print(f"  Total s/ inventory : {tot_files:,} files | {tot_bytes/(1024*1024):.2f} MB | max={max_b:,} B (<=14,000 B)")
    print(f"  Elapsed            : {dt:.1f}s")
    print("=================================================================")

    if args.git_push:
        git_commit_and_push(out_dir, added, updated, tag_info or "")


if __name__ == "__main__":
    main()
