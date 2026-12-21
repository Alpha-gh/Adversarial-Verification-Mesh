import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { drawHeroPanelCanvas, type PanelLayoutMetrics } from "./glassCanvas";
import {
  buildCellPolygons,
  computeCutPoints,
  computeHomographyMatrix3d,
  insetPolygon,
  type Point2D,
} from "./glassGeometry";
import type { HeroThemePreset } from "./heroThemes";

export interface GlassSceneCallbacks {
  onPanelTransform: (matrix3d: string) => void;
  onPanelLayout: (layout: PanelLayoutMetrics) => void;
  onNavRect: (rect: { x: number; y: number; w: number; h: number }) => void;
  onSliverScreenPos: (center: { x: number; y: number; scale: number; visible: boolean }) => void;
}

interface ShardPiece {
  id: number;
  group: THREE.Group;
  glassMesh: THREE.Mesh;
  glassMat: THREE.MeshPhysicalMaterial;
  textMesh: THREE.Mesh | null;
  rimLine: THREE.LineLoop | null;
  shadowMesh: THREE.Mesh | null;
  centroid: THREE.Vector2;
  hoverZ: number;
  hoverZVel: number;
  tipX: number;
  tipXVel: number;
  tipY: number;
  tipYVel: number;
  hoverFactor: number;
  hovered: boolean;
  // Shatter kinematics
  shatterDir: THREE.Vector3;
  shatterAxis: THREE.Vector3;
  shatterAngle: number;
  shatterDelay: number;
  glowUniforms: {
    uCursor: { value: THREE.Vector3 };
    uGlowStrength: { value: number };
    uGlowTextSafeCap: { value: number };
    uGlowColor: { value: THREE.Color };
    uGlowColorOuter: { value: THREE.Color };
    uGlowRadius: { value: number };
    uGlowMode: { value: number };
    uHoverFactor: { value: number };
    uSheenBoost: { value: number };
  };
}

type SceneMode = "enter" | "idle" | "shatter" | "definitions" | "reassemble";

const SHATTER_DURATION = 0.72;
const REBUILD_INTERVAL = 1 / 45;
const SPRING_K = 170;
const SPRING_C = 19;

function easeInCubic(t: number): number {
  return t * t * t;
}

function easeOutBack(t: number): number {
  const c1 = 1.70158;
  const c3 = c1 + 1;
  return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
}

function roundedPolygonShape(pts: readonly Point2D[], radius: number): THREE.Shape {
  const shape = new THREE.Shape();
  const n = pts.length;
  if (n < 3) {
    return shape;
  }
  for (let i = 0; i < n; i++) {
    const prev = pts[(i + n - 1) % n]!;
    const curr = pts[i]!;
    const next = pts[(i + 1) % n]!;

    const v1x = prev.x - curr.x;
    const v1y = prev.y - curr.y;
    const v2x = next.x - curr.x;
    const v2y = next.y - curr.y;
    const l1 = Math.hypot(v1x, v1y) || 1;
    const l2 = Math.hypot(v2x, v2y) || 1;
    const r = Math.min(radius, l1 * 0.42, l2 * 0.42);

    const p1x = curr.x + (v1x / l1) * r;
    const p1y = curr.y + (v1y / l1) * r;
    const p2x = curr.x + (v2x / l2) * r;
    const p2y = curr.y + (v2y / l2) * r;

    if (i === 0) {
      shape.moveTo(p1x, p1y);
    } else {
      shape.lineTo(p1x, p1y);
    }
    shape.quadraticCurveTo(curr.x, curr.y, p2x, p2y);
  }
  shape.closePath();
  return shape;
}

function rectPolygon(x: number, y: number, w: number, h: number): Point2D[] {
  return [
    { x, y },
    { x: x + w, y },
    { x: x + w, y: y + h },
    { x, y: y + h },
  ];
}

function makeGlowUniforms(theme: HeroThemePreset, S: number) {
  const inner = new THREE.Color();
  const outer = new THREE.Color();
  if (theme.glowMode === "tint") {
    inner.setRGB(...theme.glowColor, THREE.SRGBColorSpace);
    outer.setRGB(...theme.glowColorOuter, THREE.SRGBColorSpace);
  } else {
    inner.setRGB(...theme.glowColor);
    outer.setRGB(...theme.glowColorOuter);
  }
  return {
    uCursor: { value: new THREE.Vector3(0, 0, 0) },
    uGlowStrength: { value: 0 },
    uGlowTextSafeCap: { value: theme.glowTextSafeCap },
    uGlowColor: { value: inner },
    uGlowColorOuter: { value: outer },
    uGlowRadius: { value: Math.max(120, 300 * S) },
    uGlowMode: { value: theme.glowMode === "tint" ? 1.0 : 0.0 },
    uHoverFactor: { value: 0 },
    uSheenBoost: { value: theme.sheenBoostHover },
  };
}

