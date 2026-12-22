import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const HERO_VIEWPORTS = [
  { name: "360", width: 360, height: 800 },
  { name: "768", width: 768, height: 1024 },
  { name: "1280", width: 1280, height: 800 },
] as const;

for (const mode of ["light", "dark"] as const) {
  for (const vp of HERO_VIEWPORTS) {
    test(`landing hero screenshot (${mode}, ${vp.name}px)`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.addInitScript((themeMode) => {
        window.localStorage.setItem("mesh-theme", themeMode);
      }, mode);
      await page.goto("/");
      await page.waitForLoadState("networkidle");
      await page.waitForTimeout(vp.width < 600 ? 400 : 1400);

      await expect(page.getByRole("link", { name: "Check a paper" }).first()).toBeVisible();
      await page.screenshot({
        path: testInfo.outputPath(`hero-${mode}-${vp.name}.png`),
        fullPage: false,
      });
    });
  }
}

test("landing hero toggles theme and opens verdict definitions view", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => {
    window.localStorage.setItem("mesh-theme", "light");
  });
  await page.goto("/");
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(800);

  await page.getByRole("button", { name: /Switch to dark theme/i }).click();
  await page.waitForTimeout(950);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  // Use keyboard activation (focus + Enter) so software-WebGL homography micro-tilt never interferes with click stability.
  const howBtn = page.getByRole("button", { name: /How verdicts work/i });
  await howBtn.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: /Four verdicts, in plain terms\./i })).toBeVisible();
  await page.waitForTimeout(900);
  await page.screenshot({ path: testInfo.outputPath("hero-definitions-dark-1280.png") });

  await page.getByRole("button", { name: /Back/i }).click();
  await expect(page.getByRole("button", { name: /How verdicts work/i })).toBeVisible();
});

test("hero bundle does not load on /check or /jobs", async ({ page }) => {
  const loadedUrls: string[] = [];
  page.on("response", (res) => {
    loadedUrls.push(res.url());
  });

  await page.goto("/check");
  await page.waitForLoadState("networkidle");
  await expect(page.getByRole("heading", { name: "Check a paper" })).toBeVisible();

  await page.goto("/jobs");
  await page.waitForLoadState("networkidle");
  await expect(page.getByRole("heading", { name: "Verification history" })).toBeVisible();

  const heroOrThree = loadedUrls.filter(
    (u) => /MeshHero|three|glassScene|inter-latin/i.test(u) && /\.js|\.css|\.woff2/i.test(u),
  );
  expect(heroOrThree).toEqual([]);
});

for (const mode of ["light", "dark"] as const) {
  test(`/check passes axe WCAG 2.2 AA audit (${mode})`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.addInitScript((themeMode) => {
      window.localStorage.setItem("mesh-theme", themeMode);
    }, mode);
    await page.goto("/check");
    await page.waitForLoadState("networkidle");

    await expect(page.getByRole("heading", { name: "Check a paper" })).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`submit-${mode}-1280.png`), fullPage: true });

    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();

    expect(results.violations).toEqual([]);
  });
}

test("light hero shows teal-to-violet cursor glow and hover sheen at 1280px", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => {
    window.localStorage.setItem("mesh-theme", "light");
  });
  await page.goto("/");
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(1400);

  // Move pointer over open right shard (C/E region) so lift, iridescence sheen, and teal-to-violet tint show clearly.
  await page.mouse.move(940, 390, { steps: 10 });
  await page.waitForTimeout(650);
  await page.screenshot({ path: testInfo.outputPath("hero-light-hover-shard-1280.png") });

  // Move pointer directly over left text shard (A) to verify ink text remains crisp & readable under peak tint.
  await page.mouse.move(340, 360, { steps: 10 });
  await page.waitForTimeout(650);
  await page.screenshot({ path: testInfo.outputPath("hero-light-hover-text-1280.png") });
});

test("theme-switch circular wave runs on / and /check without FOUC on reload", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => {
    const win = window as unknown as { __svtCalls: number };
    win.__svtCalls = 0;
    const doc = document as Document & { startViewTransition?: (cb: () => void) => unknown };
    if (typeof doc.startViewTransition === "function") {
      const orig = doc.startViewTransition.bind(doc);
      doc.startViewTransition = (cb: () => void) => {
        win.__svtCalls += 1;
        return orig(cb);
      };
    }
  });

  // Hero wave
  await page.goto("/");
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(1400);
  await page.getByRole("button", { name: /Switch to dark theme/i }).click();
  await page.waitForTimeout(260);
  await page.screenshot({ path: testInfo.outputPath("theme-wave-hero-mid.png") });
  await page.waitForTimeout(600);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const heroCalls = await page.evaluate(
    () => (window as unknown as { __svtCalls: number }).__svtCalls,
  );
  expect(heroCalls).toBe(1);

  // Reload /check — inline head script must apply dark before first paint (no FOUC)
  await page.goto("/check", { waitUntil: "domcontentloaded" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.waitForLoadState("networkidle");

  // AppShell wave on /check
  await page.getByRole("button", { name: /Switch to light theme/i }).click();
  await page.waitForTimeout(260);
  await page.screenshot({ path: testInfo.outputPath("theme-wave-check-mid.png") });
  await page.waitForTimeout(600);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  const checkCalls = await page.evaluate(
    () => (window as unknown as { __svtCalls: number }).__svtCalls,
  );
  expect(checkCalls).toBe(1);
});

test("prefers-reduced-motion switches theme instantly with no wave animation", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => {
    const win = window as unknown as { __svtCalls: number };
    win.__svtCalls = 0;
    const doc = document as Document & { startViewTransition?: (cb: () => void) => unknown };
    if (typeof doc.startViewTransition === "function") {
      const orig = doc.startViewTransition.bind(doc);
      doc.startViewTransition = (cb: () => void) => {
        win.__svtCalls += 1;
        return orig(cb);
      };
    }
  });

  await page.goto("/");
  await page.waitForLoadState("networkidle");
  await page.getByRole("button", { name: /Switch to dark theme/i }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  let calls = await page.evaluate(() => (window as unknown as { __svtCalls: number }).__svtCalls);
  expect(calls).toBe(0);

  await page.goto("/check");
  await page.waitForLoadState("networkidle");
  await page.getByRole("button", { name: /Switch to light theme/i }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  calls = await page.evaluate(() => (window as unknown as { __svtCalls: number }).__svtCalls);
  expect(calls).toBe(0);
});
