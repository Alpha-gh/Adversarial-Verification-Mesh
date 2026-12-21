/**
 * Pure geometry helpers for the 5-shard Facet cut pattern, inset rounded polygons,
 * sine drift, cursor push, portrait transposition, and 4-corner homography matrix3d.
 */

export interface Point2D {
  x: number;
  y: number;
}

export interface CutPoints {
  tAB: Point2D;
  tBC: Point2D;
  tCE: Point2D;
  bAD: Point2D;
  bDE: Point2D;
  j0: Point2D;
  j1: Point2D;
  j2: Point2D;
}

const BASE_CUT = {
  tAB: 0.22,
  tBC: 0.515,
  tCE: 0.84,
  bAD: 0.34,
  bDE: 0.865,
  j0: { x: 0.385, y: 0.72 },
  j1: { x: 0.48, y: 0.62 },
  j2: { x: 0.716, y: 0.49 },
} as const;

const DRIFT_SPEC = {
  tAB: { ampX: 0.03, period: 13.7, phase: 0.4 },
  tBC: { ampX: 0.03, period: 17.3, phase: 1.9 },
  tCE: { ampX: 0.03, period: 11.9, phase: 3.1 },
  bAD: { ampX: 0.03, period: 15.1, phase: 2.3 },
  bDE: { ampX: 0.03, period: 19.2, phase: 4.7 },
  j0: { ampX: 0.03, ampY: 0.05, px: 14.3, py: 18.1, phx: 0.8, phy: 2.6 },
  j1: { ampX: 0.03, ampY: 0.05, px: 12.1, py: 16.4, phx: 3.7, phy: 1.2 },
  j2: { ampX: 0.03, ampY: 0.05, px: 16.8, py: 10.9, phx: 5.1, phy: 4.0 },
} as const;

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function pushAway(p: Point2D, cursor: Point2D | null, pushY: boolean): Point2D {
  if (!cursor) {
    return p;
  }
  const dx = p.x - cursor.x;
  const dy = p.y - cursor.y;
  const dist = Math.hypot(dx, dy);
  if (dist < 1e-4 || dist >= 0.6) {
    return p;
  }
  const falloff = (1 - dist / 0.6) * 0.05;
  return {
    x: p.x + (dx / dist) * falloff,
    y: pushY ? p.y + (dy / dist) * falloff : p.y,
  };
}

/**
 * Compute live normalized cut coordinates (0..1, x right, y down) with slow sine drift
 * and cursor repulsion so the cell under the pointer subtly grows.
 */
