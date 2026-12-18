import {
  Box3, HalfFloatType, Matrix4, NearestFilter, ShaderMaterial, Vector2, Vector4, WebGLRenderTarget,
  type Color, type MeshBasicMaterial, type Object3D, type PerspectiveCamera, type Scene, type WebGLRenderer,
} from "three";
import { FullScreenQuad } from "three/addons/postprocessing/Pass.js";
import type { AvatarDisplay } from "./avatar-state";

type SweepUniforms = {
  uCachePass: { value: number };
  uOverlay: { value: boolean };
  uDetailStrength: { value: number };
  uSweepTime: { value: number };
  uTint: { value: Color };
  uGlow: { value: number };
  uActivity: { value: number };
  uGradation: { value: number };
};

// Tint, intensity, speed and state change the pulse, not the underlying portrait.
type Base = Pick<AvatarDisplay, "face" | "front" | "density" | "direction" | "gradation" | "dimLighting"
  | "material" | "effectMode" | "skinColor" | "skinTexture">;
type Region = NonNullable<Base["face"]>["iris"];

// Eligibility follows the active layers and mesh capabilities, never the asset name.
export function canCacheStudioSweep(display: AvatarDisplay,
  plan: { overlay: number; detailStrength: number; staticNeural: boolean; surface?: NonNullable<AvatarDisplay["surface"]> },
  model: { meshOnly: boolean; originalSweepReady: () => boolean }, hasJaw: boolean,
) {
  if (!model.meshOnly || plan.surface || display.origin || display.sourcePicking || display.compareEffects
    || display.speed <= 0 || display.state === "OFFLINE" || (display.state === "SPEAKING" && hasJaw)) return false;
  if (!plan.overlay) return display.material === "neural" && !plan.staticNeural;
  // Legacy bloom needs the whole scene. Independent overlays blend directly.
  return plan.detailStrength > 0 && (display.material !== "original" || model.originalSweepReady());
}

function sameRegion(a: Region, b: Region) {
  return a === b || (a?.mode === b?.mode && a?.color === b?.color && a?.strength === b?.strength
    && a?.texture === b?.texture && a?.irisPreset === b?.irisPreset && a?.lipPreset === b?.lipPreset
    && a?.sclera === b?.sclera);
}

export function sameSweepBase(a: Base, b: Base) {
  return a === b || (a.front === b.front && a.density === b.density && a.direction === b.direction
    && a.gradation === b.gradation && a.dimLighting === b.dimLighting
    && a.material === b.material && a.effectMode === b.effectMode
    && a.skinColor === b.skinColor && a.skinTexture === b.skinTexture
    && sameRegion(a.face?.iris, b.face?.iris) && sameRegion(a.face?.lips, b.face?.lips));
}

// Physical pixels, bottom left origin. Keep a guard band for antialiased edges.
export function sweepBounds(box: Box3, width: number, height: number) {
  const x = Math.max(0, Math.floor((box.min.x + 1) * width / 2) - 2);
  const y = Math.max(0, Math.floor((box.min.y + 1) * height / 2) - 2);
  const right = Math.min(width, Math.ceil((box.max.x + 1) * width / 2) + 2);
  const top = Math.min(height, Math.ceil((box.max.y + 1) * height / 2) + 2);
  // Bound the two multisampled color/depth targets on large HiDPI previews.
  if (!(right > x && top > y) || (right - x) * (top - y) > 1024 * 1024) return;
  return new Vector4(x, y, right - x, top - y);
}

