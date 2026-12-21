import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Moon, Sun } from "lucide-react";
import { useTheme } from "@/design/theme";
import type { PanelLayoutMetrics } from "./glassCanvas";
import { HERO_CONTENT } from "./heroContent";
import { HeroFallback } from "./HeroFallback";
import { HERO_THEMES } from "./heroThemes";
import { GlassHeroScene } from "./glassScene";

function canUseWebGL(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(
      window.WebGLRenderingContext &&
        (canvas.getContext("webgl2") || canvas.getContext("webgl")),
    );
  } catch {
    return false;
  }
}

const DEFAULT_LAYOUT: PanelLayoutMetrics = {
  panelW: 1120,
  panelH: 560,
  padX: 64,
  eyebrowY: 81,
  eyebrowSize: 11,
  headlineTopY: 134,
  headlineSize: 80,
  lineHeight: 79,
  subStartY: 318,
  subSize: 16,
  ctaRect: { x: 64, y: 390, w: 168, h: 46 },
  linkRect: { x: 262, y: 390, w: 165, h: 46 },
  ctaFontSize: 14,
  footerY: 534,
  footerSize: 11,
};

export default function MeshHero() {
  const { theme: themeMode, toggleTheme, registerThemeSync } = useTheme();
  const theme = HERO_THEMES[themeMode];

  const [useFallback, setUseFallback] = useState<boolean>(() => {
    if (typeof window === "undefined") {
      return true;
    }
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    const narrow = window.innerWidth < 600;
    return reduced || narrow || !canUseWebGL();
  });

  const [showDefs, setShowDefs] = useState(false);
  const [navRect, setNavRect] = useState({ x: 80, y: 60, w: 1120, h: 72 });
  const [layout, setLayout] = useState<PanelLayoutMetrics>(DEFAULT_LAYOUT);
  const [sliverPos, setSliverPos] = useState({ x: 280, y: 190, scale: 0, visible: false });
  const [sliverHovered, setSliverHovered] = useState(false);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const panelOverlayRef = useRef<HTMLElement | null>(null);
  const sceneRef = useRef<GlassHeroScene | null>(null);
  const shatterTriggerRef = useRef<HTMLButtonElement | null>(null);
  const backButtonRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    const checkViewport = () => {
      const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
      setUseFallback(reduced || window.innerWidth < 600 || !canUseWebGL());
    };
    window.addEventListener("resize", checkViewport);
    return () => window.removeEventListener("resize", checkViewport);
  }, []);

  useEffect(() => {
    if (useFallback || !containerRef.current) {
      return;
    }
    const container = containerRef.current;
    const scene = new GlassHeroScene(container, theme, {
      onPanelTransform: (matrix) => {
        if (panelOverlayRef.current) {
          panelOverlayRef.current.style.transform = matrix;
        }
      },
      onPanelLayout: (nextLayout) => setLayout(nextLayout),
      onNavRect: (rect) => setNavRect(rect),
      onSliverScreenPos: (pos) => setSliverPos(pos),
    });
    sceneRef.current = scene;

    const handleResize = () => {
      scene.resize(container.clientWidth || window.innerWidth, container.clientHeight || window.innerHeight);
    };
    const handlePointerMove = (e: PointerEvent) => {
      scene.setPointer(e.clientX, e.clientY, true);
    };
    const handlePointerLeave = () => {
      scene.setPointer(0, 0, false);
    };

    window.addEventListener("resize", handleResize);
    window.addEventListener("pointermove", handlePointerMove);
    document.addEventListener("pointerleave", handlePointerLeave);

    return () => {
      window.removeEventListener("resize", handleResize);
      window.removeEventListener("pointermove", handlePointerMove);
      document.removeEventListener("pointerleave", handlePointerLeave);
      scene.dispose();
      sceneRef.current = null;
    };
    // Theme updates flow through the dedicated effect below without recreating WebGL.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [useFallback]);

  useEffect(() => {
    return registerThemeSync((next) => {
      sceneRef.current?.setTheme(HERO_THEMES[next], { renderNow: true });
    });
  }, [registerThemeSync]);

  useEffect(() => {
    sceneRef.current?.setTheme(theme);
  }, [theme]);

  const handleOpenDefinitions = useCallback(() => {
    setShowDefs(true);
    sceneRef.current?.triggerShatter();
    requestAnimationFrame(() => backButtonRef.current?.focus());
  }, []);

  const handleBack = useCallback(() => {
    setShowDefs(false);
    setSliverHovered(false);
    sceneRef.current?.setSliverHover(false);
    sceneRef.current?.triggerReassemble();
    requestAnimationFrame(() => shatterTriggerRef.current?.focus());
  }, []);

  if (useFallback) {
    return <HeroFallback theme={theme} onToggleTheme={toggleTheme} />;
  }

  return (
    <div
      className="relative h-screen w-full overflow-hidden select-text"
      style={{
        backgroundColor: theme.pageBg,
        fontFamily: '"Inter", system-ui, sans-serif',
      }}
    >
      {/* WebGL Canvas mount */}
      <div ref={containerRef} className="absolute inset-0" />

      {/* Nav slab DOM overlay (first in keyboard Tab order) */}
      {!showDefs && (
        <header
          aria-label="Landing navigation bar"
          className="absolute z-20 flex items-center justify-between px-5 sm:px-7"
          style={{
            left: navRect.x,
            top: navRect.y,
            width: navRect.w,
            height: navRect.h,
          }}
        >
          <div className="flex items-center gap-6">
            <Link
              to="/"
              className="flex items-center gap-2.5 text-sm font-medium no-underline focus-visible:outline-2 focus-visible:outline-offset-2"
              style={{ color: theme.headlineTop, outlineColor: theme.focusRing }}
            >
              <span
                aria-hidden="true"
                className="inline-flex h-5 w-5 items-center justify-center rounded-[4px] text-[11px] font-semibold"
                style={{ backgroundColor: theme.navMarkBg, color: theme.navMarkFg }}
              >
                M
              </span>
              <span>{HERO_CONTENT.brand}</span>
            </Link>

            <nav aria-label="Primary landing navigation" className="flex items-center gap-5">
              {HERO_CONTENT.navLinks.map((item) => (
                <Link
                  key={item.to}
                  to={item.to}
                  className="text-xs font-medium no-underline hover:underline focus-visible:outline-2 focus-visible:outline-offset-2"
                  style={{ color: theme.navLinkColor, outlineColor: theme.focusRing }}
                >
                  {item.label}
                </Link>
              ))}
            </nav>
          </div>

          <div className="flex items-center gap-3">
            <span
              className="rounded-[4px] border px-2 py-0.5 text-[11px] font-medium"
              style={{
                borderColor: theme.demoTagBorder,
                color: theme.demoTagColor,
              }}
            >
              {HERO_CONTENT.demoTag}
            </span>
            <button
              type="button"
              onClick={(e) => toggleTheme(e.currentTarget)}
              aria-label={`Switch to ${theme.mode === "light" ? "dark" : "light"} theme`}
              className="inline-flex h-7 items-center gap-1.5 rounded-[4px] border px-2 text-[11px] font-medium cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2"
              style={{
                borderColor: theme.demoTagBorder,
                color: theme.navLinkColor,
                outlineColor: theme.focusRing,
              }}
            >
              {theme.mode === "light" ? (
                <>
                  <Moon className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Dark</span>
                </>
              ) : (
                <>
                  <Sun className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Light</span>
                </>
              )}
            </button>
          </div>
        </header>
      )}

      {/* Homography-mapped transparent DOM text layer (selectable + keyboard focusable) */}
      {!showDefs && (
        <main
          ref={panelOverlayRef}
          className="pointer-events-none absolute left-0 top-0 z-10 origin-top-left"
          style={{
            width: layout.panelW,
            height: layout.panelH,
            transform: "matrix3d(1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1)",
          }}
        >
          {/* Selectable eyebrow */}
          <p
            className="pointer-events-auto absolute m-0 select-text font-medium uppercase selection:bg-[#18586b]/35"
            style={{
              left: layout.padX,
              top: layout.eyebrowY - layout.eyebrowSize,
              fontSize: layout.eyebrowSize,
              letterSpacing: "0.2em",
              lineHeight: 1,
              color: "transparent",
            }}
          >
            {HERO_CONTENT.eyebrow}
          </p>

          {/* Selectable headline */}
          <h1
            className="pointer-events-auto absolute m-0 select-text font-medium selection:bg-[#18586b]/35"
            style={{
              left: layout.padX,
              top: layout.headlineTopY,
              fontSize: layout.headlineSize,
              lineHeight: `${layout.lineHeight}px`,
              letterSpacing: "-0.042em",
              color: "transparent",
            }}
          >
            {HERO_CONTENT.headline[0]}
            <br />
            {HERO_CONTENT.headline[1]}
          </h1>

          {/* Selectable sub */}
          <p
            className="pointer-events-auto absolute m-0 select-text font-normal selection:bg-[#18586b]/35"
            style={{
              left: layout.padX,
              top: layout.subStartY - layout.subSize,
              fontSize: layout.subSize,
              lineHeight: 1.48,
              color: "transparent",
            }}
          >
            {HERO_CONTENT.sub[0]}
            <br />
            {HERO_CONTENT.sub[1]}
          </p>

          {/* Keyboard-focusable primary CTA */}
          <Link
            to={HERO_CONTENT.primaryCta.to}
            className="pointer-events-auto absolute z-10 rounded-[6px] focus-visible:outline-2 focus-visible:outline-offset-2"
            style={{
              left: layout.ctaRect.x,
              top: layout.ctaRect.y,
              width: layout.ctaRect.w,
              height: layout.ctaRect.h,
              outlineColor: theme.focusRing,
              color: "transparent",
            }}
            onMouseEnter={() => sceneRef.current?.setInteractiveHover(true, false)}
            onMouseLeave={() => sceneRef.current?.setInteractiveHover(false, false)}
            onFocus={() => sceneRef.current?.setInteractiveHover(true, false)}
            onBlur={() => sceneRef.current?.setInteractiveHover(false, false)}
          >
            {HERO_CONTENT.primaryCta.label}
          </Link>

          {/* Keyboard-focusable shatter link */}
          <button
            ref={shatterTriggerRef}
            type="button"
            onClick={handleOpenDefinitions}
            className="pointer-events-auto absolute z-10 rounded-[4px] bg-transparent cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2"
            style={{
              left: layout.linkRect.x,
              top: layout.linkRect.y,
              width: Math.max(120, layout.linkRect.w),
              height: layout.linkRect.h,
              outlineColor: theme.focusRing,
              color: "transparent",
            }}
            onMouseEnter={() => sceneRef.current?.setInteractiveHover(false, true)}
            onMouseLeave={() => sceneRef.current?.setInteractiveHover(false, false)}
            onFocus={() => sceneRef.current?.setInteractiveHover(false, true)}
            onBlur={() => sceneRef.current?.setInteractiveHover(false, false)}
          >
            {HERO_CONTENT.shatterLink}
          </button>

          {/* Selectable footer notes */}
          <footer
            className="pointer-events-auto absolute m-0 flex select-text items-center justify-between selection:bg-[#18586b]/35"
            style={{
              left: layout.padX,
              right: layout.padX,
              top: layout.footerY - layout.footerSize,
              fontSize: layout.footerSize,
              lineHeight: 1,
              color: "transparent",
            }}
          >
            <span>{HERO_CONTENT.footerLeft}</span>
            <span>{HERO_CONTENT.footerRight}</span>
          </footer>
        </main>
      )}

      {/* Shattered second view: Four verdicts in plain constructive terms */}
      {showDefs && (
        <main
          className="absolute inset-0 z-20 transition-opacity duration-[400ms]"
          aria-label="Verdict definitions"
          style={{
            opacity: 1,
            transitionDelay: "280ms",
          }}
        >
          {/* "← Back" sliver label overlay */}
          <button
            ref={backButtonRef}
            type="button"
            onClick={handleBack}
            onMouseEnter={() => {
              setSliverHovered(true);
              sceneRef.current?.setSliverHover(true);
            }}
            onMouseLeave={() => {
              setSliverHovered(false);
              sceneRef.current?.setSliverHover(false);
            }}
            className="absolute z-30 -translate-x-1/2 -translate-y-1/2 font-medium cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-4"
            style={{
              left: sliverPos.x,
              top: sliverPos.y,
              fontSize: "max(12px, 0.72vw)",
              color: sliverHovered ? theme.sliverTextHoverColor : theme.sliverTextColor,
              outlineColor: theme.focusRing,
            }}
          >
            {HERO_CONTENT.backLabel}
          </button>

          <section
            className="absolute"
            style={{
              left: "32.4%",
              width: "33.9%",
              top: "29%",
            }}
          >
            <h1
              className="font-semibold tracking-[-0.022em]"
              style={{
                fontSize: "max(20px, 1.36vw)",
                color: theme.definitionsTitleColor,
              }}
            >
              {HERO_CONTENT.definitionsTitle}
            </h1>
            <div className="mt-[1.4vw] flex flex-col" style={{ gap: "max(12px, 1.05vw)" }}>
              {HERO_CONTENT.definitions.map((item) => (
                <p
                  key={item.code}
                  style={{
                    fontSize: "max(12px, 0.78vw)",
                    lineHeight: 1.72,
                    color: theme.definitionsBodyColor,
                  }}
                >
                  <strong style={{ color: theme.definitionsTermColor }}>{item.term}</strong> —{" "}
                  {item.description}
                </p>
              ))}
            </div>
          </section>
        </main>
      )}
    </div>
  );
}
