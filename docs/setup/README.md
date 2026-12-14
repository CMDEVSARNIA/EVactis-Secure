# Setup guide sources

| File | Purpose |
|---|---|
| `guide.html`, `cover.html`, `guide.css` | Guide content and styles, built on the EVACTIS brand in `shared/brand` (logo, Poppins, tokens) |
| `img/` | Station screenshots |
| `tools/demo_station.py`, `tools/screens.js` | Re-capture screenshots from the real UI with demo drive data (touches no drives). `python3 tools/demo_station.py 8731`, then `node tools/screens.js img "http://127.0.0.1:8731/#launch=demo-launch-token-not-secret"` |
| `build.sh` | Two-pass PDF build: cover + body, contents page numbers filled from the first pass |

Brand: everything comes from `shared/brand` (see its README for sources). When the master logo artwork is available, replace the SVGs there, copy them into the Station's `web/brand/`, re-capture screenshots and run `./build.sh`.
