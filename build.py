# -*- coding: utf-8 -*-
"""
Build a static gallery site (docs/) from the exported Octopath assets.

Reads (READ-ONLY) from the source export and writes a static, serverless
site under ./docs :
  docs/index.html         (gallery SPA — written separately)
  docs/manifest.json      (asset index, emitted here)
  docs/assets/thumb/**    (320px WebP thumbnails)
  docs/assets/img/**      (1280px WebP full views)
  docs/assets/audio/**    (128 kbps MP3)
  docs/assets/video/**    (H.264 MP4, downscaled)

Idempotent: skips outputs newer than their source. Safe to re-run.
Run:  python build.py
"""
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date
from pathlib import Path

from PIL import Image

# ---------------------------------------------------------------- config
SRC      = Path(r"D:/Projects/歧路旅人/export")
FFMPEG   = Path(r"D:/Projects/歧路旅人/tools/ffmpeg.exe")
OUT      = Path(__file__).resolve().parent / "docs"
A_IMG    = OUT / "assets" / "img"
A_THUMB  = OUT / "assets" / "thumb"
A_AUDIO  = OUT / "assets" / "audio"
A_VIDEO  = OUT / "assets" / "video"

THUMB_MAX, FULL_MAX = 320, 1280
THUMB_Q, FULL_Q     = 72, 82
AUDIO_KBITS         = 128
IMG_EXTS = {".tga", ".png", ".jpg", ".jpeg", ".bmp"}

# Each section: id, display name, the source root, and subdirs under that root
# to scan recursively for images. relpath (output key) is taken from root.
GAME = SRC / "umodel" / "Game"
SECTIONS = [
    {"id": "characters", "name": "角色立绘 Character",
     "root": GAME / "Character",
     "scan": ["Resource/PCSelect"] +
            [f"Resource/{d.name}" for d in sorted((GAME/"Character"/"Resource").iterdir())
             if d.is_dir() and d.name.startswith("Ply")]},
    {"id": "backgrounds", "name": "场景背景 Background",
     "root": GAME / "Map", "scan": ["."]},
    {"id": "enemies", "name": "敌人 Enemy",
     "root": GAME / "Enemy", "scan": ["Resource/Textures"]},
    {"id": "ui", "name": "界面 UI",
     "root": GAME / "UI",
     "scan": ["MainMenu", "Battle", "Loading", "Title", "Common", "Shop", "SaveLoad", "PartyChat"]},
]
BGM_SRC = SRC / "audio" / "CueSheet_BGM"
VID_SRC = SRC / "video" / "movie01_op.mp4"


# ---------------------------------------------------------------- helpers
def log(*a): print(*a, flush=True)
def newer(out: Path, src: Path) -> bool:
    return out.exists() and out.stat().st_mtime >= src.stat().st_mtime


def collect_images():
    """Return list of (section_id, src_path, relpath) for all images."""
    out = []
    for sec in SECTIONS:
        root = sec["root"]
        for sub in sec["scan"]:
            base = root if sub == "." else root / sub
            if not base.exists():
                continue
            for dp, _, files in os.walk(base):
                for fn in files:
                    if Path(fn).suffix.lower() in IMG_EXTS:
                        full = Path(dp) / fn
                        rel = full.relative_to(root).with_suffix("").as_posix()
                        out.append((sec["id"], full, rel))
    return out


def convert_one(task):
    """Convert one image -> thumb + full webp. Returns manifest record or error."""
    sec_id, src, rel = task
    out_full = A_IMG / sec_id / (rel + ".webp")
    out_thumb = A_THUMB / sec_id / (rel + ".webp")
    rec = {"s": sec_id, "name": Path(rel).name, "rel": rel,
           "full": out_full.relative_to(OUT).as_posix(),
           "thumb": out_thumb.relative_to(OUT).as_posix()}
    try:
        need = False
        if not (newer(out_full, src) and newer(out_thumb, src)):
            need = True
        if need:
            im = Image.open(src)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA")
            rec["w"], rec["h"] = im.size
            # full
            f = im.copy()
            if max(f.size) > FULL_MAX:
                f.thumbnail((FULL_MAX, FULL_MAX))
            out_full.parent.mkdir(parents=True, exist_ok=True)
            f.save(out_full, "WEBP", quality=FULL_Q, method=6)
            # thumb
            t = im.copy()
            t.thumbnail((THUMB_MAX, THUMB_MAX))
            out_thumb.parent.mkdir(parents=True, exist_ok=True)
            t.save(out_thumb, "WEBP", quality=THUMB_Q, method=4)
        else:
            # cheap dimension read from existing file
            with Image.open(out_full) as im:
                rec["w"], rec["h"] = im.size
        rec["ok"] = True
        return rec
    except Exception as e:
        rec["ok"] = False
        rec["err"] = str(e)
        return rec


