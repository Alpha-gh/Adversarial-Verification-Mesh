import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { ThemeProvider } from "@/design/theme";
import {
  buildCellPolygons,
  computeCutPoints,
  computeHomographyMatrix3d,
  insetPolygon,
} from "./glassGeometry";
import { HERO_CONTENT } from "./heroContent";
import { DARK_HERO_THEME, LIGHT_HERO_THEME } from "./heroThemes";
import { HeroFallback } from "./HeroFallback";
import MeshHero from "./MeshHero";

describe("hero geometry & presets", () => {
  it("computes 5 non-empty shard polygons for landscape and portrait", () => {
    const cut = computeCutPoints(1.5, { x: 0.3, y: 0.4 });
    const landscape = buildCellPolygons(1200, 600, cut, false);
    const portrait = buildCellPolygons(400, 700, cut, true);

    expect(landscape).toHaveLength(5);
    expect(portrait).toHaveLength(5);
    for (const poly of landscape) {
      expect(poly.length).toBeGreaterThanOrEqual(4);
      const inset = insetPolygon(poly, 5);
      expect(inset).toHaveLength(poly.length);
    }
  });

  it("returns identity-like matrix3d for unprojected rectangle corners", () => {
    const mat = computeHomographyMatrix3d(100, 50, [
      { x: 0, y: 0 },
      { x: 100, y: 0 },
      { x: 100, y: 50 },
      { x: 0, y: 50 },
    ]);
    expect(mat.startsWith("matrix3d(")).toBe(true);
    expect(mat).toContain("1.000000");
  });

  it("preserves agreed light and dark preset tokens", () => {
    expect(LIGHT_HERO_THEME.pageBg).toBe("#f7f4ee");
    expect(LIGHT_HERO_THEME.buttonHoverBg).toBe("#18586b");
    expect(DARK_HERO_THEME.pageBg).toBe("#050507");
    expect(DARK_HERO_THEME.glassColor).toBe("#17171b");
    expect(DARK_HERO_THEME.buttonHoverBg).toBe("#36d67e");
    expect(DARK_HERO_THEME.headlineTop).toBe("#dcdce0");
    expect(DARK_HERO_THEME.headlineBottom).toBe("#bdbdc3");
  });
});

describe("HeroFallback & MeshHero", () => {
  it("renders exact Mesh copy and toggles definitions view", async () => {
    const user = userEvent.setup();
    const onToggleTheme = vi.fn();

    render(
      <MemoryRouter>
        <HeroFallback theme={LIGHT_HERO_THEME} onToggleTheme={onToggleTheme} />
      </MemoryRouter>,
    );

    expect(screen.getByText(HERO_CONTENT.eyebrow)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Paper numbers,/i })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Check a paper" }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(HERO_CONTENT.footerLeft)).toBeInTheDocument();
    expect(screen.getByText(HERO_CONTENT.footerRight)).toBeInTheDocument();
    expect(screen.getByText(HERO_CONTENT.demoTag)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Switch to dark theme/i }));
    expect(onToggleTheme).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: HERO_CONTENT.shatterLink }));
    expect(screen.getByRole("heading", { name: HERO_CONTENT.definitionsTitle })).toBeInTheDocument();
    expect(screen.getByText("Match within tolerance")).toBeInTheDocument();
    expect(screen.getByText("Mismatch")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: HERO_CONTENT.backLabel }));
    expect(screen.getByRole("heading", { name: /Paper numbers,/i })).toBeInTheDocument();
  });

  it("falls back cleanly to static HTML when WebGL is unavailable (jsdom)", () => {
    render(
      <ThemeProvider>
        <MemoryRouter>
          <MeshHero />
        </MemoryRouter>
      </ThemeProvider>,
    );

    expect(screen.getByRole("heading", { name: /Paper numbers,/i })).toBeInTheDocument();
    expect(screen.getByText(HERO_CONTENT.footerRight)).toBeInTheDocument();
  });
});
