import { useState } from "react";
import { Link } from "react-router-dom";
import { Moon, Sun } from "lucide-react";
import { HERO_CONTENT } from "./heroContent";
import type { HeroThemePreset } from "./heroThemes";

export interface HeroFallbackProps {
  theme: HeroThemePreset;
  onToggleTheme: (origin?: HTMLElement | null) => void;
  initialShowDefinitions?: boolean;
}

/**
 * Static styled HTML fallback used when prefers-reduced-motion is enabled,
 * WebGL is unavailable, or viewport width is under 600 px.
 */
export function HeroFallback({
  theme,
  onToggleTheme,
  initialShowDefinitions = false,
}: HeroFallbackProps) {
  const [showDefs, setShowDefs] = useState(initialShowDefinitions);

  return (
    <div
      className="min-h-screen px-4 py-4 sm:px-[5.5vw] sm:py-[6vh]"
      style={{
        backgroundColor: theme.pageBg,
        color: theme.headlineTop,
        fontFamily: '"Inter", system-ui, sans-serif',
      }}
    >
      <div className="mx-auto flex max-w-[1440px] flex-col gap-[14px]">
        {/* Nav slab */}
        <header
          className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border px-4 py-3 sm:px-6"
          style={{
            backgroundColor: theme.navColor,
            borderColor: theme.fallbackBorder,
          }}
        >
          <div className="flex items-center gap-3">
            <Link
              to="/"
              className="flex items-center gap-2 text-sm font-medium no-underline"
              style={{ color: theme.headlineTop }}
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
            <nav aria-label="Landing navigation" className="hidden items-center gap-4 sm:flex">
              {HERO_CONTENT.navLinks.map((item) => (
                <Link
                  key={item.to}
                  to={item.to}
                  className="text-xs no-underline hover:underline"
                  style={{ color: theme.navLinkColor }}
                >
                  {item.label}
                </Link>
              ))}
            </nav>
          </div>

          <div className="flex items-center gap-2.5">
            <span
              className="rounded-[4px] border px-2 py-0.5 text-[11px] font-medium"
              style={{ borderColor: theme.demoTagBorder, color: theme.demoTagColor }}
            >
              {HERO_CONTENT.demoTag}
            </span>
            <button
              type="button"
              onClick={(e) => onToggleTheme(e.currentTarget)}
              aria-label={`Switch to ${theme.mode === "light" ? "dark" : "light"} theme`}
              className="inline-flex items-center gap-1 rounded-[4px] border px-2 py-1 text-xs cursor-pointer"
              style={{ borderColor: theme.demoTagBorder, color: theme.navLinkColor }}
            >
              {theme.mode === "light" ? (
                <Moon className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Sun className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span className="sr-only sm:not-sr-only">
                {theme.mode === "light" ? "Dark" : "Light"}
              </span>
            </button>
          </div>
        </header>

        {/* Main panel or verdict definitions */}
        {!showDefs ? (
          <main
            className="flex min-h-[72vh] flex-col justify-between rounded-[12px] border p-6 sm:p-12"
            style={{
              backgroundColor: theme.cellShades[0],
              borderColor: theme.fallbackBorder,
              boxShadow:
                theme.mode === "light" ? "0 12px 32px rgba(42, 36, 27, 0.08)" : "none",
            }}
          >
            <div className="my-auto max-w-2xl">
              <p
                className="text-[11px] font-medium uppercase tracking-[0.2em]"
                style={{ color: theme.eyebrowColor }}
              >
                {HERO_CONTENT.eyebrow}
              </p>
              <h1
                className="mt-5 text-4xl font-medium leading-[0.98] tracking-[-0.04em] sm:text-6xl"
                style={{ color: theme.headlineTop, fontFamily: '"Inter", system-ui, sans-serif' }}
              >
                {HERO_CONTENT.headline[0]}
                <br />
                {HERO_CONTENT.headline[1]}
              </h1>
              <p className="mt-5 max-w-lg text-sm leading-relaxed sm:text-base" style={{ color: theme.subColor }}>
                {HERO_CONTENT.sub[0]} {HERO_CONTENT.sub[1]}
              </p>
              <div className="mt-7 flex flex-wrap items-center gap-5">
                <Link
                  to={HERO_CONTENT.primaryCta.to}
                  className="inline-flex h-10 items-center justify-center rounded-[6px] px-5 text-sm font-medium no-underline transition-colors"
                  style={{
                    backgroundColor: theme.buttonBg,
                    color: theme.buttonFg,
                  }}
                >
                  {HERO_CONTENT.primaryCta.label}
                </Link>
                <button
                  type="button"
                  onClick={() => setShowDefs(true)}
                  className="text-sm font-medium underline-offset-4 hover:underline cursor-pointer"
                  style={{ color: theme.linkColor }}
                >
                  {HERO_CONTENT.shatterLink}
                </button>
              </div>
            </div>

            <footer
              className="mt-10 flex flex-wrap items-center justify-between gap-2 text-[11px]"
              style={{ color: theme.footerColor }}
            >
              <span>{HERO_CONTENT.footerLeft}</span>
              <span>{HERO_CONTENT.footerRight}</span>
            </footer>
          </main>
        ) : (
          <main
            className="flex min-h-[72vh] flex-col gap-6 rounded-[12px] border p-6 sm:p-12"
            style={{
              backgroundColor: theme.pageBg,
              borderColor: theme.fallbackBorder,
            }}
          >
            <div>
              <button
                type="button"
                onClick={() => setShowDefs(false)}
                className="inline-flex items-center rounded-[6px] border px-3 py-1.5 text-xs font-medium cursor-pointer"
                style={{
                  backgroundColor: theme.sliverColor,
                  borderColor: theme.fallbackBorder,
                  color: theme.sliverTextColor,
                }}
              >
                {HERO_CONTENT.backLabel}
              </button>
            </div>
            <div className="max-w-xl">
              <h1
                className="text-2xl font-semibold tracking-[-0.022em]"
                style={{ color: theme.definitionsTitleColor, fontFamily: '"Inter", system-ui, sans-serif' }}
              >
                {HERO_CONTENT.definitionsTitle}
              </h1>
              <div className="mt-5 flex flex-col gap-4">
                {HERO_CONTENT.definitions.map((item) => (
                  <p
                    key={item.code}
                    className="text-sm leading-[1.72]"
                    style={{ color: theme.definitionsBodyColor }}
                  >
                    <strong style={{ color: theme.definitionsTermColor }}>{item.term}</strong> —{" "}
                    {item.description}
                  </p>
                ))}
              </div>
            </div>
          </main>
        )}

        {/* Mobile links footer */}
        <nav
          aria-label="Mobile landing navigation"
          className="flex flex-wrap gap-x-4 gap-y-2 px-1 text-xs sm:hidden"
        >
          {HERO_CONTENT.navLinks.map((item) => (
            <Link
              key={item.to}
              to={item.to}
              className="underline-offset-2 hover:underline"
              style={{ color: theme.navLinkColor }}
            >
              {item.label}
            </Link>
          ))}
        </nav>
      </div>
    </div>
  );
}
