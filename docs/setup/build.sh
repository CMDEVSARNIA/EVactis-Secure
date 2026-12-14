#!/usr/bin/env bash
# Build Evactis-Secure-Setup-Guide.pdf from cover.html + guide.html (headless Chromium).
# Two passes: the first finds the page each chapter starts on, the second fills in the
# contents page. Needs Node with Playwright, the Ubuntu fonts, poppler-utils (pdfunite, pdftotext).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

render() {   # $1 = JSON map chapter -> page ("{}" on the first pass)
  NODE_PATH="$(npm root -g)" node - "$HERE" "$TMP" "$1" <<'JS'
const { chromium } = require("playwright");
const [, , here, tmp, pages] = process.argv;
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage();
  await p.goto("file://" + here + "/cover.html");
  await p.pdf({ path: tmp + "/cover.pdf", format: "A4", printBackground: true, margin: { top: 0, bottom: 0, left: 0, right: 0 } });
  await p.goto("file://" + here + "/guide.html");
  await p.evaluate((map) => {
    for (const el of document.querySelectorAll(".toc .pg")) el.textContent = map[el.dataset.ch] || "";
  }, JSON.parse(pages));
  await p.evaluate(() => document.fonts.ready);
  await p.pdf({
    path: tmp + "/body.pdf", format: "A4", printBackground: true,
    margin: { top: "20mm", bottom: "20mm", left: "22mm", right: "22mm" },
    displayHeaderFooter: true, headerTemplate: "<span></span>",
    footerTemplate: '<div style="width:100%;margin:0 22mm;font-family:Poppins,sans-serif;font-size:8pt;color:#4a5a6c;display:flex;justify-content:space-between"><span>EVACTIS Secure setup guide, version 0.5</span><span><span class="pageNumber"></span> of <span class="totalPages"></span></span></div>',
  });
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
JS
}

render "{}"
MAP="$(python3 - "$TMP/body.pdf" "$HERE/guide.html" <<'PY'
import json, re, subprocess, sys
pdf, html = sys.argv[1], sys.argv[2]
titles = dict(re.findall(r'<h2 class="chapter[^"]*"><span class="no">(\d+)</span>([^<]+)</h2>', open(html).read()))
n = int(re.search(r"Pages:\s+(\d+)", subprocess.check_output(["pdfinfo", pdf]).decode()).group(1))
found = {}
for page in range(1, n + 1):
    text = " ".join(subprocess.check_output(["pdftotext", "-f", str(page), "-l", str(page), pdf, "-"]).decode().split())
    for ch, title in titles.items():
        if ch not in found and page > 1 and " ".join(title.split()) in text:
            found[ch] = page
missing = set(titles) - set(found)
if missing:
    sys.exit("could not locate chapters: %s" % sorted(missing))
print(json.dumps({k: str(v) for k, v in found.items()}))
PY
)"
render "$MAP"
pdfunite "$TMP/cover.pdf" "$TMP/body.pdf" "$HERE/Evactis-Secure-Setup-Guide.pdf"
echo "contents: $MAP"
pdfinfo "$HERE/Evactis-Secure-Setup-Guide.pdf" | grep -E 'Pages|Page size'
