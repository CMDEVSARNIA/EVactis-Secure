// Kiosk end-to-end flow in headless Chromium against the real helper + API.
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const SHOTS = process.env.SHOTS;
const LOOP = process.env.LOOP;
const PW1 = "Correct-Horse-Battery-42";
const PW2 = "Brand-New-Passw0rd-after-recovery";
const LONG = 15 * 60 * 1000;

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 760 }, deviceScaleFactor: 1 });
  const problems = [];
  page.on("console", (m) => {
    if (m.type() !== "error") return;
    // The browser logs every non-2xx fetch. The test provokes some API 4xx on purpose
    // (weak password) and asserts the UI's handling of them. Script errors and CSP
    // violations ("Refused to ...") still fail the run.
    if (m.text().startsWith("Failed to load resource") && (m.location().url || "").includes("/api/")) return;
    problems.push("console: " + m.text());
  });
  page.on("pageerror", (e) => problems.push("pageerror: " + e.message));
  const shot = (n) => page.screenshot({ path: path.join(SHOTS, n + ".png") });
  const step = (t) => console.log("STEP " + t);
  const closeSheet = async () => { await page.click("#sheet .btn.primary"); await page.waitForSelector("#sheet", { state: "hidden" }); };

  step("signed out without the launch token");
  const stranger = await browser.newPage();
  await stranger.goto("http://127.0.0.1:8730/");
  await stranger.waitForSelector("#signed-out", { state: "visible" });
  await stranger.goto("http://127.0.0.1:8730/#launch=wrong-token-0123456789abcdef");
  await stranger.waitForSelector("#signed-out", { state: "visible" });
  await stranger.close();

  step("dashboard");
  await page.goto(process.env.OPEN_URL);           // the launcher's one-shot redirect page
  await page.waitForURL(/^http:\/\/127\.0\.0\.1:8730\//);
  await page.waitForFunction(() => location.hash === "");
  const plate = page.locator(".plate", { hasText: "no serial" }).first();
  await plate.waitFor({ timeout: 30000 });
  await shot("01-dashboard");
  await plate.click();
  await page.waitForSelector("text=Empty drive");
  await shot("02-blank-drive");

  step("encrypt");
  await page.click("text=Encrypt this drive…");
  await page.selectOption("select[name=layout]", "B");
  await page.fill("input[name=password]", PW1);
  await page.fill("input[name=password_confirm]", PW1);
  await page.fill("input[name=confirm]", "WRNG");
  await page.click("form.task button[type=submit]");
  await page.waitForSelector("text=does not match this drive's serial");   // nothing erased
  await page.fill("input[name=password]", "weakpass");
  await page.fill("input[name=password_confirm]", "weakpass");
  await page.fill("input[name=confirm]", path.basename(LOOP).slice(-4));
  await page.click("form.task button[type=submit]");
  await page.waitForSelector(".problems li");                              // policy rejects
  await shot("03-weak-password");
  await page.fill("input[name=password]", PW1);
  await page.fill("input[name=password_confirm]", PW1);
  await page.click("form.task button[type=submit]");
  await page.waitForSelector("#sheet .meter");
  await page.waitForTimeout(1500);
  await shot("04-encrypt-progress");
  await page.waitForSelector("text=Write down your recovery key", { timeout: LONG });
  const key = (await page.locator(".recovery-key span").allTextContents()).join("-");
  if (!/^([0-9A-Z]{4}-){7}[0-9A-Z]{4}$/.test(key)) throw new Error("bad recovery key format: " + key);
  await shot("05-recovery-key");
  if (!(await page.isDisabled("#sheet .btn.primary"))) throw new Error("Done enabled before acknowledgement");
  await page.check("#sheet input[type=checkbox]");
  await closeSheet();
  await page.waitForSelector(".status-line.locked");
  await shot("06-encrypted");

  step("unlock");
  await page.click("button:has-text('Unlock')");
  await page.fill("input[name=password]", PW1);
  await page.click("form.task button[type=submit]");
  await page.waitForSelector("text=Your files are open at", { timeout: LONG });
  const msg = await page.textContent("#sheet-content");
  const mount = msg.match(/open at (\S+)\./)[1];
  fs.writeFileSync(path.join(mount, "board-minutes.txt"), "Confidential minutes\n");
  await closeSheet();
  await page.waitForSelector("text=Lock it before unplugging");
  await shot("07-unlocked");
  await page.click("text=Lock drive");
  await page.waitForSelector(".status-line.locked");

  step("forgot password -> recovery key");
  await page.click("text=Forgot password");
  await page.fill("input[name=recovery_key]", key.toLowerCase().replace(/-/g, " "));
  await page.fill("input[name=new_password]", PW2);
  await page.fill("input[name=new_password_confirm]", PW2);
  await page.click("form.task button[type=submit]");   // not the "Restore access with…" heading
  await page.waitForSelector("text=Access restored", { timeout: LONG });
  await closeSheet();

  step("decrypt");
  await page.click("text=Decrypt drive permanently…");
  await page.waitForSelector("select[name=staging]");
  await page.fill("input[name=password]", PW2);
  await shot("08-decrypt-form");
  await page.click("form.task button[type=submit]");
  await page.waitForSelector("text=Files copied and checked", { timeout: LONG });
  const summary = await page.textContent("#sheet-content");
  if (!summary.includes("1 file in 0 folders")) throw new Error("unexpected staging summary: " + summary);
  await page.waitForTimeout(11000);   // one full pending-decryption poll cycle
  if (await page.isVisible("#banner")) problems.push("'interrupted' banner shown for a decryption that is in progress");
  await shot("09-decrypt-gate");
  await page.fill("#sheet input[type=password]", PW2);
  await page.fill("#sheet input.code", "DECRYPT");
  await page.click("text=Remove encryption permanently");
  await page.waitForSelector("text=Decryption finished", { timeout: LONG });
  await shot("10-decrypted");
  await closeSheet();
  // Real USB: "Not encrypted (exfat)". Loop devices here expose no partitions.
  await page.waitForSelector("text=/Not encrypted \\(exfat\\)|Not encrypted, unrecognised contents/", { timeout: 20000 });
  await shot("11-plain-drive");

  step("wipe");
  await page.click("text=Wipe every byte…");
  await page.waitForSelector("form.task input[name=word]");
  const ident = (await page.textContent("form.task .hint")).replace("Serial: ", "").trim();
  await page.fill("form.task input[name=confirm]", ident.slice(-4));
  await page.fill("form.task input[name=word]", "erase");                // wrong case: refused in the browser
  await page.click("form.task button[type=submit]");
  await page.waitForSelector("text=Type ERASE in capitals");
  await page.fill("form.task input[name=word]", "ERASE");
  await shot("12-wipe-form");
  await page.click("form.task button[type=submit]");
  await page.waitForSelector("text=Every byte was overwritten with zeros", { timeout: LONG });
  await shot("13-wiped");
  await closeSheet();
  await page.waitForSelector("text=/Empty drive/", { timeout: 20000 });

  step("history");
  await page.click("button[data-view=history]");
  await page.waitForSelector("#history-rows tr td");
  await page.waitForTimeout(2500);   // event pump writes outcomes every 2 s
  await page.click("button[data-view=history]");
  await page.waitForTimeout(500);
  if (!(await page.isVisible("#view-history")) || (await page.isVisible("#view-drives")))
    throw new Error("History view not shown (or drives view not hidden)");
  if (await page.isVisible("#banner")) problems.push("interrupted-decryption banner shown after a completed decryption");
  await shot("14-history");
  const html = await page.content();
  if (!html.includes("erase wipe")) problems.push("wipe missing from history");
  for (const secret of [PW1, PW2, key, "board-minutes"]) {
    if (html.includes(secret)) problems.push("secret visible in history page: " + secret.slice(0, 6) + "…");
  }

  await browser.close();
  if (problems.length) { console.error(problems.join("\n")); process.exit(1); }
  console.log("E2E PASSED");
})().catch((e) => { console.error("E2E FAILED: " + e.stack); process.exit(1); });
