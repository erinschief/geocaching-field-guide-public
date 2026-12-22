# Geocache Field Guide (Public)

Public browser app, listing scraper, and automated test suite for **Geocache Field Guide**.

- **Live website:** https://erinschief.github.io/geocaching-field-guide-public/
- **Application source:** [`index.html`](index.html) (sole maintained HTML file)
- **Listing scraper:** [`gc_pull.py`](gc_pull.py) (Playwright scraper for geocaching.com listings)
- **Home screen icon & PWA manifest:** [`icons/`](icons/) and [`manifest.webmanifest`](manifest.webmanifest)
- **Performance & reliability notes:** [`PERFORMANCE-REVIEW.md`](PERFORMANCE-REVIEW.md)

> **Privacy boundary:** This repository contains application code, public assets, and synthetic tests only. Personal saves, backups, photos, notes, API keys, and `geocaching_state.json` login sessions are never stored here—keep those in your private save repository (`geocaching-field-guide-private`) or local browser storage.

## Hosting (GitHub Pages)

GitHub Pages is served from `main` at `/` (root):
`Settings → Pages → Deploy from a branch → main → /(root)`.

Browser storage (`localStorage` + IndexedDB) lives on your device under the `erinschief.github.io` origin and persists across normal page reloads and app updates.

## On-Demand Private GitHub Save Sync

To sync saves between your laptop and phone without exposing any credentials in this public repository:

1. Use your private repository (`erinschief/geocaching-field-guide-private`).
2. Create a **fine-grained Personal Access Token** on GitHub scoped to **only** that private repository with **Contents: Read and write**.
3. Open the live site → **Sync (⇄)** → **Private GitHub save sync (on-demand)**, enter `erinschief/geocaching-field-guide-private`, branch `main`, save file path (e.g. `geocache-field-save.json`), and your token, then tap **Save connection**.
4. Use **Pull from GitHub** and **Push to GitHub** whenever you want to sync. Nothing runs automatically, your token stays only in that browser's local storage (never exported or pushed), and pushes refuse to overwrite if the remote file changed since your last pull.

## Listing Scraper (`gc_pull.py`)

`gc_pull.py` uses Playwright to pull geocaching.com listings into `geocache-field-save` v3 JSON with the same schema and processing guide embedded in `index.html`.

- Your geocaching.com login session is saved locally to `geocaching_state.json` (git-ignored) and is never committed.
- Run `python3 gc_pull.py --signin` to create/refresh your local session, then `python3 gc_pull.py GC12345 ...` to pull caches.

## Tests

Run the full synthetic test suite (requires Playwright, Chromium, and Pillow; `CHROMIUM_PATH` defaults to `/usr/bin/chromium`):

```bash
for test in tests/test_*.py; do python3 "$test" || exit 1; done
```

Tests cover map planning, double-tap zoom and constant-size waypoint icons, image viewer gestures and persisted rotation, home screen icon/manifest, per-input calculator operations (`calc:`/`ops`), unified v3 stages/questions and lossless v2→v3 migration, prompt/schema sync between `index.html` and `gc_pull.py`, on-demand GitHub sync (mocked API), Metro alignment/photos, stage completion, and general reliability.
