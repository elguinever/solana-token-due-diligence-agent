// Take real browser screenshots of the due-diligence agent web UI.
// Usage: node shots.mjs [--pro]
//   --pro  run the UI server with the CoinGecko Analyst key (via the
//          /tmp launcher, which fetches a surrogate; no key is stored).
// Without --pro the server runs in public (no-key) mode.
// Screenshots: screenshots/1-bonk.jpg, 2-wsol.jpg, 3-home.jpg
import { spawn } from "node:child_process";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const __dirname = dirname(fileURLToPath(import.meta.url));
const usePro = process.argv.includes("--pro");
const port = 8901;

const serverCmd = usePro
  ? { cmd: "python3", args: ["/tmp/run_server_with_key.py", "--port", String(port)], cwd: __dirname }
  : { cmd: "python3", args: ["server.py", "--port", String(port)], cwd: __dirname };

const server = spawn(serverCmd.cmd, serverCmd.args, { cwd: serverCmd.cwd, stdio: "pipe" });
server.stdout.on("data", (d) => process.stdout.write("[server] " + d));
server.stderr.on("data", (d) => process.stdout.write("[server:err] " + d));

const waitForServer = async () => {
  for (let i = 0; i < 30; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/`);
      if (res.ok) return;
    } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error("server did not start");
};

try {
  await waitForServer();
  mkdirSync(join(__dirname, "screenshots"), { recursive: true });
  const browser = await chromium.launch({ args: ["--no-sandbox"] });
  const shots = [
    { path: "/?mint=BONK", file: "1-bonk.jpg" },
    { path: "/?mint=So11111111111111111111111111111111111111112", file: "2-wsol.jpg" },
    { path: "/", file: "3-home.jpg" },
  ];
  for (const shot of shots) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    page.on("pageerror", (e) => console.log("pageerror:", String(e)));
    await page.goto(`http://127.0.0.1:${port}${shot.path}`, { waitUntil: "load" });
    await page.waitForFunction(() => window.__shotReady, null, { timeout: 180000 });
    await page.waitForTimeout(400);
    const out = join(__dirname, "screenshots", shot.file);
    await page.screenshot({ path: out, type: "jpeg", quality: 82, fullPage: true });
    console.log(shot.file, readFileSync(out).length, "bytes");
    await page.close();
  }
  await browser.close();
  console.log("done");
} finally {
  server.kill();
}
