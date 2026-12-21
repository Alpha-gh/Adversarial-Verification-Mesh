import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const HERO_VIEWPORTS = [
  { name: "360", width: 360, height: 800 },
  { name: "768", width: 768, height: 1024 },
  { name: "1280", width: 1280, height: 800 },
] as const;

for (const mode of ["light", "dark"] as const) {
  for (const vp of HERO_VIEWPORTS) {
    test(`landing hero screenshot (${mode}, ${vp.name}px)`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.addInitScript((themeMode) => {
        window.localStorage.setItem("mesh-theme", themeMode);
      }, mode);
      await page.goto("/");
      await page.waitForLoadState("networkidle");
      await page.waitForTimeout(vp.width < 600 ? 400 : 1400);

      await expect(page.getByRole("link", { name: "Check a paper" }).first()).toBeVisible();
      await page.screenshot({
        path: `test-results/hero-${mode}-${vp.name}.png`,
        fullPage: false,
      });
    });
  }
}

test("landing hero toggles theme and opens verdict definitions view", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => {
    window.localStorage.setItem("mesh-theme", "light");
  });
  await page.goto("/");
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(800);

  await page.getByRole("button", { name: /Switch to dark theme/i }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  await page.getByRole("button", { name: /How verdicts work/i }).click();
  await expect(page.getByRole("heading", { name: /Four verdicts, in plain terms\./i })).toBeVisible();
  await page.waitForTimeout(750);
  await page.screenshot({ path: "test-results/hero-definitions-dark-1280.png" });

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
  test(`/check passes axe WCAG 2.2 AA audit (${mode})`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.addInitScript((themeMode) => {
      window.localStorage.setItem("mesh-theme", themeMode);
    }, mode);
    await page.goto("/check");
    await page.waitForLoadState("networkidle");

    await expect(page.getByRole("heading", { name: "Check a paper" })).toBeVisible();
    await page.screenshot({ path: `test-results/submit-${mode}-1280.png`, fullPage: true });

    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();

    expect(results.violations).toEqual([]);
  });
}
