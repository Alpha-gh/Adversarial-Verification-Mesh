import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { flushSync } from "react-dom";

export type ThemeMode = "light" | "dark";
export type ThemeTransitionOrigin =
  | HTMLElement
  | { x: number; y: number }
  | null
  | undefined;

type ThemeSyncListener = (next: ThemeMode) => void;

interface ThemeContextValue {
  theme: ThemeMode;
  setTheme: (mode: ThemeMode, origin?: ThemeTransitionOrigin) => void;
  toggleTheme: (origin?: ThemeTransitionOrigin) => void;
  registerThemeSync: (listener: ThemeSyncListener) => () => void;
}

interface ViewTransitionLike {
  ready: Promise<void>;
  finished: Promise<void>;
}

const STORAGE_KEY = "mesh-theme";
const WAVE_DURATION_MS = 700;
const WAVE_EASING = "cubic-bezier(0.16, 1, 0.3, 1)";
const ThemeContext = createContext<ThemeContextValue | null>(null);

function readInitialTheme(): ThemeMode {
  if (typeof window === "undefined") {
    return "light";
  }
  const attr = document.documentElement.getAttribute("data-theme");
  if (attr === "light" || attr === "dark") {
    return attr;
  }
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === "light" || stored === "dark") {
      return stored;
    }
  } catch {
    // Ignore storage errors in restricted contexts.
  }
  return "light";
}

function resolveOriginPoint(origin: ThemeTransitionOrigin): { x: number; y: number } {
  if (origin && "getBoundingClientRect" in origin) {
    const rect = origin.getBoundingClientRect();
    return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
  }
  if (origin && typeof origin.x === "number" && typeof origin.y === "number") {
    return origin;
  }
  return { x: window.innerWidth / 2, y: window.innerHeight / 2 };
}

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || !window.matchMedia) {
    return true;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<ThemeMode>(readInitialTheme);
  const listenersRef = useRef(new Set<ThemeSyncListener>());
  const themeRef = useRef<ThemeMode>(theme);
  themeRef.current = theme;

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      window.localStorage.setItem(STORAGE_KEY, theme);
    } catch {
      // Ignore storage errors in restricted contexts.
    }
  }, [theme]);

  const registerThemeSync = useCallback((listener: ThemeSyncListener) => {
    listenersRef.current.add(listener);
    return () => {
      listenersRef.current.delete(listener);
    };
  }, []);

  const applyThemeWithSync = useCallback((next: ThemeMode) => {
    document.documentElement.setAttribute("data-theme", next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Ignore storage errors.
    }
    themeRef.current = next;
    setThemeState(next);
    // Notify mounted WebGL hero synchronously so view-transition captures the new pixels.
    for (const listener of listenersRef.current) {
      listener(next);
    }
  }, []);

  const setTheme = useCallback(
    (next: ThemeMode, origin?: ThemeTransitionOrigin) => {
      if (next === themeRef.current) {
        return;
      }

      const startViewTransition = (
        document as Document & {
          startViewTransition?: (update: () => void) => ViewTransitionLike;
        }
      ).startViewTransition;

      if (
        typeof startViewTransition !== "function" ||
        prefersReducedMotion()
      ) {
        applyThemeWithSync(next);
        return;
      }

      const { x, y } = resolveOriginPoint(origin);
      const endRadius = Math.hypot(
        Math.max(x, window.innerWidth - x),
        Math.max(y, window.innerHeight - y),
      );

      let transition: ViewTransitionLike;
      try {
        transition = startViewTransition.call(document, () => {
          flushSync(() => {
            applyThemeWithSync(next);
          });
        });
      } catch {
        applyThemeWithSync(next);
        return;
      }

      void transition.ready
        .then(() => {
          document.documentElement.animate(
            {
              clipPath: [
                `circle(0px at ${x}px ${y}px)`,
                `circle(${endRadius}px at ${x}px ${y}px)`,
              ],
            },
            {
              duration: WAVE_DURATION_MS,
              easing: WAVE_EASING,
              pseudoElement: "::view-transition-new(root)",
            },
          );
        })
        .catch(() => {
          // Transition aborted/skipped cleanly; new theme is already applied.
        });
    },
    [applyThemeWithSync],
  );

  const toggleTheme = useCallback(
    (origin?: ThemeTransitionOrigin) => {
      setTheme(themeRef.current === "light" ? "dark" : "light", origin);
    },
    [setTheme],
  );

  const value: ThemeContextValue = {
    theme,
    setTheme,
    toggleTheme,
    registerThemeSync,
  };

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) {
    throw new Error("useTheme must be used within ThemeProvider");
  }
  return ctx;
}
