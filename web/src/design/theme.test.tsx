import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useEffect } from "react";
import { ThemeProvider, useTheme } from "./theme";

function ToggleHarness({ onSync }: { onSync?: (next: string) => void }) {
  const { theme, toggleTheme, registerThemeSync } = useTheme();
  useEffect(() => {
    if (!onSync) {
      return;
    }
    return registerThemeSync((next) => onSync(next));
  }, [onSync, registerThemeSync]);

  return (
    <button type="button" onClick={(e) => toggleTheme(e.currentTarget)}>
      theme:{theme}
    </button>
  );
}

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
  Reflect.deleteProperty(document, "startViewTransition");
  vi.restoreAllMocks();
});

function stubReducedMotion(reduced: boolean) {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: query.includes("prefers-reduced-motion") ? reduced : false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }));
}

function setMockStartViewTransition(impl: unknown) {
  Object.defineProperty(document, "startViewTransition", {
    value: impl,
    configurable: true,
    writable: true,
  });
}

describe("ThemeProvider circular wave transition", () => {
  it("switches instantly when startViewTransition is unavailable", async () => {
    stubReducedMotion(false);
    const user = userEvent.setup();
    const syncSpy = vi.fn();

    render(
      <ThemeProvider>
        <ToggleHarness onSync={syncSpy} />
      </ThemeProvider>,
    );

    await user.click(screen.getByRole("button", { name: "theme:light" }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(syncSpy).toHaveBeenCalledWith("dark");
  });

  it("switches instantly without calling startViewTransition under prefers-reduced-motion", async () => {
    stubReducedMotion(true);
    const svtSpy = vi.fn();
    setMockStartViewTransition(svtSpy);
    const user = userEvent.setup();

    render(
      <ThemeProvider>
        <ToggleHarness />
      </ThemeProvider>,
    );

    await user.click(screen.getByRole("button", { name: "theme:light" }));
    expect(svtSpy).not.toHaveBeenCalled();
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("runs startViewTransition and syncs listener before animating clipPath when allowed", async () => {
    stubReducedMotion(false);
    const syncOrder: string[] = [];
    const animateSpy = vi.fn();
    document.documentElement.animate = animateSpy;

    const svtSpy = vi.fn((cb: () => void) => {
      syncOrder.push("before-cb");
      cb();
      syncOrder.push("after-cb");
      return {
        ready: Promise.resolve(),
        finished: Promise.resolve(),
      };
    });
    setMockStartViewTransition(svtSpy);
    const user = userEvent.setup();

    render(
      <ThemeProvider>
        <ToggleHarness onSync={(next) => syncOrder.push(`sync:${next}`)} />
      </ThemeProvider>,
    );

    await user.click(screen.getByRole("button", { name: "theme:light" }));
    expect(svtSpy).toHaveBeenCalledTimes(1);
    expect(syncOrder).toEqual(["before-cb", "sync:dark", "after-cb"]);
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");

    await vi.waitFor(() => {
      expect(animateSpy).toHaveBeenCalledTimes(1);
    });
    expect(animateSpy.mock.calls[0]?.[1]).toMatchObject({
      duration: 700,
      pseudoElement: "::view-transition-new(root)",
    });
  });

  it("honours pre-applied data-theme attribute on initial load (no FOUC)", () => {
    document.documentElement.setAttribute("data-theme", "dark");
    render(
      <ThemeProvider>
        <ToggleHarness />
      </ThemeProvider>,
    );
    expect(screen.getByRole("button", { name: "theme:dark" })).toBeInTheDocument();
  });
});
