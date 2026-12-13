// Screenshots of the window's page in its demo mode (tools/demo_server.py must be running):
//   node tools/demo_shots.mjs <playwright-core dir> <out dir> [port]
import { createRequire } from "node:module";
import path from "node:path";
const require = createRequire(import.meta.url);
const { chromium } = require(path.resolve(process.argv[2]));
const OUT = process.argv[3], PORT = process.argv[4] || "47999";
const BASE = `http://127.0.0.1:${PORT}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const browser = await chromium.launch({ channel: "msedge", headless: true });
const context = await browser.newContext({ viewport: { width: 400, height: 640 }, deviceScaleFactor: 3, colorScheme: "dark", locale: "en-US" });
const page = await context.newPage();
const access = (body) => page.request.post(BASE + "/demo/access", { data: body });
let n = 0;
const shot = async (name) => { n += 1; const file = path.join(OUT, String(n).padStart(2, "0") + "-" + name + ".png"); await page.screenshot({ path: file }); console.log(file); };
const settle = async (ms = 1800) => { await page.waitForLoadState("networkidle").catch(() => {}); await sleep(ms); };

await access({ mode: "trial", remaining: 3600 });
await page.goto(BASE + "/");
await settle(2500);
await shot("paired");

await page.fill("#q", "Eiffel Tower");
await shot("typing");
await page.press("#q", "Enter");
await page.waitForSelector("#results li", { timeout: 20000 });
await sleep(400);
await shot("results");

await page.click("#results li >> nth=0");
await settle(2500);
await shot("picked");

await page.click("#go");
await page.waitForFunction(() => document.getElementById("msg").textContent.includes("moved"), null, { timeout: 15000 });
await settle(2500);
await shot("moved");

// the saved phones: the iPhone and the Android phone; the rest of the tour runs on the Android phone
await page.click("#devrow");
await sleep(600);
await shot("phones");
await page.click("#devlist li >> nth=1");
await page.waitForFunction(() => document.getElementById("devname").textContent.includes("Android"), null, { timeout: 15000 });
await settle(1200);

// a few more places so the favorites list is not empty
for (const [q, pick] of [["Shibuya Crossing, Tokyo", 0], ["Times Square, New York", 0], ["Sydney Opera House", 0]]) {
  await page.fill("#q", q); await page.press("#q", "Enter");
  await page.waitForSelector("#results li", { timeout: 20000 }); await sleep(300);
  await page.click(`#results li >> nth=${pick}`); await settle(1500);
  await page.click("#go");
  await page.waitForFunction(() => document.getElementById("msg").textContent.includes("moved"), null, { timeout: 15000 });
  await settle(2200);
  if (q.startsWith("Shibuya")) await shot("tokyo");
}
await page.click("#star");
await sleep(600);
await shot("favorites");
await page.click("#favclose");

await page.click("#reset");
await page.waitForFunction(() => document.getElementById("msg").textContent.includes("real location"), null, { timeout: 15000 });
await settle(1200);
await shot("restored");

await access({ mode: "trial_over" });
await sleep(1500);
await shot("subscribe");
await page.fill("#key", "8E2A91C4-5B7D4F0A-C3E61D92-A4F07F2A");
await shot("key");
await page.click("#keyform button");
await sleep(1500);
await shot("licensed");

// the Locational phone app comes with the subscription: phone+ menu › Install the Locational app on the phone
await page.click("#add");
await sleep(600);
await page.hover("#getapp");
await sleep(300);
await shot("phoneapp");
await browser.close();
