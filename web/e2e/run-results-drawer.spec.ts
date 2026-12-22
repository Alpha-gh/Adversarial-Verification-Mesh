import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const VIEWPORTS = [
  { name: "360", width: 360, height: 800 },
  { name: "768", width: 768, height: 1024 },
  { name: "1280", width: 1280, height: 800 },
] as const;

test("live run replays all four verdict stories and survives reload mid-run", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });

  for (const jobId of ["demo-match-001", "demo-mismatch-002", "demo-build-003", "demo-gpu-004"]) {
    await page.goto(`/jobs/${jobId}/run`);
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("heading", { name: "Sandbox execution" })).toBeVisible();
  }

  // Verify pause & search + reload on mismatch story
  await page.goto("/jobs/demo-mismatch-002/run");
  await page.waitForLoadState("networkidle");
  await expect(page.getByTestId("global-network-none")).toHaveText(/network: none/i);

  await page.getByRole("button", { name: /Pause auto-scroll/i }).click();
  await expect(page.getByRole("button", { name: /Resume auto-scroll/i })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await page.getByLabel("Search log lines").fill("Run 1 Test acc");
  await expect(page.getByText("1 match")).toBeVisible();

  await page.reload();
  await page.waitForLoadState("networkidle");
  await expect(page.getByTestId("global-network-none")).toHaveText(/network: none/i);
  await expect(page.getByText(/eval batch/i).first()).toBeVisible();
});

test("author fix drawer validates inputs, submits overlay, and persists append-only timeline", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/jobs/demo-mismatch-002/results");
  await page.waitForLoadState("networkidle");

  await page.getByRole("button", { name: /Authors: submit a fix/i }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByText(/Earlier verdict preserved/i)).toBeVisible();

  // Trigger live validation error
  await page.getByLabel("Extra CLI flags").fill("--bad; rm -rf /");
  await expect(page.getByText(/Shell operators/i)).toBeVisible();
  await expect(page.getByRole("button", { name: /Submit fix for approval/i })).toBeDisabled();

  // Valid fix submission
  await page.getByLabel("Extra CLI flags").fill("--seed 42");
  await page.getByLabel(/Dependency pins/i).fill("timm==0.9.16");
  await page.getByRole("button", { name: /Submit fix for approval/i }).click();
  await expect(page.getByText("PENDING_APPROVAL")).toBeVisible();
  await expect(page.getByText("OVERLAY_SUBMITTED")).toBeVisible();

  await page.screenshot({ path: testInfo.outputPath("drawer-light-1280.png"), fullPage: false });

  // Reload and confirm append-only timeline + earlier verdict persisted
  await page.reload();
  await page.waitForLoadState("networkidle");
  await page.getByRole("button", { name: /Authors: submit a fix/i }).click();
  await expect(page.getByText("OVERLAY_SUBMITTED")).toBeVisible();
  await expect(page.getByText("INITIAL_VERDICT")).toBeVisible();
});

for (const mode of ["light", "dark"] as const) {
  for (const vp of VIEWPORTS) {
    test(`results screenshot (${mode}, ${vp.name}px)`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.addInitScript((themeMode) => {
        window.localStorage.setItem("mesh-theme", themeMode);
      }, mode);
      await page.goto("/jobs/demo-mismatch-002/results");
      await page.waitForLoadState("networkidle");
      await expect(page.getByText("Deterministic verdicts")).toBeVisible();
      await page.screenshot({
        path: testInfo.outputPath(`results-v2-${mode}-${vp.name}.png`),
        fullPage: true,
      });
    });
  }

  test(`live run and results axe audit + screenshots (${mode})`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.addInitScript((themeMode) => {
      window.localStorage.setItem("mesh-theme", themeMode);
    }, mode);

    await page.goto("/jobs/demo-mismatch-002/run");
    await page.waitForLoadState("networkidle");
    await page.screenshot({ path: testInfo.outputPath(`run-${mode}-1280.png`), fullPage: true });
    let results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(
      results.violations.filter((v) => v.impact === "serious" || v.impact === "critical"),
    ).toEqual([]);

    await page.goto("/jobs/demo-mismatch-002/results");
    await page.waitForLoadState("networkidle");
    results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(
      results.violations.filter((v) => v.impact === "serious" || v.impact === "critical"),
    ).toEqual([]);

    await page.getByRole("button", { name: /Authors: submit a fix/i }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    if (mode === "dark") {
      await page.screenshot({
        path: testInfo.outputPath("drawer-dark-1280.png"),
        fullPage: false,
      });
    }
    results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(
      results.violations.filter((v) => v.impact === "serious" || v.impact === "critical"),
    ).toEqual([]);
  });
}
