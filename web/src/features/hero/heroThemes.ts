export type HeroThemeMode = "light" | "dark";
export type HeroGlowMode = "additive" | "tint";

/**
 * Light-mode ("paper glass") tuning constants — kept together in one place.
 * Tinted shards stay >= 4.5:1 (WCAG 2.2 AA) for every text & button colour even
 * at peak Gaussian falloff on the darkest shard (#e9e3d8).
 */
export const LIGHT_GLOW_TEAL_HEX = "#1496a8";
export const LIGHT_GLOW_VIOLET_HEX = "#8462d4";
export const LIGHT_GLOW_TINT_STRENGTH = 0.35;
export const LIGHT_GLOW_TEXT_SAFE_CAP = 0.35;
export const LIGHT_IRIDESCENCE_BASE = 0.45;
export const LIGHT_IRIDESCENCE_HOVER = 1.0;
export const LIGHT_ENV_INTENSITY_BASE = 0.85;
export const LIGHT_ENV_INTENSITY_HOVER = 1.9;
export const LIGHT_CLEARCOAT = 0.88;
export const LIGHT_CLEARCOAT_ROUGHNESS = 0.08;
export const LIGHT_SPECULAR_INTENSITY = 0.9;
export const LIGHT_ROUGHNESS = 0.32;
export const LIGHT_SHEEN_BOOST_HOVER = 0.22;

export interface HeroThemePreset {
  mode: HeroThemeMode;
  pageBg: string;
  glassColor: string;
  /** Slight per-cell tint variation so paper glass shards read distinctly. */
  cellShades: readonly [string, string, string, string, string];
  navColor: string;
  roughness: number;
  clearcoat: number;
  clearcoatRoughness: number;
  specularIntensity: number;
  iridescenceBase: number;
  iridescenceHover: number;
  envIntensityBase: number;
  envIntensityHover: number;
  sceneEnvIntensity: number;
  keyLightColor: string;
  keyLightIntensity: number;
  ambientColor: string;
  ambientIntensity: number;
  glowMode: HeroGlowMode;
  glowColor: readonly [number, number, number];
  glowColorOuter: readonly [number, number, number];
  glowStrength: number;
  glowTextSafeCap: number;
  sheenBoostHover: number;
  rimColor: string;
  rimOpacity: number;
  shadowColor: string;
  shadowOpacity: number;
  eyebrowColor: string;
  headlineTop: string;
  headlineBottom: string;
  subColor: string;
  footerColor: string;
  navLinkColor: string;
  navLinkHoverColor: string;
  navMarkBg: string;
  navMarkFg: string;
  demoTagBorder: string;
  demoTagColor: string;
  buttonBg: string;
  buttonFg: string;
  buttonHoverBg: string;
  buttonHoverFg: string;
  linkColor: string;
  linkHoverColor: string;
  sliverColor: string;
  sliverIridescence: number;
  sliverTextColor: string;
  sliverTextHoverColor: string;
  definitionsTitleColor: string;
  definitionsTermColor: string;
  definitionsBodyColor: string;
  fallbackBorder: string;
  focusRing: string;
}

function hexToRgb01(hex: string): readonly [number, number, number] {
  const clean = hex.replace("#", "");
  return [
    parseInt(clean.slice(0, 2), 16) / 255,
    parseInt(clean.slice(2, 4), 16) / 255,
    parseInt(clean.slice(4, 6), 16) / 255,
  ] as const;
}

/**
 * Dark preset preserves the Facet smoked-glass specification verbatim, with muted
 * text opacity lifted to clear WCAG 2.2 AA (>= 4.5:1) against #17171b glass.
 * Headline gradient remains exact spec: #dcdce0 -> #bdbdc3.
 */
