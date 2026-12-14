// Capture Station UI screenshots for the setup guide from demo_station.py.
const { chromium } = require("playwright");
const path = require("path");
const OUT = process.argv[2], URL = process.argv[3];
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1024, height: 600 }, deviceScaleFactor: 2 });  // 7" kiosk screen
  await p.goto(URL);
  await p.locator(".plate", { hasText: "4C531001470915" }).waitFor();
  await p.locator(".plate", { hasText: "4C531001470915" }).click();
  await p.waitForSelector(".status-line");
  await p.screenshot({ path: path.join(OUT, "station-drive.png") });
  await p.locator(".plate", { hasText: "E0D55EA574B9F4C1" }).click();
  await p.click("text=Encrypt this drive…");
  await p.fill("input[name=password]", "Granite-Harbor-Lantern-27");
  await p.fill("input[name=password_confirm]", "Granite-Harbor-Lantern-27");
  await p.fill("input[name=confirm]", "F4C1");
  // Whole drive panel, including the Erase-and-encrypt button (a viewport shot cuts it off).
  await p.setViewportSize({ width: 1024, height: 1100 });
  await p.locator("#panel").screenshot({ path: path.join(OUT, "station-encrypt.png") });
  await p.setViewportSize({ width: 1024, height: 600 });
  await p.click("form.task button[type=submit]");
  await p.waitForSelector("#sheet .meter");
  await p.waitForTimeout(900);
  await p.screenshot({ path: path.join(OUT, "station-progress.png") });
  await p.waitForSelector("text=Write down your recovery key", { timeout: 30000 });
  await p.screenshot({ path: path.join(OUT, "station-recovery-key.png") });
  await p.click("#sheet input[type=checkbox]");
  await p.click("#sheet .btn.primary");
  await p.waitForSelector("#sheet", { state: "hidden" });
  // Erase: the encrypted SanDisk drive.
  await p.locator(".plate", { hasText: "4C531001470915" }).click();
  await p.click("text=Erase: destroy the key…");
  await p.fill("form.task input[name=confirm]", "0915");
  await p.fill("form.task input[name=word]", "ERASE");
  await p.setViewportSize({ width: 1024, height: 1200 });
  await p.locator("form.task").screenshot({ path: path.join(OUT, "station-erase.png") });
  await p.setViewportSize({ width: 1024, height: 600 });
  await p.click("form.task button[type=submit]");
  await p.waitForSelector("text=The encryption key was destroyed");
  await p.locator("#sheet .sheet-body").screenshot({ path: path.join(OUT, "station-erased.png") });
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
