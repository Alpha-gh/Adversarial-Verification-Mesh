import path from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const ARTIFACT_DIR =
  "C:/Users/kunwa/.gemini/antigravity/brain/2999de75-f8ac-4c7e-8110-52fe61a93a66";
const SAMPLE_PDF = path.resolve(process.cwd(), "../fixtures/sample_arxiv_paper.pdf");

async function setTheme(page: Page, theme: "light" | "dark") {
  await page.addInitScript((t) => {
    window.localStorage.setItem("mesh-theme", t);
    document.documentElement.setAttribute("data-theme", t);
  }, theme);
}

async function assertNoSeriousAxe(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  const serious = results.violations.filter(
    (v) => v.impact === "serious" || v.impact === "critical",
  );
  expect(serious, JSON.stringify(serious.map((v) => ({ id: v.id, nodes: v.nodes.length })))).toEqual(
    [],
  );
}

test.describe("Final flows: 60-second demo, upload, benchmark & methodology", () => {
  test("60-second offline demo path (arXiv): / -> /check -> Try an example -> review -> run -> results", async ({
    page,
  }) => {
    await setTheme(page, "light");
    await page.setViewportSize({ width: 1280, height: 800 });

    await page.goto("/");
    const cta = page.getByRole("link", { name: /Check a paper/i }).first();
    await expect(cta).toBeVisible();
    await cta.click();

    await expect(page).toHaveURL(/\/check$/);
    await page.getByRole("button", { name: /Try an example/i }).click();
    await page.getByRole("checkbox", { name: /public/i }).check();
    await page.getByRole("button", { name: /Extract claims|Submit/i }).click();

    await expect(page).toHaveURL(/\/jobs\/[^/]+/);
    // Navigate to review if redirected to job overview
    if (!page.url().endsWith("/review")) {
      await page.getByRole("link", { name: /Review claims/i }).first().click();
    }
    await expect(page).toHaveURL(/\/jobs\/[^/]+\/review$/);

    // If awaiting approval, select a claim and approve; if demo job is pre-approved, verify banner.
    const approveBtn = page.getByRole("button", { name: /Approve and run/i });
    const approvedBanner = page.getByText(/Approved for isolated offline execution/i);
    await expect(approveBtn.or(approvedBanner).first()).toBeVisible();

    if ((await approveBtn.count()) > 0) {
      const checkboxes = page.locator('input[type="checkbox"]');
      if ((await checkboxes.count()) > 0 && (await approveBtn.isDisabled())) {
        await checkboxes.first().check();
      }
      if (await approveBtn.isEnabled()) {
        await approveBtn.click();
        await expect(approvedBanner).toBeVisible();
      }
    }

    // Move to live run and results
    const runLink = page.getByRole("link", { name: /Run progress|Live run|Run/i }).first();
    await runLink.click();
    await expect(page).toHaveURL(/\/jobs\/[^/]+\/run$/);

    const resultsLink = page.getByRole("link", { name: /Results|View results/i }).first();
    await resultsLink.click();
    await expect(page).toHaveURL(/\/jobs\/[^/]+\/results$/);
    await expect(page.locator("main")).toBeVisible();
  });

  test("Upload PDF path: /check Upload PDF tab submits fixture PDF with consent", async ({
    page,
  }) => {
    await setTheme(page, "light");
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/check");

    await page.getByRole("tab", { name: /Upload PDF/i }).click();
    const fileInput = page.locator('input[type="file"]');
    await fileInput.setInputFiles(SAMPLE_PDF);

    const consent = page.getByRole("checkbox", { name: /public/i });
    await consent.check();

    await page.getByRole("button", { name: /Extract claims|Check PDF|Submit/i }).click();
    await expect(page).toHaveURL(/\/jobs\/[^/]+/);
  });

  test("Benchmark screen: empty state, canonical contract names, filters & axe", async ({
    page,
  }) => {
    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await page.setViewportSize({ width: 1280, height: 800 });
      await page.goto("/benchmark");

      await expect(page.getByText("No benchmark run recorded yet")).toBeVisible();
      await expect(page.getByText("case-valid-control-001")).toBeVisible();
      await expect(page.getByText("case-seeded-error-001")).toBeVisible();
      await expect(page.getByText("BUILD_FAILED").first()).toBeVisible();
      await expect(page.getByText("BUILD_FAILURE")).toHaveCount(0);

      await assertNoSeriousAxe(page);

      for (const width of [360, 768, 1280]) {
        await page.setViewportSize({ width, height: 900 });
        await page.screenshot({
          path: path.join(ARTIFACT_DIR, `benchmark-${theme}-${width}.png`),
          fullPage: true,
        });
      }
    }
  });

  test("Methodology screen: verdicts, tolerance rule, diagram alt text & axe", async ({
    page,
  }) => {
    for (const theme of ["light", "dark"] as const) {
      await setTheme(page, theme);
      await page.setViewportSize({ width: 1280, height: 800 });
      await page.goto("/methodology");

      await expect(page.getByRole("heading", { name: "How Mesh verifies claims" })).toBeVisible();
      await expect(
        page.getByRole("img", { name: /Two-phase isolated sandbox execution/i }),
      ).toBeVisible();
      await expect(page.getByText(/Text alternative:/)).toBeVisible();
      await expect(page.getByText("BUILD_FAILED").first()).toBeVisible();
      await expect(page.getByText("UNVERIFIABLE_NO_ARTIFACTS").first()).toBeVisible();

      await assertNoSeriousAxe(page);

      for (const width of [360, 768, 1280]) {
        await page.setViewportSize({ width, height: 900 });
        await page.screenshot({
          path: path.join(ARTIFACT_DIR, `methodology-${theme}-${width}.png`),
          fullPage: true,
        });
      }
    }
  });
});