export const DARK_HERO_THEME: HeroThemePreset = {
  mode: "dark",
  pageBg: "#050507",
  glassColor: "#17171b",
  cellShades: ["#17171b", "#17171b", "#17171b", "#17171b", "#17171b"],
  navColor: "#17171b",
  roughness: 0.36,
  clearcoat: 0.7,
  clearcoatRoughness: 0.12,
  specularIntensity: 0.7,
  iridescenceBase: 0.55,
  iridescenceHover: 1.0,
  envIntensityBase: 1.0,
  envIntensityHover: 1.9,
  sceneEnvIntensity: 0.42,
  keyLightColor: "#dce8ff",
  keyLightIntensity: 2.2,
  ambientColor: "#1a1d26",
  ambientIntensity: 0.35,
  glowMode: "additive",
  glowColor: [0.42, 0.37, 0.62],
  glowColorOuter: [0.42, 0.37, 0.62],
  glowStrength: 0.16,
  glowTextSafeCap: 0.16,
  sheenBoostHover: 0.0,
  rimColor: "#8b92a8",
  rimOpacity: 0.32,
  shadowColor: "#000000",
  shadowOpacity: 0.0,
  eyebrowColor: "#94949c",
  headlineTop: "#dcdce0",
  headlineBottom: "#bdbdc3",
  subColor: "#b8b8c0",
  footerColor: "#8f8f98",
  navLinkColor: "#b3b3bc",
  navLinkHoverColor: "#f2f2f5",
  navMarkBg: "#f2f2f4",
  navMarkFg: "#111114",
  demoTagBorder: "#565662",
  demoTagColor: "#b8b8c0",
  buttonBg: "#f2f2f4",
  buttonFg: "#111114",
  buttonHoverBg: "#36d67e",
  buttonHoverFg: "#062112",
  linkColor: "#e4e4e8",
  linkHoverColor: "#ffffff",
  sliverColor: "#17171b",
  sliverIridescence: 0.35,
  sliverTextColor: "#f4f4f6",
  sliverTextHoverColor: "#b9abff",
  definitionsTitleColor: "#ffffff",
  definitionsTermColor: "#ffffff",
  definitionsBodyColor: "#b4b4bc",
  fallbackBorder: "#34343e",
  focusRing: "#b9abff",
};

/**
 * Light "paper glass" preset drawn from Mesh's warm off-white lab-notebook tokens.
 * Uses surface tinting (mineral-teal core fading to soft violet) and boosted
 * thin-film iridescence so cursor glow and hover sheen stay clearly visible on
 * pale shards while preserving WCAG 2.2 AA contrast under peak glow.
 */
export const LIGHT_HERO_THEME: HeroThemePreset = {
  mode: "light",
  pageBg: "#f7f4ee",
  glassColor: "#f3efe7",
  cellShades: ["#fcfbf8", "#efeae1", "#f4f0e8", "#e9e3d8", "#f7f3ec"],
  navColor: "#f8f5ef",
  roughness: LIGHT_ROUGHNESS,
  clearcoat: LIGHT_CLEARCOAT,
  clearcoatRoughness: LIGHT_CLEARCOAT_ROUGHNESS,
  specularIntensity: LIGHT_SPECULAR_INTENSITY,
  iridescenceBase: LIGHT_IRIDESCENCE_BASE,
  iridescenceHover: LIGHT_IRIDESCENCE_HOVER,
  envIntensityBase: LIGHT_ENV_INTENSITY_BASE,
  envIntensityHover: LIGHT_ENV_INTENSITY_HOVER,
  sceneEnvIntensity: 0.44,
  keyLightColor: "#fffdf8",
  keyLightIntensity: 1.75,
  ambientColor: "#e8e2d6",
  ambientIntensity: 0.85,
  glowMode: "tint",
  glowColor: hexToRgb01(LIGHT_GLOW_TEAL_HEX),
  glowColorOuter: hexToRgb01(LIGHT_GLOW_VIOLET_HEX),
  glowStrength: LIGHT_GLOW_TINT_STRENGTH,
  glowTextSafeCap: LIGHT_GLOW_TEXT_SAFE_CAP,
  sheenBoostHover: LIGHT_SHEEN_BOOST_HOVER,
  rimColor: "#3e434a",
  rimOpacity: 0.34,
  shadowColor: "#2a241b",
  shadowOpacity: 0.16,
  eyebrowColor: "#4a5058",
  headlineTop: "#1d2024",
  headlineBottom: "#30363e",
  subColor: "#3d434b",
  footerColor: "#4a5058",
  navLinkColor: "#3e444c",
  navLinkHoverColor: "#1d2024",
  navMarkBg: "#1d2024",
  navMarkFg: "#fcfbf8",
  demoTagBorder: "#877f71",
  demoTagColor: "#3e444c",
  buttonBg: "#1d2024",
  buttonFg: "#fcfbf8",
  buttonHoverBg: "#18586b",
  buttonHoverFg: "#ffffff",
  linkColor: "#18586b",
  linkHoverColor: "#124453",
  sliverColor: "#ece6db",
  sliverIridescence: 0.55,
  sliverTextColor: "#1d2024",
  sliverTextHoverColor: "#18586b",
  definitionsTitleColor: "#1d2024",
  definitionsTermColor: "#1d2024",
  definitionsBodyColor: "#3f454d",
  fallbackBorder: "#c8c0b0",
  focusRing: "#18586b",
};

export const HERO_THEMES: Record<HeroThemeMode, HeroThemePreset> = {
  light: LIGHT_HERO_THEME,
  dark: DARK_HERO_THEME,
};