export function computeCutPoints(elapsedS: number, cursorNorm: Point2D | null): CutPoints {
  const twoPi = Math.PI * 2;
  const drift1 = (s: { ampX: number; period: number; phase: number }) =>
    Math.sin((twoPi * elapsedS) / s.period + s.phase) * s.ampX;

  const tAB = pushAway({ x: BASE_CUT.tAB + drift1(DRIFT_SPEC.tAB), y: 0 }, cursorNorm, false);
  const tBC = pushAway({ x: BASE_CUT.tBC + drift1(DRIFT_SPEC.tBC), y: 0 }, cursorNorm, false);
  const tCE = pushAway({ x: BASE_CUT.tCE + drift1(DRIFT_SPEC.tCE), y: 0 }, cursorNorm, false);
  const bAD = pushAway({ x: BASE_CUT.bAD + drift1(DRIFT_SPEC.bAD), y: 1 }, cursorNorm, false);
  const bDE = pushAway({ x: BASE_CUT.bDE + drift1(DRIFT_SPEC.bDE), y: 1 }, cursorNorm, false);

  const j0Raw = {
    x: BASE_CUT.j0.x + Math.sin((twoPi * elapsedS) / DRIFT_SPEC.j0.px + DRIFT_SPEC.j0.phx) * DRIFT_SPEC.j0.ampX,
    y: BASE_CUT.j0.y + Math.sin((twoPi * elapsedS) / DRIFT_SPEC.j0.py + DRIFT_SPEC.j0.phy) * DRIFT_SPEC.j0.ampY,
  };
  const j1Raw = {
    x: BASE_CUT.j1.x + Math.sin((twoPi * elapsedS) / DRIFT_SPEC.j1.px + DRIFT_SPEC.j1.phx) * DRIFT_SPEC.j1.ampX,
    y: BASE_CUT.j1.y + Math.sin((twoPi * elapsedS) / DRIFT_SPEC.j1.py + DRIFT_SPEC.j1.phy) * DRIFT_SPEC.j1.ampY,
  };
  const j2Raw = {
    x: BASE_CUT.j2.x + Math.sin((twoPi * elapsedS) / DRIFT_SPEC.j2.px + DRIFT_SPEC.j2.phx) * DRIFT_SPEC.j2.ampX,
    y: BASE_CUT.j2.y + Math.sin((twoPi * elapsedS) / DRIFT_SPEC.j2.py + DRIFT_SPEC.j2.phy) * DRIFT_SPEC.j2.ampY,
  };

  const j0 = pushAway(j0Raw, cursorNorm, true);
  const j1 = pushAway(j1Raw, cursorNorm, true);
  const j2 = pushAway(j2Raw, cursorNorm, true);

  // Enforce safe ordering so polygons never self-intersect.
  const tABx = clamp(tAB.x, 0.12, 0.36);
  const tBCx = clamp(tBC.x, tABx + 0.16, 0.68);
  const tCEx = clamp(tCE.x, tBCx + 0.14, 0.92);
  const bADx = clamp(bAD.x, 0.2, 0.55);
  const bDEx = clamp(bDE.x, bADx + 0.22, 0.94);

  return {
    tAB: { x: tABx, y: 0 },
    tBC: { x: tBCx, y: 0 },
    tCE: { x: tCEx, y: 0 },
    bAD: { x: bADx, y: 1 },
    bDE: { x: bDEx, y: 1 },
    j0: { x: clamp(j0.x, 0.26, 0.46), y: clamp(j0.y, 0.58, 0.84) },
    j1: { x: clamp(j1.x, 0.42, 0.6), y: clamp(j1.y, 0.45, 0.72) },
    j2: { x: clamp(j2.x, 0.62, 0.82), y: clamp(j2.y, 0.34, 0.62) },
  };
}

/**
 * Return the 5 shard polygons in panel pixel coordinates (y down, origin top-left).
 * Transposes on portrait screens so the hero cell sits on top.
 */
export function buildCellPolygons(
  panelW: number,
  panelH: number,
  pts: CutPoints,
  portrait: boolean,
): Point2D[][] {
  const tl = { x: 0, y: 0 };
  const tr = { x: 1, y: 0 };
  const br = { x: 1, y: 1 };
  const bl = { x: 0, y: 1 };

  const rawCells: Point2D[][] = [
    [tl, pts.tAB, pts.j0, pts.bAD, bl], // A (hero)
    [pts.tAB, pts.tBC, pts.j1, pts.j0], // B
    [pts.tBC, pts.tCE, pts.j2, pts.j1], // C
    [pts.j0, pts.j1, pts.j2, pts.bDE, pts.bAD], // D
    [pts.tCE, tr, br, pts.bDE, pts.j2], // E
  ];

  return rawCells.map((cell) =>
    cell.map((p) =>
      portrait
        ? { x: p.y * panelW, y: p.x * panelH }
        : { x: p.x * panelW, y: p.y * panelH },
    ),
  );
}

/**
 * Inset a clockwise convex polygon (y down) inward by ``distance`` px so adjacent
 * shards sit cleanly separated by ``2 * distance``.
 */
