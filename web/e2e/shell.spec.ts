import { expect, test } from "@playwright/test";

const VIEWPORTS = [
  { name: "360", width: 360, height: 800 },
  { name: "768", width: 768, height: 1024 },
  { name: "1280", width: 1280, height: 800 },
];

for (const vp of VIEWPORTS) {
  test(`captures shell and verdict components at ${vp.name}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width: vp.width, height: vp.height });
    await page.goto("/jobs/demo-mismatch-002/results");
    await expect(page.getByText("Deterministic verdicts")).toBeVisible();
    await expect(page.getByTestId("sandbox-status")).toBeVisible();

    await page.screenshot({
      path: testInfo.outputPath(`results-light-${vp.name}.png`),
      fullPage: true,
    });

    // Dark mode capture at 1280px
    if (vp.width === 1280) {
      await page.getByRole("button", { name: /Switch to dark theme/i }).click();
      await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
      await page.waitForTimeout(100);
      await page.screenshot({
        path: testInfo.outputPath(`results-dark-${vp.name}.png`),
        fullPage: true,
      });
    }
  });
}

test("landing route renders outside AppShell and 404 works", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Paper numbers,/i })).toBeVisible();
  await expect(page.getByTestId("sandbox-status")).toHaveCount(0);

  await page.goto("/unknown-route");
  await expect(page.getByText("Page not found")).toBeVisible();
});
