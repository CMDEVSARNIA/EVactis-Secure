# Setup guide sources

| File | Purpose |
|---|---|
| `guide.html`, `cover.html`, `guide.css` | Guide content and Evactis styles (same tokens as the Station UI) |
| `img/` | Mark (SVG) and Station screenshots |
| `tools/demo_station.py`, `tools/screens.js` | Re-capture screenshots from the real UI with demo drive data (touches no drives) |
| `build.sh` | Two-pass PDF build: cover + body, contents page numbers filled from the first pass |

Brand assets: when the official Evactis logo and typefaces are delivered, replace `img/evactis-mark.svg` (also inlined in `cover.html`) and the font variables in `guide.css`, then run `./build.sh`.
