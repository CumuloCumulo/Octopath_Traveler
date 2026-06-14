# -*- coding: utf-8 -*-
"""
Octopath Traveler asset viewer — local HTTP server.

Serves three read-only roots (art / audio / video) with:
  - directory browsing API (lazy, per folder)
  - on-demand TGA -> PNG conversion (Pillow) with thumbnail + full cache
  - raw byte serving with HTTP Range support (audio/video seeking)
  - filename search

Run:  python server.py
Open: http://localhost:8000
"""
import html
import hashlib
import io
import json
import os
import re
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

HOST, PORT = "127.0.0.1", 8000

ROOTS = {
    "art":   r"D:/Projects/歧路旅人/export/umodel",
    "audio": r"D:/Projects/歧路旅人/export/audio",
    "video": r"D:/Projects/歧路旅人/export/video",
}
BASE = Path(__file__).resolve().parent
CACHE = BASE / ".cache"
CACHE_THUMB = CACHE / "thumb"
CACHE_FULL = CACHE / "full"
for c in (CACHE_THUMB, CACHE_FULL):
    c.mkdir(parents=True, exist_ok=True)

IMG_EXTS = {".tga", ".png", ".jpg", ".jpeg", ".bmp", ".psd", ".gif"}
THUMB_MAX = 256          # thumbnail max dimension
FULL_MAX = 2048          # cap full-size preview dimension

_img_lock = threading.Lock()


def safe_join(root_key: str, rel: str) -> Path:
    """Resolve rel under the chosen root, refusing traversal outside it."""
    root = Path(ROOTS[root_key]).resolve()
    target = (root / rel).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise ValueError("path outside root")
    return target


def list_dir(root_key: str, rel: str):
    """Return (folders, files, counts) for a directory. files = [{n,s,t}]."""
    p = safe_join(root_key, rel)
    if not p.is_dir():
        return None
    folders, files, counts = [], [], {}
    try:
        entries = sorted(os.scandir(p), key=lambda e: (not e.is_dir(), e.name.lower()))
    except OSError:
        return {"folders": [], "files": [], "counts": {}}
    for e in entries:
        name = e.name
        if e.is_dir():
            folders.append(name)
        else:
            st = e.stat()
            ext = Path(name).suffix.lower()
            counts[ext] = counts.get(ext, 0) + 1
            files.append({"n": name, "s": st.st_size, "t": ext})
    return {"folders": folders, "files": files, "counts": counts}


def search(root_key: str, rel: str, query: str, limit=500):
    """Case-insensitive filename search under a path."""
    p = safe_join(root_key, rel)
    if not p.is_dir():
        return []
    q = query.lower().strip()
    out = []
    for dirpath, dirnames, filenames in os.walk(p):
        dirnames[:] = sorted(dirnames)
        for fn in sorted(filenames):
            if q in fn.lower():
                full = Path(dirpath) / fn
                relp = full.relative_to(Path(ROOTS[root_key]).resolve()).as_posix()
                out.append({"p": relp, "n": fn, "s": full.stat().st_size,
                            "t": Path(fn).suffix.lower()})
                if len(out) >= limit:
                    return out
    return out


def _cache_paths(root_key: str, rel: str):
    """Return (thumb_png, full_png) cache file paths for a source image."""
    key = f"{root_key}/{rel}"
    h = hashlib.md5(key.encode("utf-8")).hexdigest()[:16]
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", Path(rel).stem)[:80]
    name = f"{safe}_{h}.png"
    return CACHE_THUMB / name, CACHE_FULL / name


def make_thumb(root_key: str, rel: str) -> bytes:
    src = safe_join(root_key, rel)
    thumb_png, _ = _cache_paths(root_key, rel)
    if thumb_png.exists() and thumb_png.stat().st_mtime >= src.stat().st_mtime:
        return thumb_png.read_bytes()
    with _img_lock:
        if thumb_png.exists() and thumb_png.stat().st_mtime >= src.stat().st_mtime:
            return thumb_png.read_bytes()
        im = Image.open(src)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA")
        im.thumbnail((THUMB_MAX, THUMB_MAX))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        data = buf.getvalue()
        try:
            thumb_png.write_bytes(data)
        except OSError:
            pass
        return data


def make_full_png(root_key: str, rel: str) -> bytes:
    src = safe_join(root_key, rel)
    _, full_png = _cache_paths(root_key, rel)
    if full_png.exists() and full_png.stat().st_mtime >= src.stat().st_mtime:
        return full_png.read_bytes()
    with _img_lock:
        if full_png.exists() and full_png.stat().st_mtime >= src.stat().st_mtime:
            return full_png.read_bytes()
        im = Image.open(src)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA")
        if max(im.size) > FULL_MAX:
            im.thumbnail((FULL_MAX, FULL_MAX))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        data = buf.getvalue()
        try:
            full_png.write_bytes(data)
        except OSError:
            pass
        return data


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


