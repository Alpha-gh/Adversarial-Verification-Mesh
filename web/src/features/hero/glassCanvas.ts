import { HERO_CONTENT } from "./heroContent";
import type { HeroThemePreset } from "./heroThemes";

export interface PanelDrawOptions {
  panelW: number;
  panelH: number;
  scale: number;
  theme: HeroThemePreset;
  hoverCta: boolean;
  hoverLink: boolean;
}

export interface PanelLayoutMetrics {
  panelW: number;
  panelH: number;
  padX: number;
  eyebrowY: number;
  eyebrowSize: number;
  headlineTopY: number;
  headlineSize: number;
  lineHeight: number;
  subStartY: number;
  subSize: number;
  ctaRect: { x: number; y: number; w: number; h: number };
  linkRect: { x: number; y: number; w: number; h: number };
  ctaFontSize: number;
  footerY: number;
  footerSize: number;
}

/**
 * Render the entire hero panel content onto an offscreen canvas (DPR >= 1.5)
 * so every shard carries its exact slice of the printed typography and UI.
 */
export function drawHeroPanelCanvas(
  canvas: HTMLCanvasElement,
  opts: PanelDrawOptions,
): PanelLayoutMetrics {
  const { panelW, panelH, scale: S, theme, hoverCta, hoverLink } = opts;
  const dpr = Math.max(1.5, Math.min(2, window.devicePixelRatio || 1.5));
  canvas.width = Math.max(1, Math.round(panelW * dpr));
  canvas.height = Math.max(1, Math.round(panelH * dpr));

  const portrait = panelH > panelW;
  const padX = Math.max(32, panelW * 0.056);
  const eyebrowY = portrait ? panelH * 0.072 : panelH * 0.145;
  const eyebrowSize = Math.max(10, portrait ? 11 : 12.5 * S);
  const headlineSize = portrait
    ? Math.min(panelW * 0.095, panelH * 0.078)
    : Math.min(panelW * 0.072, panelH * 0.185);
  const lineHeight = headlineSize * 0.99;
  const headlineTopY = portrait ? panelH * 0.105 : panelH * 0.24;
  const subSize = portrait
    ? Math.max(13, Math.min(panelW * 0.022, 16))
    : Math.max(13, Math.min(panelW * 0.0155, 22 * S));
  const subStartY = portrait
    ? headlineTopY + lineHeight * 2 + 24
    : headlineTopY + lineHeight * 2 + Math.max(22, 34 * S);
  const ctaW = Math.max(128, portrait ? 148 : 168 * S);
  const ctaH = Math.max(38, portrait ? 42 : 46 * S);
  const ctaX = padX;
  const ctaY = portrait
    ? subStartY + HERO_CONTENT.sub.length * subSize * 1.48 + 20
    : subStartY + HERO_CONTENT.sub.length * subSize * 1.48 + Math.max(24, 34 * S);
  const ctaFontSize = Math.max(12.5, portrait ? 13.5 : 14.5 * S);
  const footerSize = Math.max(10.5, 12.5 * S);
  const footerY = panelH - Math.max(20, 28 * S);

  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return {
      panelW,
      panelH,
      padX,
      eyebrowY,
      eyebrowSize,
      headlineTopY,
      headlineSize,
      lineHeight,
      subStartY,
      subSize,
      ctaRect: { x: ctaX, y: ctaY, w: ctaW, h: ctaH },
      linkRect: { x: ctaX + ctaW + Math.max(22, 30 * S), y: ctaY, w: 160, h: ctaH },
      ctaFontSize,
      footerY,
      footerSize,
    };
  }

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, panelW, panelH);

  // Eyebrow
  ctx.font = `500 ${eyebrowSize}px "Inter", system-ui, sans-serif`;
  ctx.fillStyle = theme.eyebrowColor;
  ctx.textBaseline = "alphabetic";
  drawSpacedText(ctx, HERO_CONTENT.eyebrow, padX, eyebrowY, eyebrowSize * 0.2);

  // Headline ("Paper numbers," / "checked by code.")
  ctx.font = `500 ${headlineSize}px "Inter", system-ui, sans-serif`;
  const grad = ctx.createLinearGradient(0, headlineTopY, 0, headlineTopY + lineHeight * 2);
  grad.addColorStop(0, theme.headlineTop);
  grad.addColorStop(1, theme.headlineBottom);
  ctx.fillStyle = grad;

  HERO_CONTENT.headline.forEach((line, idx) => {
    const y = headlineTopY + idx * lineHeight + headlineSize * 0.88;
    drawSpacedText(ctx, line, padX, y, -headlineSize * 0.042);
  });

  // Two-line sub
  ctx.font = `400 ${subSize}px "Inter", system-ui, sans-serif`;
  ctx.fillStyle = theme.subColor;
  HERO_CONTENT.sub.forEach((line, idx) => {
    ctx.fillText(line, padX, subStartY + idx * subSize * 1.48);
  });

  // CTA Pill ("Check a paper")
  const ctaRadius = Math.max(6, 7 * S);
  ctx.beginPath();
  roundRectPath(ctx, ctaX, ctaY, ctaW, ctaH, ctaRadius);
  ctx.fillStyle = hoverCta ? theme.buttonHoverBg : theme.buttonBg;
  ctx.fill();

  ctx.font = `500 ${ctaFontSize}px "Inter", system-ui, sans-serif`;
  ctx.fillStyle = hoverCta ? theme.buttonHoverFg : theme.buttonFg;
  ctx.textBaseline = "middle";
  ctx.textAlign = "center";
  ctx.fillText(HERO_CONTENT.primaryCta.label, ctaX + ctaW / 2, ctaY + ctaH / 2 + 0.5);

  // Shatter link ("How verdicts work →")
  ctx.textAlign = "left";
  ctx.font = `500 ${ctaFontSize}px "Inter", system-ui, sans-serif`;
  const linkX = ctaX + ctaW + Math.max(22, 30 * S);
  const linkW = ctx.measureText(HERO_CONTENT.shatterLink).width;
  const linkY = ctaY + ctaH / 2 + 0.5;
  ctx.fillStyle = hoverLink ? theme.linkHoverColor : theme.linkColor;
  ctx.fillText(HERO_CONTENT.shatterLink, linkX, linkY);
  if (hoverLink) {
    ctx.strokeStyle = theme.linkHoverColor;
    ctx.lineWidth = 1.25;
    ctx.beginPath();
    ctx.moveTo(linkX, linkY + ctaFontSize * 0.55);
    ctx.lineTo(linkX + linkW, linkY + ctaFontSize * 0.55);
    ctx.stroke();
  }

  // Footer texts
  ctx.font = `400 ${footerSize}px "Inter", system-ui, sans-serif`;
  ctx.fillStyle = theme.footerColor;
  ctx.textBaseline = "alphabetic";
  ctx.textAlign = "left";
  ctx.fillText(HERO_CONTENT.footerLeft, padX, footerY);
  ctx.textAlign = "right";
  ctx.fillText(HERO_CONTENT.footerRight, panelW - padX, footerY);

  return {
    panelW,
    panelH,
    padX,
    eyebrowY,
    eyebrowSize,
    headlineTopY,
    headlineSize,
    lineHeight,
    subStartY,
    subSize,
    ctaRect: { x: ctaX, y: ctaY, w: ctaW, h: ctaH },
    linkRect: { x: linkX, y: ctaY, w: linkW, h: ctaH },
    ctaFontSize,
    footerY,
    footerSize,
  };
}

function drawSpacedText(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  tracking: number,
): void {
  if (Math.abs(tracking) < 0.05) {
    ctx.fillText(text, x, y);
    return;
  }
  let cursorX = x;
  for (const ch of text) {
    ctx.fillText(ch, cursorX, y);
    cursorX += ctx.measureText(ch).width + tracking;
  }
}

function roundRectPath(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.moveTo(x + rad, y);
  ctx.arcTo(x + w, y, x + w, y + h, rad);
  ctx.arcTo(x + w, y + h, x, y + h, rad);
  ctx.arcTo(x, y + h, x, y, rad);
  ctx.arcTo(x, y, x + w, y, rad);
  ctx.closePath();
}
