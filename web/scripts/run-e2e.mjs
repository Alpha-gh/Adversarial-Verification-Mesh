import { spawn, spawnSync } from "node:child_process";
import process from "node:process";

const PORT = 4173;
const HOST = "127.0.0.1";
const URL = `http://${HOST}:${PORT}`;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForServer(url, timeoutMs = 30_000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) {
        return;
      }
    } catch {
      // Server not listening yet.
    }
    await sleep(250);
  }
  throw new Error(`Timed out waiting for preview server at ${url}`);
}

function killTree(child) {
  if (!child || child.exitCode !== null || !child.pid) {
    return;
  }
  if (process.platform === "win32") {
    spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], {
      stdio: "ignore",
      windowsHide: true,
    });
  } else {
    try {
      process.kill(-child.pid, "SIGTERM");
    } catch {
      child.kill("SIGTERM");
    }
  }
}

async function main() {
  const isWin = process.platform === "win32";
  const viteBin = isWin ? "node_modules\\.bin\\vite.cmd" : "node_modules/.bin/vite";
  const pwBin = isWin ? "node_modules\\.bin\\playwright.cmd" : "node_modules/.bin/playwright";

  const preview = spawn(
    viteBin,
    ["preview", "--host", HOST, "--port", String(PORT), "--strictPort"],
    {
      stdio: "ignore",
      shell: isWin,
      detached: !isWin,
      windowsHide: true,
    },
  );

  let exitCode = 1;
  try {
    await waitForServer(URL);
    const extraArgs = process.argv.slice(2);
    exitCode = await new Promise((resolve) => {
      const runner = spawn(pwBin, ["test", ...extraArgs], {
        stdio: "inherit",
        shell: isWin,
        env: { ...process.env, MESH_E2E_MANAGED: "1" },
      });
      runner.on("error", () => resolve(1));
      runner.on("exit", (code) => resolve(code ?? 1));
    });
  } finally {
    killTree(preview);
    await sleep(300);
  }

  process.exit(exitCode);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