function createGlassMaterial(
  colorHex: string,
  theme: HeroThemePreset,
  glowUniforms: ShardPiece["glowUniforms"],
  isSliver = false,
): THREE.MeshPhysicalMaterial {
  const mat = new THREE.MeshPhysicalMaterial({
    color: new THREE.Color(colorHex),
    roughness: theme.roughness,
    metalness: 0.05,
    clearcoat: theme.clearcoat,
    clearcoatRoughness: theme.clearcoatRoughness,
    specularIntensity: theme.specularIntensity,
    iridescence: isSliver ? theme.sliverIridescence : theme.iridescenceBase,
    iridescenceIOR: 1.3,
    iridescenceThicknessRange: [250, 650],
    envMapIntensity: theme.envIntensityBase,
  });

  if (!isSliver) {
    mat.onBeforeCompile = (shader) => {
      shader.uniforms.uCursor = glowUniforms.uCursor;
      shader.uniforms.uGlowStrength = glowUniforms.uGlowStrength;
      shader.uniforms.uGlowTextSafeCap = glowUniforms.uGlowTextSafeCap;
      shader.uniforms.uGlowColor = glowUniforms.uGlowColor;
      shader.uniforms.uGlowColorOuter = glowUniforms.uGlowColorOuter;
      shader.uniforms.uGlowRadius = glowUniforms.uGlowRadius;
      shader.uniforms.uGlowMode = glowUniforms.uGlowMode;
      shader.uniforms.uHoverFactor = glowUniforms.uHoverFactor;
      shader.uniforms.uSheenBoost = glowUniforms.uSheenBoost;

      shader.vertexShader = shader.vertexShader
        .replace(
          "#include <common>",
          "#include <common>\nvarying vec3 vMeshWorldPos;\nvarying vec3 vMeshWorldNormal;",
        )
        .replace(
          "#include <worldpos_vertex>",
          `#include <worldpos_vertex>
vMeshWorldPos = (modelMatrix * vec4(transformed, 1.0)).xyz;
vMeshWorldNormal = normalize(mat3(modelMatrix) * objectNormal);`,
        );

      shader.fragmentShader = shader.fragmentShader
        .replace(
          "#include <common>",
          `#include <common>
uniform vec3 uCursor;
uniform float uGlowStrength;
uniform float uGlowTextSafeCap;
uniform vec3 uGlowColor;
uniform vec3 uGlowColorOuter;
uniform float uGlowRadius;
uniform float uGlowMode;
uniform float uHoverFactor;
uniform float uSheenBoost;
varying vec3 vMeshWorldPos;
varying vec3 vMeshWorldNormal;`,
        )
        .replace(
          "#include <color_fragment>",
          `#include <color_fragment>
if (uGlowMode > 0.5) {
  float dTint = distance(vMeshWorldPos.xy, uCursor.xy);
  float rNorm = clamp(dTint / max(uGlowRadius, 1.0), 0.0, 1.0);
  float tintFalloff = exp(-1.6 * pow(dTint / max(uGlowRadius, 1.0), 2.0));
  vec3 tintGrad = mix(uGlowColor, uGlowColorOuter, smoothstep(0.08, 0.65, rNorm));
  float effectiveTint = min(uGlowStrength, uGlowTextSafeCap) * tintFalloff;
  // Angle-dependent dichroic green/violet hover sheen on pale paper glass.
  float ndot = clamp(vMeshWorldNormal.x * 0.55 + vMeshWorldNormal.y * 0.45 + 0.5, 0.0, 1.0);
  vec3 sheenGreen = vec3(0.20, 0.74, 0.54);
  vec3 sheenViolet = vec3(0.56, 0.40, 0.94);
  vec3 dichroic = mix(sheenGreen, sheenViolet, smoothstep(0.15, 0.85, ndot));
  diffuseColor.rgb = mix(diffuseColor.rgb, tintGrad, clamp(effectiveTint, 0.0, 0.40));
  diffuseColor.rgb = mix(diffuseColor.rgb, dichroic, clamp(uHoverFactor * uSheenBoost, 0.0, 0.24));
}`,
        )
        .replace(
          "#include <emissivemap_fragment>",
          `#include <emissivemap_fragment>
if (uGlowMode <= 0.5) {
  float dCursor = distance(vMeshWorldPos.xy, uCursor.xy);
  float glowFalloff = exp(-1.6 * pow(dCursor / max(uGlowRadius, 1.0), 2.0));
  totalEmissiveRadiance += uGlowColor * uGlowStrength * glowFalloff;
}`,
        );
    };
  }
  return mat;
}

export class GlassHeroScene {
  private readonly container: HTMLElement;
  private readonly callbacks: GlassSceneCallbacks;
  private theme: HeroThemePreset;

  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene: THREE.Scene;
  private readonly camera: THREE.PerspectiveCamera;
  private readonly pmrem: THREE.PMREMGenerator;
  private readonly envRT: THREE.WebGLRenderTarget;
  private readonly keyLight: THREE.DirectionalLight;
  private readonly ambientLight: THREE.AmbientLight;
  private readonly blockGroup = new THREE.Group();
  private readonly sliverGroup = new THREE.Group();

