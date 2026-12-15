// Renders the installer's welcome (164x314) and header (150x57) images from the
// EVACTIS brand files (PNG); scripts/build-release.sh converts them to BMP.
// Usage: NODE_PATH=$(npm root -g) node make-bitmaps.js <outdir>
const { chromium } = require("playwright");
const path = require("path");
const BRAND = "file://" + path.resolve(__dirname, "../../shared/brand");
const OUT = process.argv[2];
const css = `@font-face{font-family:Poppins;src:url(${BRAND}/fonts/Poppins-Medium.ttf)}
*{margin:0;box-sizing:border-box} body{font-family:Poppins}`;
const welcome = `<style>${css} body{width:164px;height:314px;background:#0A2F5B;position:relative;overflow:hidden}
img{position:absolute;left:18px;top:34px;width:128px}
p{position:absolute;left:18px;top:86px;width:132px;color:#C9D7E8;font-size:11px;line-height:1.35}
.sill{position:absolute;left:0;bottom:0;width:164px;height:10px;background:#71B143}
.band{position:absolute;left:0;bottom:10px;width:164px;height:6px;background:#061D3A}</style>
<img src="${BRAND}/evactis-logo-on-dark.svg"><p>Unlocker<br>Safe plans. Clear paths.</p><div class="band"></div><div class="sill"></div>`;
const header = `<style>${css} body{width:150px;height:57px;background:#fff;display:flex;align-items:center;justify-content:center}
img{width:112px}</style><img src="${BRAND}/evactis-logo-on-light.svg">`;
(async () => {
  const b = await chromium.launch();
  for (const [name, html, w, h] of [["welcome", welcome, 164, 314], ["header", header, 150, 57]]) {
    const p = await b.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
    const file = path.join(OUT, name + ".html");      // file:// page, so it may load the brand files
    require("fs").writeFileSync(file, html);
    await p.goto("file://" + file, { waitUntil: "load" });
    await p.evaluate(() => document.fonts.ready);
    await p.screenshot({ path: path.join(OUT, name + ".png") });
    await p.close();
  }
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