class Handler(BaseHTTPRequestHandler):
    server_version = "OctopathViewer/1.0"

    # --- helpers ---
    def _send(self, code, body=b"", ctype="application/octet-stream",
              headers=None, cache=0):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        if cache:
            self.send_header("Cache-Control", f"public, max-age={cache}")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, obj, cache=0):
        self._send(200, json.dumps(obj).encode("utf-8"),
                   "application/json; charset=utf-8", cache=cache)

    def _err(self, code, msg):
        self._send(code, msg.encode("utf-8"), "text/plain; charset=utf-8")

    def _qs(self):
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

    # --- routing ---
    def do_GET(self):
        split = urllib.parse.urlsplit(self.path)
        path = split.path
        try:
            if path == "/" or path == "/index.html":
                return self._serve_index()
            if path == "/api/stats":
                return self._send_json(self._stats(), cache=30)
            if path == "/api/browse":
                return self._api_browse()
            if path == "/api/search":
                return self._api_search()
            if path == "/api/thumb":
                return self._api_image(thumb=True)
            if path == "/api/img":
                return self._api_image(thumb=False)
            if path == "/api/file":
                return self._api_file()
            # static fallback from BASE
            fp = (BASE / path.lstrip("/")).resolve()
            try:
                fp.relative_to(BASE)
            except ValueError:
                return self._err(403, "forbidden")
            if fp.is_file():
                return self._serve_static(fp)
            return self._err(404, "not found")
        except FileNotFoundError:
            return self._err(404, "not found")
        except ValueError as e:
            return self._err(400, f"bad request: {e}")
        except Exception as e:
            sys.stderr.write(f"ERROR {self.path}: {e}\n")
            return self._err(500, f"server error: {e}")

    def do_HEAD(self):
        self.do_GET()

    # --- index / static ---
    def _serve_index(self):
        fp = BASE / "index.html"
        if fp.exists():
            return self._serve_static(fp)
        self._err(404, "index.html missing")

    def _serve_static(self, fp: Path):
        ctype = "application/octet-stream"
        ext = fp.suffix.lower()
        ctypes = {".html": "text/html; charset=utf-8", ".js": "application/javascript",
                  ".css": "text/css; charset=utf-8", ".png": "image/png",
                  ".svg": "image/svg+xml", ".ico": "image/x-icon"}
        ctype = ctypes.get(ext, ctype)
        data = fp.read_bytes()
        self._send(200, data, ctype, cache=3600)

    # --- API: browse ---
    def _api_browse(self):
        q = self._qs()
        root = q.get("root", [""])[0]
        rel = q.get("p", [""])[0]
        if root not in ROOTS:
            return self._err(400, "bad root")
        res = list_dir(root, rel)
        if res is None:
            return self._err(404, "not a directory")
        self._send_json(res, cache=5)

    # --- API: search ---
    def _api_search(self):
        q = self._qs()
        root = q.get("root", [""])[0]
        rel = q.get("p", [""])[0]
        query = q.get("q", [""])[0]
        if root not in ROOTS or not query:
            return self._err(400, "need root and q")
        self._send_json({"results": search(root, rel, query)}, cache=10)

    # --- API: image (thumb or full png) ---
    def _api_image(self, thumb: bool):
        q = self._qs()
        root = q.get("root", [""])[0]
        rel = q.get("p", [""])[0]
        if root not in ROOTS:
            return self._err(400, "bad root")
        src = safe_join(root, rel)
        if not src.is_file():
            return self._err(404, "no such file")
        ext = src.suffix.lower()
        if ext not in IMG_EXTS:
            return self._err(415, "not an image")
        try:
            data = make_thumb(root, rel) if thumb else make_full_png(root, rel)
        except Exception as e:
            return self._err(500, f"image convert failed: {e}")
        self._send(200, data, "image/png",
                   {"Cache-Control": "public, max-age=86400"})

    # --- API: raw file with Range support ---
    def _api_file(self):
        q = self._qs()
        root = q.get("root", [""])[0]
        rel = q.get("p", [""])[0]
        if root not in ROOTS:
            return self._err(400, "bad root")
        src = safe_join(root, rel)
        if not src.is_file():
            return self._err(404, "no such file")
        size = src.stat().st_size
        ctype = {
            ".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg",
            ".mp4": "video/mp4", ".mpg": "video/mpeg", ".mpeg": "video/mpeg",
            ".webm": "video/webm", ".png": "image/png", ".jpg": "image/jpeg",
            ".tga": "image/x-tga", ".txt": "text/plain; charset=utf-8",
            ".mat": "text/plain", ".pskx": "application/octet-stream",
        }.get(src.suffix.lower(), "application/octet-stream")

        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                start_s, end_s = m.group(1), m.group(2)
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else size - 1
                if start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                end = min(end, size - 1)
                length = end - start + 1
                self.send_response(206)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                if self.command != "HEAD":
                    try:
                        with open(src, "rb") as f:
                            f.seek(start)
                            remaining = length
                            while remaining > 0:
                                chunk = f.read(min(remaining, 262144))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                remaining -= len(chunk)
                    except (ConnectionResetError, BrokenPipeError):
                        pass  # client went away (seek/cancel) — not an error
                return
        # full file
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            try:
                with open(src, "rb") as f:
                    while True:
                        chunk = f.read(262144)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except (ConnectionResetError, BrokenPipeError):
                pass  # client went away — not an error

    # --- stats ---
    def _stats(self):
        out = {}
        for key, path in ROOTS.items():
            rp = Path(path)
            filecount = 0
            totalsize = 0
            for dp, dn, fn in os.walk(rp):
                filecount += len(fn)
                for f in fn:
                    try:
                        totalsize += (Path(dp) / f).stat().st_size
                    except OSError:
                        pass
            out[key] = {"path": path, "files": filecount,
                        "size": human_size(totalsize)}
        return out

    # quiet logging
    def log_message(self, fmt, *args):
        pass


def open_browser():
    import webbrowser
    webbrowser.open(f"http://{HOST}:{PORT}/")


def main():
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Octopath asset viewer — http://{HOST}:{PORT}/")
    print(f"  art  : {ROOTS['art']}")
    print(f"  audio: {ROOTS['audio']}")
    print(f"  video: {ROOTS['video']}")
    print("  Ctrl+C to stop.")
    threading.Timer(0.6, open_browser).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye.")
        srv.shutdown()


if __name__ == "__main__":
    main()