  private readonly panelCanvas = document.createElement("canvas");
  private readonly panelTexture: THREE.CanvasTexture;
  private readonly textMaterial: THREE.MeshBasicMaterial;
  private readonly rimMaterial: THREE.LineBasicMaterial;
  private readonly shadowMaterial: THREE.MeshBasicMaterial;

  private pieces: ShardPiece[] = [];
  private navPiece: ShardPiece | null = null;
  private sliverPiece: ShardPiece | null = null;

  private width = 1280;
  private height = 800;
  private blockW = 1140;
  private blockH = 664;
  private navH = 72;
  private panelW = 1140;
  private panelH = 578;
  private scale = 0.66;
  private panelCenterY = 0;

  private lastMatrix = "";
  private lastSliverVisible = false;
  private hoverCta = false;
  private hoverLink = false;
  private hoverSliver = false;

  private pointerNorm = new THREE.Vector2(0, 0);
  private pointerInside = false;
  private pointerWorld = new THREE.Vector3(0, 0, 0);
  private cursorFade = 0;
  private rotX = 0;
  private rotY = 0;

  private raycaster = new THREE.Raycaster();
  private mode: SceneMode = "enter";
  private modeElapsed = 0;
  private clockElapsed = 0;
  private lastFrameTs = 0;
  private lastRebuildTs = 0;
  private rafId: number | null = null;
  private paused = false;
  private disposed = false;

  constructor(
    container: HTMLElement,
    theme: HeroThemePreset,
    callbacks: GlassSceneCallbacks,
  ) {
    this.container = container;
    this.theme = theme;
    this.callbacks = callbacks;

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false,
      powerPreference: "high-performance",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.0;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.domElement.setAttribute("aria-hidden", "true");
    this.renderer.domElement.style.display = "block";
    this.renderer.domElement.style.width = "100%";
    this.renderer.domElement.style.height = "100%";
    container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(theme.pageBg);

    this.camera = new THREE.PerspectiveCamera(30, 16 / 9, 10, 8000);
    this.pmrem = new THREE.PMREMGenerator(this.renderer);
    this.envRT = this.pmrem.fromScene(new RoomEnvironment(), 0.04);
    this.scene.environment = this.envRT.texture;
    this.scene.environmentIntensity = theme.sceneEnvIntensity;

    this.keyLight = new THREE.DirectionalLight(theme.keyLightColor, theme.keyLightIntensity);
    this.keyLight.position.set(-700, 900, 1100);
    this.scene.add(this.keyLight);

    this.ambientLight = new THREE.AmbientLight(theme.ambientColor, theme.ambientIntensity);
    this.scene.add(this.ambientLight);

    this.panelTexture = new THREE.CanvasTexture(this.panelCanvas);
    this.panelTexture.colorSpace = THREE.SRGBColorSpace;
    this.panelTexture.anisotropy = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());

    this.textMaterial = new THREE.MeshBasicMaterial({
      map: this.panelTexture,
      transparent: true,
      depthWrite: false,
    });
    this.rimMaterial = new THREE.LineBasicMaterial({
      color: new THREE.Color(theme.rimColor),
      transparent: true,
      opacity: theme.rimOpacity,
    });
    this.shadowMaterial = new THREE.MeshBasicMaterial({
      color: new THREE.Color(theme.shadowColor),
      transparent: true,
      opacity: theme.shadowOpacity,
      depthWrite: false,
    });

    this.scene.add(this.blockGroup);
    this.scene.add(this.sliverGroup);

    this.resize(container.clientWidth || window.innerWidth, container.clientHeight || window.innerHeight);
    this.buildPieces();
    this.buildSliver();
    this.redrawPanelCanvas();
    this.updateShardGeometry(0);