def encode_audio(src: Path) -> Path:
    out = A_AUDIO / "CueSheet_BGM" / (src.stem + ".mp3")
    out.parent.mkdir(parents=True, exist_ok=True)
    if newer(out, src):
        return out
    cmd = [str(FFMPEG), "-y", "-i", str(src),
           "-vn", "-codec:a", "libmp3lame", "-b:a", f"{AUDIO_KBITS}k",
           "-map_metadata", "-1", str(out)]
    subprocess.run(cmd, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=False)
    return out


def encode_video(src: Path):
    out = A_VIDEO / "movie01_op.mp4"
    poster = A_THUMB / "video" / "movie01_op.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    poster.parent.mkdir(parents=True, exist_ok=True)
    if not newer(out, src):
        cmd = [str(FFMPEG), "-y", "-i", str(src),
               "-vf", "scale=960:-2", "-c:v", "libx264", "-crf", "24",
               "-preset", "medium", "-c:a", "aac", "-b:a", "128k",
               "-movflags", "+faststart", str(out)]
        subprocess.run(cmd, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)
    if not poster.exists():
        cmd = [str(FFMPEG), "-y", "-i", str(out), "-vframes", "1",
               "-q:v", "3", str(poster)]
        subprocess.run(cmd, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)
    return out, poster


# ---------------------------------------------------------------- main
def main():
    for d in (OUT, A_IMG, A_THUMB, A_AUDIO, A_VIDEO):
        d.mkdir(parents=True, exist_ok=True)

    # 1) images
    imgs = collect_images()
    log(f"[img] {len(imgs)} images to convert ({THUMB_MAX}+{FULL_MAX}px WebP)")
    recs = []
    ok = fail = 0
    t0 = time.time()
    workers = min(os.cpu_count() or 8, 16)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for i, rec in enumerate(ex.map(convert_one, imgs, chunksize=8)):
            if rec.get("ok"):
                ok += 1
                recs.append(rec)
            else:
                fail += 1
                log("  FAIL", rec.get("rel"), "->", rec.get("err"))
            if (i + 1) % 500 == 0:
                log(f"  ...{i+1}/{len(imgs)} ({ok} ok)")
    log(f"[img] done in {time.time()-t0:.0f}s  ok={ok} fail={fail}")

    # 2) audio (BGM)
    log(f"[audio] encoding BGM to {AUDIO_KBITS}kbps MP3")
    wavs = sorted(BGM_SRC.glob("*.wav"))
    t0 = time.time()
    audio_recs = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        outs = list(ex.map(encode_audio, wavs))
    for src, out in zip(wavs, outs):
        audio_recs.append({"name": src.name, "src": out.relative_to(OUT).as_posix()})
    log(f"[audio] {len(audio_recs)} tracks in {time.time()-t0:.0f}s")

    # 3) video
    log("[video] re-encoding OP movie")
    vout, vposter = encode_video(VID_SRC)
    video_recs = [{"name": "开场动画 movie01_op",
                   "src": vout.relative_to(OUT).as_posix(),
                   "poster": vposter.relative_to(OUT).as_posix()}]

    # 4) manifest
    sections = []
    by_sec = {}
    for r in recs:
        by_sec.setdefault(r["s"], 0)
        by_sec[r["s"]] += 1
    sec_name = {s["id"]: s["name"] for s in SECTIONS}
    for sid in [s["id"] for s in SECTIONS]:
        sections.append({"id": sid, "name": sec_name.get(sid, sid),
                         "count": by_sec.get(sid, 0)})
    manifest = {
        "title": "歧路旅人 · 素材画廊",
        "subtitle": "OCTOPATH TRAVELER Asset Gallery",
        "generated": date.today().isoformat(),
        "note": "Curated static subset for showcase. Local full viewer: run server.py.",
        "sections": sections,
        "images": recs,
        "audio": {"bgm": audio_recs},
        "video": video_recs,
    }
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    log(f"[manifest] wrote {OUT/'manifest.json'} "
        f"({len(recs)} images, {len(audio_recs)} audio, {len(video_recs)} video)")

    # 5) total size
    total = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    log(f"[done] docs/ size = {total/1048576:.1f} MB")


if __name__ == "__main__":
    main()
