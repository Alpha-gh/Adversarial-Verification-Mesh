import { useState, type ReactNode } from "react";
import { NavLink, Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  BookOpen,
  FilePlus2,
  History,
  Menu,
  Moon,
  SlidersHorizontal,
  Sun,
  X,
} from "lucide-react";
import { apiFetchJson } from "@/api/client";
import type { ApiConfigView } from "@/api/jobs";
import { getApiBaseUrl, isDemoModeEnabled } from "@/api/mode";
import { SandboxStatusBar, type SandboxMode } from "@/components/SandboxStatusBar";
import { Button } from "@/components/ui/button";
import { useTheme } from "@/design/theme";
import { isBackendDownSimulated, setBackendDownSimulated } from "@/mocks/handlers";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { to: "/check", label: "Check Paper", icon: FilePlus2, end: true },
  { to: "/jobs", label: "History", icon: History, end: true },
  { to: "/jobs/demo-mismatch-002/results", label: "Sample Results", icon: Activity, end: false },
  { to: "/benchmark", label: "Benchmark", icon: BarChart3, end: true },
  { to: "/methodology", label: "Methodology", icon: BookOpen, end: true },
  { to: "/settings", label: "Settings", icon: SlidersHorizontal, end: true },
] as const;

export function AppShell({ children }: { children: ReactNode }) {
  const { theme, toggleTheme } = useTheme();
  const demoMode = isDemoModeEnabled();
  const apiBaseUrl = getApiBaseUrl();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [backendDown, setBackendDown] = useState(() =>
    demoMode ? isBackendDownSimulated() : false,
  );

  const configQuery = useQuery({
    queryKey: ["api-config"],
    queryFn: () => apiFetchJson<ApiConfigView>("/config"),
    enabled: !demoMode,
    retry: false,
    staleTime: 30_000,
  });

  let sandboxMode: SandboxMode = "offline";
  let sandboxDetail: string | null = null;
  if (!demoMode) {
    const cfg = configQuery.data;
    if (cfg?.runner_kind === "stub") {
      sandboxMode = "stub_runner";
    } else if (cfg?.runner_kind === "sandbox") {
      sandboxMode = cfg.runner_available ? "sandbox_ready" : "sandbox_unavailable";
      sandboxDetail = cfg.runner_detail ?? null;
    } else {
      sandboxMode = "live_unknown";
    }
  }

  const handleToggleBackendDown = () => {
    const next = !backendDown;
    setBackendDownSimulated(next);
    setBackendDown(next);
    window.dispatchEvent(new CustomEvent("mesh:demo-state-change"));
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--ink-primary)]">
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>

      {/* Persistent API / Demo Mode banner */}
      <div
        role="region"
        aria-label={demoMode ? "Demo mode status" : "API mode status"}
        className="border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-4 py-1.5 text-xs text-[var(--ink-secondary)]"
      >
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono-tabular rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wider text-[var(--ink-primary)]">
              {demoMode ? "Demo Mode" : "Live API"}
            </span>
            <span>
              {demoMode ? (
                "Running offline with Mock Service Worker and golden fixtures. No live backend or network calls."
              ) : (
                <>
                  Connected to live API{" "}
                  <span className="font-mono-tabular text-[var(--ink-primary)]">
                    ({apiBaseUrl || "same-origin /api"})
                  </span>
                  .
                </>
              )}
            </span>
          </div>
          {demoMode && (
            <button
              type="button"
              onClick={handleToggleBackendDown}
              className="font-mono-tabular text-[11px] underline decoration-[var(--border-strong)] underline-offset-2 hover:text-[var(--ink-primary)] cursor-pointer"
            >
              {backendDown ? "Restore mock API" : "Simulate backend down"}
            </button>
          )}
        </div>
      </div>

      <div className="mx-auto flex max-w-[1440px]">
        {/* Desktop Sidebar */}
        <aside
          aria-label="Primary navigation"
          className="hidden w-56 shrink-0 border-r border-[var(--border-hairline)] bg-[var(--bg-surface)] md:flex md:flex-col md:justify-between md:min-h-[calc(100vh-33px)]"
        >
          <div className="flex flex-col gap-6 p-4">
            <Link
              to="/"
              className="flex items-center gap-2.5 text-[var(--ink-primary)] no-underline"
            >
              <span
                aria-hidden="true"
                className="inline-flex h-7 w-7 items-center justify-center rounded-[var(--radius-sm)] border border-[var(--ink-primary)] font-mono-tabular text-xs font-medium"
              >
                M
              </span>
              <span className="flex flex-col leading-none">
                <span className="font-[var(--font-serif)] text-lg font-medium tracking-tight">
                  Mesh
                </span>
                <span className="font-mono-tabular text-[10px] text-[var(--ink-secondary)]">
                  Reproducibility Diff
                </span>
              </span>
            </Link>

            <nav className="flex flex-col gap-1">
              {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={end}
                  className={({ isActive }) =>
                    cn(
                      "flex items-center gap-2.5 rounded-[var(--radius-sm)] px-2.5 py-2 text-sm",
                      isActive
                        ? "bg-[var(--accent-subtle)] font-medium text-[var(--accent)]"
                        : "text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]",
                    )
                  }
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{label}</span>
                </NavLink>
              ))}
            </nav>
          </div>

          <div className="border-t border-[var(--border-hairline)] p-4 text-[11px] text-[var(--ink-secondary)]">
            <p className="font-mono-tabular">Contracts v1.0 / v1.1</p>
            <p className="mt-1">Deterministic judge · No tracking</p>
          </div>
        </aside>

        {/* Main column */}
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-3 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 md:px-6">
            <div className="flex items-center gap-2.5">
              <Button
                variant="ghost"
                size="icon"
                className="md:hidden"
                aria-label={mobileNavOpen ? "Close navigation menu" : "Open navigation menu"}
                aria-expanded={mobileNavOpen}
                onClick={() => setMobileNavOpen((prev) => !prev)}
              >
                {mobileNavOpen ? (
                  <X className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <Menu className="h-4 w-4" aria-hidden="true" />
                )}
              </Button>
              <Link
                to="/"
                className="font-[var(--font-serif)] text-lg font-medium text-[var(--ink-primary)] md:hidden"
              >
                Mesh
              </Link>
              <SandboxStatusBar mode={sandboxMode} detail={sandboxDetail} />
            </div>

            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={(e) => toggleTheme(e.currentTarget)}
                aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
              >
                {theme === "light" ? (
                  <>
                    <Moon className="h-3.5 w-3.5" aria-hidden="true" />
                    <span className="hidden sm:inline">Dark</span>
                  </>
                ) : (
                  <>
                    <Sun className="h-3.5 w-3.5" aria-hidden="true" />
                    <span className="hidden sm:inline">Light</span>
                  </>
                )}
              </Button>
            </div>
          </header>

          {/* Mobile Drawer */}
          {mobileNavOpen && (
            <nav
              aria-label="Mobile navigation"
              className="flex flex-col gap-1 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3 md:hidden"
            >
              {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={end}
                  onClick={() => setMobileNavOpen(false)}
                  className={({ isActive }) =>
                    cn(
                      "flex items-center gap-2.5 rounded-[var(--radius-sm)] px-3 py-2 text-sm",
                      isActive
                        ? "bg-[var(--accent-subtle)] font-medium text-[var(--accent)]"
                        : "text-[var(--ink-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--ink-primary)]",
                    )
                  }
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{label}</span>
                </NavLink>
              ))}
            </nav>
          )}

          <main id="main-content" className="min-w-0 flex-1 px-4 py-6 md:px-8 md:py-8">
            {children}
          </main>
        </div>
      </div>
    </div>
  );
}