export function createStudioSweep(renderer: WebGLRenderer, uniforms: SweepUniforms) {
  const gl = renderer.getContext() as WebGL2RenderingContext;
  const samples = gl.getParameter(gl.SAMPLES);
  if (!renderer.extensions.has("EXT_color_buffer_float") || samples > 4 ||
    (samples && !gl.getInternalformatParameter(gl.RENDERBUFFER, gl.RGBA16F, gl.SAMPLES)?.includes(samples))) return;
  const options = { type: HalfFloatType, samples, minFilter: NearestFilter, magFilter: NearestFilter } as const;
  const base = new WebGLRenderTarget(1, 1, options);
  const pulse = new WebGLRenderTarget(1, 1, options);
  const shader = new ShaderMaterial({
    uniforms: { ...uniforms, baseMap: { value: base.texture }, pulseMap: { value: pulse.texture } },
    depthTest: false, depthWrite: false,
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = vec4(position.xy, 0., 1.);
      }`,
    fragmentShader: `
      varying vec2 vUv;
      uniform sampler2D baseMap, pulseMap;
      uniform float uSweepTime, uGradation, uGlow, uActivity;
      uniform bool uOverlay;
      uniform float uDetailStrength;
      uniform vec3 uTint;
      vec3 outputColor(vec3 light) {
        #ifdef TONE_MAPPING
          light = toneMapping(light);
        #endif
        return linearToOutputTexel(vec4(light, 1.)).rgb;
      }
      void main() {
        vec4 base = texture2D(baseMap, vUv);
        if (base.a == 0.) discard;
        vec3 pulse = texture2D(pulseMap, vUv).rgb;
        float amplitude = length(pulse.yz);
        float shift = dot(pulse.yz, vec2(cos(uSweepTime), -sin(uSweepTime)));
        float wave = clamp(0.5 + 0.5 * shift / max(amplitude, 0.000001), 0., 1.);
        float emission = pulse.x + amplitude * pow(wave, mix(3., 5., uGradation));
        // Resolve straight RGB before premultiplication. Independent details
        // blend after tone mapping, just like the two canvas passes.
        vec3 light = uTint * uGlow * uActivity * emission / base.a;
        vec3 skin = base.rgb / base.a;
        vec3 color;
        if (uOverlay) {
          light *= 3.;
          float peak = max(light.r, max(light.g, light.b));
          float coverage = uDetailStrength * smoothstep(0.001, 0.36, peak);
          color = mix(outputColor(skin), outputColor(light / max(peak, 0.15)), coverage);
        } else {
          color = outputColor(skin + light);
        }
        gl_FragColor = vec4(color * base.a, base.a);
      }`,
  });
  const quad = new FullScreenQuad(shader);
  let cached: Base | undefined;
  let skipped: Base | undefined;
  const full = new Vector2();
  const canvas = renderer.domElement;
  const viewport = new Vector4();

  function restore() {
    skipped = undefined;
    if (!cached) return;
    cached = undefined;
    canvas.style.padding = "";
    renderer.setSize(full.x, full.y, false);
  }

  function crop(bounds: Vector4) {
    const ratio = renderer.getPixelRatio();
    const { x, y, z: width, w: height } = bounds.clone().divideScalar(ratio);
    // Keep the entire border box as the hit area for OrbitControls. Only allocate
    // and composite pixels inside the padding, including during blinks.
    canvas.style.padding = `${full.y - height - y}px ${full.x - width - x}px ${y}px ${x}px`;
    // setSize floors physical dimensions. Avoid losing a pixel at fractional DPR.
    renderer.setSize(width + 1e-6, height + 1e-6, false);
    viewport.set(-x, -y, full.x, full.y);
  }

  function render(display: AvatarDisplay, root: Object3D, scene: Scene, camera: PerspectiveCamera,
    mouth: MeshBasicMaterial, neutral: boolean, withOverlay?: (draw: () => void) => void) {
    if (skipped && sameSweepBase(skipped, display)) return false;
    skipped = undefined;
    if (cached && !sameSweepBase(cached, display)) restore();
    if (!neutral) {
      // Use the ordinary live path, including the second pass during a blink.
      if (cached) renderer.setViewport(viewport);
      return false;
    }
    if (!cached) {
      root.updateWorldMatrix(true, true);
      camera.updateMatrixWorld();
      const projection = new Matrix4().multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
      const box = new Box3().setFromObject(root).applyMatrix4(projection);
      renderer.getSize(full);
      const { width, height } = canvas;
      const bounds = sweepBounds(box, width, height);
      if (!bounds) {
        skipped = display;
        return false;
      }
      // Three floors canvas dimensions but rounds the viewport. Match the live
      // blink projection even when CSS pixels span fractional device pixels.
      const projectionSize = full.clone().multiplyScalar(renderer.getPixelRatio()).round();
      // Prepare the canvas variant before a blink first needs it. Render targets
      // use a different output color space and therefore a separate WebGL program.
      const capture = (target: WebGLRenderTarget) => {
        if (target === base || withOverlay) renderer.compile(scene, camera);
        const color = mouth.color.clone();
        try {
          target.setSize(bounds.z, bounds.w);
          target.viewport.set(-bounds.x, -bounds.y, projectionSize.x, projectionSize.y);
          renderer.setRenderTarget(target);
          uniforms.uCachePass.value = target === base ? 1 : 2;
          if (target === pulse) mouth.color.set(0);
          renderer.render(scene, camera);
        } finally {
          mouth.color.copy(color);
          uniforms.uCachePass.value = 0;
          renderer.setRenderTarget(null);
        }
      };
      capture(base);
      if (withOverlay) withOverlay(() => capture(pulse));
      else capture(pulse);
      cached = display;
      crop(bounds);
    }
    renderer.setViewport(0, 0, base.width / renderer.getPixelRatio(), base.height / renderer.getPixelRatio());
    quad.render(renderer);
    return true;
  }
  return {
    render,
    invalidate: restore,
    dispose() {
      restore();
      base.dispose();
      pulse.dispose();
      quad.dispose();
      shader.dispose();
    },
  };
}
