# 歧路旅人 · 素材查看器 (OCTOPATH TRAVELER Asset Viewer)

A two-part toolkit for browsing extracted art/audio/video assets from OCTOPATH TRAVELER.

## 1. Online static gallery (GitHub Pages)

A curated, serverless showcase deployed from [`docs/`](./docs). Open the site to browse
character art, HD-2D backgrounds, enemy art, UI textures, the full BGM soundtrack, and
the opening movie — no setup required.

**Rebuild the gallery from source assets:**

```bash
python build.py
```

This reads the export (read-only), converts images to WebP and audio to MP3, and emits
`docs/manifest.json` + `docs/assets/`. Then commit and push.

**GitHub Pages:** Settings → Pages → Source = *Deploy from a branch* → Branch =
`main` / `/docs`.

## 2. Local full viewer (all ~63,600 files)

A Python stdlib server for browsing the *entire* export with on-the-fly TGA→PNG
conversion, directory navigation, search, and a persistent audio player.

```bash
python server.py
# opens http://127.0.0.1:8000
```

- Roots served: art (`export/umodel`), audio (`export/audio`), video (`export/video`).
- Thumbnails and full-size PNGs are cached under `.cache/` (gitignored).
- Requires Python 3 + [Pillow](https://python-pillow.org).

## Repository layout

```
server.py          # local full viewer (stdlib HTTP server)
index.html         # local viewer SPA (served by server.py)
build.py           # builds docs/ gallery from export/ (read-only on source)
docs/              # static GitHub Pages site (gallery)
  index.html       # gallery SPA
  manifest.json    # asset index
  assets/          # webp / mp3 / mp4
.gitignore
```

## Notes

- Source assets live outside this repo (local export of a legally-owned game copy).
- Asset copyright © Square Enix. This project is for personal study / showcase only.
