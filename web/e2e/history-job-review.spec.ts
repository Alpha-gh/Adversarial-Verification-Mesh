import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const REVIEW_VIEWPORTS = [
  { name: "360", width: 360, height: 800 },
  { name: "768", width: 768, height: 1024 },
  { name: "1280", width: 1280, height: 800 },
] as const;

test("pdf.js chunk does not load on /check or /jobs", async ({ page }) => {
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

  const pdfChunks = loadedUrls.filter((u) => /PdfSourceViewer|pdf\.worker|pdfjs/i.test(u));
  expect(pdfChunks).toEqual([]);
});

test("history filters work and clear filters restores all jobs", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/jobs");
  await page.waitForLoadState("networkidle");

  await expect(page.getByText("PDF low-confidence review (demo)")).toBeVisible();
  await page.getByLabel("Source type").selectOption("pdf_upload");
  await expect(page.getByText("Mismatch (91.2 vs 86.4)")).toHaveCount(0);
  await expect(page.getByText("Successful PDF upload")).toBeVisible();

  await page.getByLabel("Verdict").selectOption("MISMATCH");
  await expect(page.getByText("No jobs match the active filters")).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).first().click();
  await expect(page.getByText("Mismatch (91.2 vs 86.4)")).toBeVisible();
});

test("approval gate persists across full page reload", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/jobs/demo-pdf-ok-005/review");
  await page.waitForLoadState("networkidle");

  await expect(page.getByRole("button", { name: "Approve and run 0 claims" })).toBeDisabled();
  await page.getByRole("checkbox", { name: /Select claim CIFAR-10 accuracy/i }).check();
  await expect(page.getByRole("button", { name: "Approve and run 1 claim" })).toBeEnabled();

  await page.getByRole("button", { name: "Approve and run 1 claim" }).click();
  await expect(page.getByText(/Approved for isolated offline execution/i)).toBeVisible();
  await expect(page.getByRole("button", { name: "Approved" })).toBeDisabled();

  // Reload and confirm JobFrame + ClaimsReviewPage rebuild approved state from API history
  await page.reload();
  await page.waitForLoadState("networkidle");
  await expect(page.getByText(/Approved for isolated offline execution/i)).toBeVisible();
  await expect(page.getByRole("button", { name: "Approved" })).toBeDisabled();
  await expect(page.getByText("APPROVED", { exact: true })).toBeVisible();
});

test("cancel state survives full page reload and PDF viewer shows approximate note", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/jobs/demo-pdf-lowconf-008/review");
  await page.waitForLoadState("networkidle");

  await expect(page.getByText("please check the highlighted cell")).toBeVisible();
  await page.getByRole("button", { name: /Expand source for Table 2 ResNet-20/i }).click();
  await expect(page.getByText("highlight position is approximate")).toBeVisible();
  await page.waitForTimeout(800);
  await page.screenshot({
    path: testInfo.outputPath("review-pdf-expanded-light-1280.png"),
    fullPage: true,
  });

  await page.getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Confirm cancel" }).click();
  await expect(page.getByText("CANCELLED", { exact: true })).toBeVisible();

  await page.reload();
  await page.waitForLoadState("networkidle");
  await expect(page.getByText("CANCELLED", { exact: true })).toBeVisible();
  await expect(page.getByText(/This job was cancelled/i)).toBeVisible();
});

test("expanded LaTeX table grid and repo preview render cleanly", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/jobs/demo-mismatch-002/review");
  await page.waitForLoadState("networkidle");

  await page.getByRole("button", { name: /Expand source for Table 2 ResNet-20/i }).click();
  await expect(page.getByTestId("latex-cell-highlight")).toBeVisible();
  await expect(page.getByText(/Read-only untrusted preview of eval\.py/i)).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("review-latex-expanded-light-1280.png"),
    fullPage: true,
  });
});

for (const mode of ["light", "dark"] as const) {
  for (const vp of REVIEW_VIEWPORTS) {
    test(`claims review screenshot (${mode}, ${vp.name}px)`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.addInitScript((themeMode) => {
        window.localStorage.setItem("mesh-theme", themeMode);
      }, mode);
      await page.goto("/jobs/demo-pdf-lowconf-008/review");
      await page.waitForLoadState("networkidle");
      await expect(page.getByText("Extracted claims")).toBeVisible();
      await page.screenshot({
        path: testInfo.outputPath(`review-${mode}-${vp.name}.png`),
        fullPage: true,
      });
    });
  }

  test(`history and job frame screenshots + axe (${mode})`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.addInitScript((themeMode) => {
      window.localStorage.setItem("mesh-theme", themeMode);
    }, mode);

    await page.goto("/jobs");
    await page.waitForLoadState("networkidle");
    await page.screenshot({
      path: testInfo.outputPath(`history-${mode}-1280.png`),
      fullPage: true,
    });
    let results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(results.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

    await page.goto("/jobs/demo-mismatch-002");
    await page.waitForLoadState("networkidle");
    await page.screenshot({
      path: testInfo.outputPath(`jobframe-${mode}-1280.png`),
      fullPage: true,
    });
    results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(results.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

    await page.goto("/jobs/demo-pdf-lowconf-008/review");
    await page.waitForLoadState("networkidle");
    results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(results.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
}