export function insetPolygon(poly: readonly Point2D[], distance: number): Point2D[] {
  const n = poly.length;
  if (n < 3 || distance <= 0) {
    return poly.map((p) => ({ ...p }));
  }

  // Signed area in y-down screen coords (positive = clockwise).
  let area = 0;
  for (let i = 0; i < n; i++) {
    const a = poly[i]!;
    const b = poly[(i + 1) % n]!;
    area += a.x * b.y - b.x * a.y;
  }
  const sign = area >= 0 ? 1 : -1;

  const lines: Array<{ px: number; py: number; dx: number; dy: number }> = [];
  for (let i = 0; i < n; i++) {
    const a = poly[i]!;
    const b = poly[(i + 1) % n]!;
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const len = Math.hypot(dx, dy) || 1;
    // Inward normal for clockwise polygon in y-down space is (-dy, dx).
    const nx = (-dy / len) * sign;
    const ny = (dx / len) * sign;
    lines.push({
      px: a.x + nx * distance,
      py: a.y + ny * distance,
      dx: dx / len,
      dy: dy / len,
    });
  }

  const out: Point2D[] = [];
  for (let i = 0; i < n; i++) {
    const l1 = lines[(i + n - 1) % n]!;
    const l2 = lines[i]!;
    const det = l1.dx * l2.dy - l1.dy * l2.dx;
    if (Math.abs(det) < 1e-6) {
      out.push({ x: l2.px, y: l2.py });
      continue;
    }
    const rx = l2.px - l1.px;
    const ry = l2.py - l1.py;
    const t = (rx * l2.dy - ry * l2.dx) / det;
    out.push({ x: l1.px + t * l1.dx, y: l1.py + t * l1.dy });
  }
  return out;
}

/**
 * Solve the 2D projective homography mapping source rectangle (0,0)-(w,h) to four
 * projected viewport corners [TL, TR, BR, BL], returning a CSS ``matrix3d(...)`` string.
 */
export function computeHomographyMatrix3d(
  w: number,
  h: number,
  corners: readonly [Point2D, Point2D, Point2D, Point2D],
): string {
  const [p0, p1, p2, p3] = corners;
  const src: readonly Point2D[] = [
    { x: 0, y: 0 },
    { x: w, y: 0 },
    { x: w, y: h },
    { x: 0, y: h },
  ];
  const dst: readonly Point2D[] = [p0, p1, p2, p3];

  // Build 8x8 linear system Ah = b for projective transform with h33 = 1.
  const A: number[][] = [];
  const b: number[] = [];
  for (let i = 0; i < 4; i++) {
    const s = src[i]!;
    const d = dst[i]!;
    A.push([s.x, s.y, 1, 0, 0, 0, -s.x * d.x, -s.y * d.x]);
    b.push(d.x);
    A.push([0, 0, 0, s.x, s.y, 1, -s.x * d.y, -s.y * d.y]);
    b.push(d.y);
  }

  // Gaussian elimination with partial pivoting.
  const M = A.map((row, i) => [...row, b[i]!]);
  for (let col = 0; col < 8; col++) {
    let pivotRow = col;
    for (let r = col + 1; r < 8; r++) {
      if (Math.abs(M[r]![col]!) > Math.abs(M[pivotRow]![col]!)) {
        pivotRow = r;
      }
    }
    const tmp = M[col]!;
    M[col] = M[pivotRow]!;
    M[pivotRow] = tmp;

    const pivot = M[col]![col]!;
    if (Math.abs(pivot) < 1e-10) {
      return "matrix3d(1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1)";
    }
    for (let j = col; j <= 8; j++) {
      M[col]![j] = M[col]![j]! / pivot;
    }
    for (let r = 0; r < 8; r++) {
      if (r === col) {
        continue;
      }
      const factor = M[r]![col]!;
      for (let j = col; j <= 8; j++) {
        M[r]![j] = M[r]![j]! - factor * M[col]![j]!;
      }
    }
  }

  const h0 = M[0]![8]!;
  const h1 = M[1]![8]!;
  const h2 = M[2]![8]!;
  const h3 = M[3]![8]!;
  const h4 = M[4]![8]!;
  const h5 = M[5]![8]!;
  const h6 = M[6]![8]!;
  const h7 = M[7]![8]!;

  // Column-major 4x4 matrix3d for CSS transform.
  const vals = [h0, h3, 0, h6, h1, h4, 0, h7, 0, 0, 1, 0, h2, h5, 0, 1];
  return `matrix3d(${vals.map((v) => v.toFixed(6)).join(",")})`;
}
