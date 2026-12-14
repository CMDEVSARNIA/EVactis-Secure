# EVACTIS brand assets (shared by Station, Unlocker and documentation)

| File | Use |
|---|---|
| `evactis-logo-on-dark.svg` / `-on-light.svg` | Full logo: doorway-E mark + VACTIS wordmark (green I) |
| `evactis-mark-on-dark.svg` / `-on-light.svg` | Mark only, for icons and small sizes |
| `tokens.css` | Colours and Poppins `@font-face` |
| `fonts/` | Poppins Regular/Medium/SemiBold/ExtraBold, SIL Open Font License (`OFL.txt`): bundled so the offline Station needs no web fonts |

**Sources.**
- Logo geometry, the "Safe plans. Clear paths." tagline and the navy-panel-with-green-sill motif: the *EVACTIS Email Signatures* artifact.
- Colour values: the EVACTIS phone launcher `colors.xml`. That file notes the palette was sampled from evactis.ca and checked against the logo file (navy `#0A2D5A`, green `#71B044` measured).
- The logo here is **redrawn** from that artwork, not the master logo file. Replace the SVGs when the master artwork is available; the apps and the guide pick them up from here.

| Token | Hex | Role |
|---|---|---|
| Navy | `#0A2F5B` | Header bands, text, primary buttons |
| Navy deep | `#061D3A` | Gradient end on navy |
| Green light | `#71B143` | The sill, arrow, wordmark I |
| Green | `#5D9518` | Brand green |
| Green deep | `#4C7B15` | Green text on light backgrounds |
| Tint | `#F1F7E9` | Light page ground |
| Line | `#D6E3C6` | Hairlines |
| Muted | `#4D6079` | Secondary text |

Product-specific additions (not brand colours): amber `#A86A12` for "unlocked", red `#962A2A` for destructive actions.