    document.addEventListener("visibilitychange", this.handleVisibility);
    this.lastFrameTs = performance.now();
    this.rafId = requestAnimationFrame(this.tick);
  }

  public setTheme(next: HeroThemePreset, opts?: { renderNow?: boolean }): void {
    this.theme = next;
    this.scene.background = new THREE.Color(next.pageBg);
    this.scene.environmentIntensity = next.sceneEnvIntensity;
    this.keyLight.color.set(next.keyLightColor);
    this.keyLight.intensity = next.keyLightIntensity;
    this.ambientLight.color.set(next.ambientColor);
    this.ambientLight.intensity = next.ambientIntensity;
    this.rimMaterial.color.set(next.rimColor);
    this.rimMaterial.opacity = next.rimOpacity;
    this.shadowMaterial.color.set(next.shadowColor);
    this.shadowMaterial.opacity = next.shadowOpacity;

    const applyPieceTheme = (p: ShardPiece, colorHex: string) => {
      p.glassMat.color.set(colorHex);
      p.glassMat.roughness = next.roughness;
      p.glassMat.clearcoat = next.clearcoat;
      p.glassMat.clearcoatRoughness = next.clearcoatRoughness;
      p.glassMat.specularIntensity = next.specularIntensity;
      p.glassMat.iridescence = p.hovered ? next.iridescenceHover : next.iridescenceBase;
      p.glassMat.envMapIntensity = p.hovered ? next.envIntensityHover : next.envIntensityBase;
      if (next.glowMode === "tint") {
        p.glowUniforms.uGlowColor.value.setRGB(...next.glowColor, THREE.SRGBColorSpace);
        p.glowUniforms.uGlowColorOuter.value.setRGB(...next.glowColorOuter, THREE.SRGBColorSpace);
      } else {
        p.glowUniforms.uGlowColor.value.setRGB(...next.glowColor);
        p.glowUniforms.uGlowColorOuter.value.setRGB(...next.glowColorOuter);
      }
      p.glowUniforms.uGlowTextSafeCap.value = next.glowTextSafeCap;
      p.glowUniforms.uGlowMode.value = next.glowMode === "tint" ? 1.0 : 0.0;
      p.glowUniforms.uSheenBoost.value = next.sheenBoostHover;
      p.glowUniforms.uGlowStrength.value = next.glowStrength * this.cursorFade;
      if (p.shadowMesh) {
        p.shadowMesh.visible = next.shadowOpacity > 0.001;
      }
    };

    this.pieces.forEach((p, idx) => {
      applyPieceTheme(p, next.cellShades[idx] ?? next.glassColor);
    });
    if (this.navPiece) {
      applyPieceTheme(this.navPiece, next.navColor);
    }
    if (this.sliverPiece) {
      this.sliverPiece.glassMat.color.set(next.sliverColor);
      this.sliverPiece.glassMat.iridescence = next.sliverIridescence;
    }

    this.redrawPanelCanvas();
    if (opts?.renderNow) {
      this.renderer.render(this.scene, this.camera);
    }
  }

  public setInteractiveHover(cta: boolean, link: boolean): void {
    if (cta === this.hoverCta && link === this.hoverLink) {
      return;
    }
    this.hoverCta = cta;
    this.hoverLink = link;
    this.redrawPanelCanvas();
  }

  public setSliverHover(hovered: boolean): void {
    this.hoverSliver = hovered;
  }

  public setPointer(clientX: number, clientY: number, inside: boolean): void {
    const rect = this.container.getBoundingClientRect();
    if (!rect.width || !rect.height) {
      return;
    }
    const nx = ((clientX - rect.left) / rect.width) * 2 - 1;
    const ny = -(((clientY - rect.top) / rect.height) * 2 - 1);
    this.pointerNorm.set(nx, ny);
    this.pointerInside = inside;
    this.pointerWorld.set((nx * this.width) / 2, (ny * this.height) / 2, 0);
  }

  public triggerShatter(): void {
    if (this.mode === "shatter" || this.mode === "definitions") {
      return;
    }
    this.mode = "shatter";
    this.modeElapsed = 0;
  }

  public triggerReassemble(): void {
    if (this.mode !== "definitions" && this.mode !== "shatter") {
      return;
    }
    this.mode = "reassemble";
    this.modeElapsed = 0;
  }

  public resize(width: number, height: number): void {
    this.width = Math.max(320, width);
    this.height = Math.max(320, height);
    this.renderer.setSize(this.width, this.height, false);

    // Camera distance so 1 world unit = 1 CSS px at z = 0 with fov = 30 deg.
    const fovRad = (30 * Math.PI) / 180;
    const dist = this.height / (2 * Math.tan(fovRad / 2));
    this.camera.aspect = this.width / this.height;
    this.camera.position.set(0, 0, dist);
    this.camera.lookAt(0, 0, 0);
    this.camera.updateProjectionMatrix();

    const phone = this.width < 640;
    const marginX = phone ? 16 : this.width * 0.055;
    const marginY = phone ? 16 : this.height * 0.085;
    this.blockW = Math.max(240, this.width - marginX * 2);
    this.blockH = Math.max(240, this.height - marginY * 2);
    this.scale = this.blockW / 1730;
    this.navH = Math.max(46, this.blockH * 0.108);
    const navGap = 14;
    this.panelW = this.blockW;
    this.panelH = Math.max(160, this.blockH - this.navH - navGap);
    this.panelCenterY = -(this.navH + navGap) / 2;

    if (this.pieces.length > 0) {
      this.redrawPanelCanvas();
      this.rebuildNavGeometry();
      this.buildSliver();
      this.updateShardGeometry(this.clockElapsed);
    }
    this.emitNavRect();
  }

  public dispose(): void {
    this.disposed = true;
    document.removeEventListener("visibilitychange", this.handleVisibility);
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    const disposePiece = (p: ShardPiece) => {
      p.glassMesh.geometry.dispose();
      p.glassMat.dispose();
      p.textMesh?.geometry.dispose();
      p.rimLine?.geometry.dispose();
      p.shadowMesh?.geometry.dispose();
    };
    this.pieces.forEach(disposePiece);
    if (this.navPiece) {
      disposePiece(this.navPiece);
    }
    if (this.sliverPiece) {
      disposePiece(this.sliverPiece);
    }
    this.panelTexture.dispose();
    this.textMaterial.dispose();
    this.rimMaterial.dispose();
    this.shadowMaterial.dispose();
    this.envRT.dispose();
    this.pmrem.dispose();
    this.renderer.dispose();
    if (this.renderer.domElement.parentElement === this.container) {
      this.container.removeChild(this.renderer.domElement);
    }
  }

  private handleVisibility = (): void => {
    this.paused = document.hidden;
    if (!this.paused && !this.disposed && this.rafId === null) {
      this.lastFrameTs = performance.now();
      this.rafId = requestAnimationFrame(this.tick);
    }
  };

  private makePiece(
    id: number,
    colorHex: string,
    isNav: boolean,
    isSliver = false,
  ): ShardPiece {
    const group = new THREE.Group();
    const glowUniforms = makeGlowUniforms(this.theme, this.scale);
    const glassMat = createGlassMaterial(colorHex, this.theme, glowUniforms, isSliver);
    const glassMesh = new THREE.Mesh(new THREE.BufferGeometry(), glassMat);
    group.add(glassMesh);

    let textMesh: THREE.Mesh | null = null;
    if (!isNav && !isSliver) {
      textMesh = new THREE.Mesh(new THREE.BufferGeometry(), this.textMaterial);
      group.add(textMesh);
    }

    const rimLine = new THREE.LineLoop(new THREE.BufferGeometry(), this.rimMaterial);
    group.add(rimLine);

    let shadowMesh: THREE.Mesh | null = null;
    if (!isSliver) {
      shadowMesh = new THREE.Mesh(new THREE.BufferGeometry(), this.shadowMaterial);
      shadowMesh.visible = this.theme.shadowOpacity > 0.001;
      group.add(shadowMesh);
    }

    // Deterministic outward shatter vector per piece.
    const angle = isNav ? Math.PI * 0.5 : (id / 5) * Math.PI * 2 + 0.6;
    const speedOut = isNav ? 360 : 520 + (id % 3) * 180;
    const shatterDir = new THREE.Vector3(
      Math.cos(angle) * speedOut * Math.max(0.6, this.scale),
      (isNav ? 320 : -220 - (id % 2) * 140) * Math.max(0.6, this.scale),
      (420 + (id % 4) * 110) * Math.max(0.6, this.scale),
    );
    const shatterAxis = new THREE.Vector3(
      Math.sin(id * 2.1 + 0.3),
      Math.cos(id * 1.7 + 0.5),
      Math.sin(id * 0.9 - 0.4),
    ).normalize();

    return {
      id,
      group,
      glassMesh,
      glassMat,
      textMesh,
      rimLine,
      shadowMesh,
      centroid: new THREE.Vector2(0, 0),
      hoverZ: 0,
      hoverZVel: 0,
      tipX: 0,
      tipXVel: 0,
      tipY: 0,
      tipYVel: 0,
      hoverFactor: 0,
      hovered: false,
      shatterDir,
      shatterAxis,
      shatterAngle: 2.0 + (id % 5) * 0.36,
      shatterDelay: isNav ? 0 : 0.03 * (id + 1),
      glowUniforms,
    };
  }

  private buildPieces(): void {
    this.navPiece = this.makePiece(-1, this.theme.navColor, true);
    this.blockGroup.add(this.navPiece.group);
    this.rebuildNavGeometry();

    this.pieces = [];
    for (let i = 0; i < 5; i++) {
      const shade = this.theme.cellShades[i] ?? this.theme.glassColor;
      const piece = this.makePiece(i, shade, false);
      this.pieces.push(piece);
      this.blockGroup.add(piece.group);
    }
  }

  private rebuildNavGeometry(): void {
    if (!this.navPiece) {
      return;
    }
    const S = this.scale;
    const w = this.blockW;
    const h = this.navH;
    const halfW = w / 2;
    const halfH = h / 2;
    const corner = Math.max(6, 20 * S);
    const depth = Math.max(6, 13 * S);
    const bevel = Math.max(1.2, 2.6 * S);

    const pts: Point2D[] = rectPolygon(-halfW, -halfH, w, h);
    const shape = roundedPolygonShape(pts, corner);

    this.navPiece.glassMesh.geometry.dispose();
    this.navPiece.glassMesh.geometry = new THREE.ExtrudeGeometry(shape, {
      depth,
      bevelEnabled: true,
      bevelThickness: bevel,
      bevelSize: bevel,
      bevelSegments: 3,
      curveSegments: 8,
    });
    this.navPiece.glassMesh.position.set(0, this.blockH / 2 - h / 2, -depth / 2);

    const rimPts = shape.getPoints(32).map((p) => new THREE.Vector3(p.x, p.y, depth / 2 + bevel + 0.5));
    this.navPiece.rimLine?.geometry.dispose();
    this.navPiece.rimLine!.geometry = new THREE.BufferGeometry().setFromPoints(rimPts);
    this.navPiece.rimLine!.position.set(0, this.blockH / 2 - h / 2, 0);

    if (this.navPiece.shadowMesh) {
      this.navPiece.shadowMesh.geometry.dispose();
      this.navPiece.shadowMesh.geometry = new THREE.ShapeGeometry(shape);
      this.navPiece.shadowMesh.position.set(6 * S, this.blockH / 2 - h / 2 - 10 * S, -depth - 6);
    }
  }

  private buildSliver(): void {
    if (this.sliverPiece) {
      this.sliverGroup.remove(this.sliverPiece.group);
      this.sliverPiece.glassMesh.geometry.dispose();
      this.sliverPiece.glassMat.dispose();
      this.sliverPiece.rimLine?.geometry.dispose();
    }
    this.sliverPiece = this.makePiece(99, this.theme.sliverColor, false, true);
    const k = this.width / 1918;
    const rawPts: Point2D[] = [
      { x: 0.147 * this.width, y: 0.243 * this.height },
      { x: 0.252 * this.width, y: 0.169 * this.height },
      { x: 0.287 * this.width, y: 0.277 * this.height },
      { x: 0.151 * this.width, y: 0.258 * this.height },
    ];
    const cx = rawPts.reduce((s, p) => s + p.x, 0) / rawPts.length;
    const cy = rawPts.reduce((s, p) => s + p.y, 0) / rawPts.length;
    // Convert to centered world space (y up).
    const localPts = rawPts.map((p) => ({ x: p.x - cx, y: -(p.y - cy) }));
    const shape = roundedPolygonShape(localPts, Math.max(4, 10 * k));
    const depth = Math.max(5, 11 * k);
    const bevel = Math.max(1.2, 2.2 * k);

    this.sliverPiece.glassMesh.geometry = new THREE.ExtrudeGeometry(shape, {
      depth,
      bevelEnabled: true,
      bevelThickness: bevel,
      bevelSize: bevel,
      bevelSegments: 3,
      curveSegments: 6,
    });
    const rimPts = shape.getPoints(24).map((p) => new THREE.Vector3(p.x, p.y, depth + bevel + 0.4));
    this.sliverPiece.rimLine!.geometry = new THREE.BufferGeometry().setFromPoints(rimPts);

    this.sliverPiece.group.position.set(cx - this.width / 2, -(cy - this.height / 2), 40);
    this.sliverPiece.group.scale.setScalar(0.001);
    this.sliverGroup.add(this.sliverPiece.group);
    this.sliverGroup.visible = false;
  }

  private redrawPanelCanvas(): void {
    const layout = drawHeroPanelCanvas(this.panelCanvas, {
      panelW: this.panelW,
      panelH: this.panelH,
      scale: this.scale,
      theme: this.theme,
      hoverCta: this.hoverCta,
      hoverLink: this.hoverLink,
    });
    this.panelTexture.needsUpdate = true;
    this.callbacks.onPanelLayout(layout);
  }

  private updateShardGeometry(elapsedS: number): void {
    const S = this.scale;
    const gapHalf = Math.max(3, 7 * S);
    const corner = Math.max(6, 20 * S);
    const depth = Math.max(6, 13 * S);
    const bevel = Math.max(1.2, 2.6 * S);
    const portrait = this.height > this.width;

    // Cursor in normalized panel coords (x right, y down).
    const cursorNorm: Point2D | null = this.pointerInside
      ? {
          x: (this.pointerWorld.x + this.panelW / 2) / this.panelW,
          y: 0.5 - (this.pointerWorld.y - this.panelCenterY) / this.panelH,
        }
      : null;

    const cut = computeCutPoints(elapsedS, cursorNorm);
    const cells = buildCellPolygons(this.panelW, this.panelH, cut, portrait);

    for (let i = 0; i < this.pieces.length; i++) {
      const piece = this.pieces[i]!;
      const poly = insetPolygon(cells[i]!, gapHalf);
      // Convert from panel top-left (y down) to centered world coords (y up).
      const worldPts = poly.map((p) => ({
        x: p.x - this.panelW / 2,
        y: this.panelH / 2 - p.y,
      }));
      const cx = worldPts.reduce((s, p) => s + p.x, 0) / worldPts.length;
      const cy = worldPts.reduce((s, p) => s + p.y, 0) / worldPts.length;
      piece.centroid.set(cx, cy);

      // Clockwise reversal for Three.js outward normals.
      const shape = roundedPolygonShape(worldPts.slice().reverse(), corner);
      const extrude = new THREE.ExtrudeGeometry(shape, {
        depth,
        bevelEnabled: true,
        bevelThickness: bevel,
        bevelSize: bevel,
        bevelSegments: 3,
        curveSegments: 6,
      });
      piece.glassMesh.geometry.dispose();
      piece.glassMesh.geometry = extrude;
      piece.glassMesh.position.set(0, this.panelCenterY, -depth / 2);

      // Printed text plane using page-space UVs so lifted shards carry their text slice.
      if (piece.textMesh) {
        const textGeo = new THREE.ShapeGeometry(shape, 6);
        const pos = textGeo.attributes.position as THREE.BufferAttribute;
        const uvs = new Float32Array(pos.count * 2);
        for (let vi = 0; vi < pos.count; vi++) {
          const vx = pos.getX(vi);
          const vy = pos.getY(vi);
          uvs[vi * 2] = (vx + this.panelW / 2) / this.panelW;
          uvs[vi * 2 + 1] = (vy + this.panelH / 2) / this.panelH;
        }
        textGeo.setAttribute("uv", new THREE.BufferAttribute(uvs, 2));
        piece.textMesh.geometry.dispose();
        piece.textMesh.geometry = textGeo;
        piece.textMesh.position.set(0, this.panelCenterY, depth / 2 + bevel + 0.65);
      }

      if (piece.rimLine) {
        const rimPts = shape
          .getPoints(28)
          .map((p) => new THREE.Vector3(p.x, p.y, depth / 2 + bevel + 0.5));
        piece.rimLine.geometry.dispose();
        piece.rimLine.geometry = new THREE.BufferGeometry().setFromPoints(rimPts);
        piece.rimLine.position.set(0, this.panelCenterY, 0);
      }

      if (piece.shadowMesh) {
        piece.shadowMesh.geometry.dispose();
        piece.shadowMesh.geometry = new THREE.ShapeGeometry(shape, 6);
        piece.shadowMesh.position.set(6 * S, this.panelCenterY - 12 * S, -depth - 8);
      }
    }
  }

  private emitNavRect(): void {
    const x = (this.width - this.blockW) / 2;
    const y = (this.height - this.blockH) / 2;
    this.callbacks.onNavRect({ x, y, w: this.blockW, h: this.navH });
  }

  private emitPanelHomography(): void {
    this.blockGroup.updateMatrixWorld(true);
    const hw = this.panelW / 2;
    const hh = this.panelH / 2;
    const cornersWorld = [
      new THREE.Vector3(-hw, this.panelCenterY + hh, 0),
      new THREE.Vector3(hw, this.panelCenterY + hh, 0),
      new THREE.Vector3(hw, this.panelCenterY - hh, 0),
      new THREE.Vector3(-hw, this.panelCenterY - hh, 0),
    ];
    const projected: Point2D[] = cornersWorld.map((v) => {
      v.applyMatrix4(this.blockGroup.matrixWorld).project(this.camera);
      return {
        x: ((v.x + 1) / 2) * this.width,
        y: ((1 - v.y) / 2) * this.height,
      };
    });
    const matrix = computeHomographyMatrix3d(this.panelW, this.panelH, [
      projected[0]!,
      projected[1]!,
      projected[2]!,
      projected[3]!,
    ]);
    if (matrix !== this.lastMatrix) {
      this.lastMatrix = matrix;
      this.callbacks.onPanelTransform(matrix);
    }
  }

  private tick = (ts: number): void => {
    if (this.disposed || this.paused) {
      this.rafId = null;
      return;
    }

    const dt = Math.min(0.05, Math.max(0.001, (ts - this.lastFrameTs) / 1000));
    this.lastFrameTs = ts;
    this.clockElapsed += dt;
    this.modeElapsed += dt;

    // Global block tilt (0.3 s exponential smoothing).
    const targetRotY = this.pointerInside
      ? ((this.pointerNorm.x * 7 - 1.2) * Math.PI) / 180
      : (-1.2 * Math.PI) / 180;
    const targetRotX = this.pointerInside
      ? ((-this.pointerNorm.y * 5.5 + 0.8) * Math.PI) / 180
      : (0.8 * Math.PI) / 180;
    const alpha = 1 - Math.exp(-dt / 0.3);
    this.rotX += (targetRotX - this.rotX) * alpha;
    this.rotY += (targetRotY - this.rotY) * alpha;
    this.blockGroup.rotation.set(this.rotX, this.rotY, 0);

    // Cursor glow fade.
    const fadeTarget = this.pointerInside && this.mode === "idle" ? 1 : 0;
    this.cursorFade += (fadeTarget - this.cursorFade) * Math.min(1, dt * 8);

    // Live cut rebuild ~45x/s when idle.
    if (
      (this.mode === "idle" || this.mode === "enter") &&
      (ts - this.lastRebuildTs) / 1000 >= REBUILD_INTERVAL
    ) {
      this.updateShardGeometry(this.clockElapsed);
      this.lastRebuildTs = ts;
    }

    // Raycast hover picking when idle.
    const allPieces = this.navPiece ? [this.navPiece, ...this.pieces] : this.pieces;
    let hoveredPiece: ShardPiece | null = null;
    if (this.pointerInside && this.mode === "idle") {
      this.raycaster.setFromCamera(this.pointerNorm, this.camera);
      const meshes = allPieces.map((p) => p.glassMesh);
      const hits = this.raycaster.intersectObjects(meshes, false);
      if (hits.length > 0) {
        const hitObj = hits[0]!.object;
        hoveredPiece = allPieces.find((p) => p.glassMesh === hitObj) ?? null;
      }
    }

    // Mode transitions & piece spring / shatter kinematics.
    if (this.mode === "enter" && this.modeElapsed >= SHATTER_DURATION + 0.16) {
      this.mode = "idle";
      this.modeElapsed = 0;
    } else if (this.mode === "shatter" && this.modeElapsed >= SHATTER_DURATION + 0.18) {
      this.mode = "definitions";
      this.modeElapsed = 0;
    } else if (this.mode === "reassemble" && this.modeElapsed >= SHATTER_DURATION + 0.18) {
      this.mode = "idle";
      this.modeElapsed = 0;
    }

    for (const p of allPieces) {
      const isNav = p.id === -1;
      const isHovered = p === hoveredPiece;
      p.hovered = isHovered;

      const targetZ = isHovered ? (isNav ? 32 : 50) * this.scale : 0;
      const targetTipX = isHovered ? clampAngle(-this.pointerNorm.y * 0.24) : 0;
      const targetTipY = isHovered ? clampAngle(this.pointerNorm.x * 0.24) : 0;

      // Critically-damped spring (k=170, c=19).
      p.hoverZVel += ((targetZ - p.hoverZ) * SPRING_K - p.hoverZVel * SPRING_C) * dt;
      p.hoverZ += p.hoverZVel * dt;
      p.tipXVel += ((targetTipX - p.tipX) * SPRING_K - p.tipXVel * SPRING_C) * dt;
      p.tipX += p.tipXVel * dt;
      p.tipYVel += ((targetTipY - p.tipY) * SPRING_K - p.tipYVel * SPRING_C) * dt;
      p.tipY += p.tipYVel * dt;

      // Sheen boost on hover.
      const iriTarget = isHovered ? this.theme.iridescenceHover : this.theme.iridescenceBase;
      const envTarget = isHovered ? this.theme.envIntensityHover : this.theme.envIntensityBase;
      const hoverTarget = isHovered ? 1 : 0;
      p.hoverFactor += (hoverTarget - p.hoverFactor) * Math.min(1, dt * 10);
      p.glassMat.iridescence += (iriTarget - p.glassMat.iridescence) * Math.min(1, dt * 10);
      p.glassMat.envMapIntensity += (envTarget - p.glassMat.envMapIntensity) * Math.min(1, dt * 10);
      p.glowUniforms.uCursor.value.copy(this.pointerWorld);
      p.glowUniforms.uGlowStrength.value = this.theme.glowStrength * this.cursorFade;
      p.glowUniforms.uGlowRadius.value = Math.max(120, 300 * this.scale);
      p.glowUniforms.uHoverFactor.value = p.hoverFactor;

      let flyT = 0;
      let useBack = false;
      if (this.mode === "shatter") {
        const local = Math.max(0, Math.min(1, (this.modeElapsed - p.shatterDelay) / SHATTER_DURATION));
        flyT = easeInCubic(local);
      } else if (this.mode === "definitions") {
        flyT = 1;
      } else if (this.mode === "reassemble" || this.mode === "enter") {
        const local = Math.max(0, Math.min(1, (this.modeElapsed - p.shatterDelay) / SHATTER_DURATION));
        flyT = 1 - easeOutBack(local);
        useBack = true;
      }

      if (flyT === 0 && !useBack) {
        p.group.position.set(0, 0, p.hoverZ);
        p.group.rotation.set(p.tipX, p.tipY, 0);
        p.group.visible = true;
      } else {
        const gravity = 460 * flyT * flyT;
        p.group.position.set(
          p.shatterDir.x * flyT,
          p.shatterDir.y * flyT - gravity,
          p.hoverZ + p.shatterDir.z * flyT,
        );
        const q = new THREE.Quaternion().setFromAxisAngle(p.shatterAxis, p.shatterAngle * flyT);
        const euler = new THREE.Euler(p.tipX, p.tipY, 0);
        const baseQ = new THREE.Quaternion().setFromEuler(euler);
        p.group.quaternion.copy(baseQ).multiply(q);
        p.group.visible = this.mode !== "definitions";
      }
    }

    // "← Back" sliver shard lifecycle + wobble + hover tip.
    if (this.sliverPiece) {
      const showSliver = this.mode === "definitions" || (this.mode === "shatter" && this.modeElapsed >= 0.3);
      this.sliverGroup.visible = showSliver;
      const targetScale = showSliver ? 1 : 0.001;
      const curScale = this.sliverPiece.group.scale.x;
      const nextScale = curScale + (targetScale - curScale) * Math.min(1, dt * 8);
      this.sliverPiece.group.scale.setScalar(Math.max(0.001, nextScale));

      const wobbleX = Math.sin(this.clockElapsed * 6.0) * 0.032;
      const wobbleY = Math.cos(this.clockElapsed * 5.2) * 0.038;
      const hoverX = this.hoverSliver ? -this.pointerNorm.y * 0.14 : 0;
      const hoverY = this.hoverSliver ? this.pointerNorm.x * 0.14 : 0;
      this.sliverPiece.group.rotation.set(0.08 + wobbleX + hoverX, -0.16 + wobbleY + hoverY, 0);

      if (showSliver !== this.lastSliverVisible || showSliver) {
        this.lastSliverVisible = showSliver;
        this.callbacks.onSliverScreenPos({
          x: 0.219 * this.width,
          y: 0.238 * this.height,
          scale: nextScale,
          visible: showSliver,
        });
      }
    }

    this.emitPanelHomography();
    this.renderer.render(this.scene, this.camera);
    this.rafId = requestAnimationFrame(this.tick);
  };
}

function clampAngle(v: number): number {
  return Math.max(-0.24, Math.min(0.24, v));
}
