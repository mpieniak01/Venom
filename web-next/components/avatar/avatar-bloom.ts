import {
  HalfFloatType, LinearMipmapLinearFilter, ShaderMaterial, UnsignedByteType, WebGLRenderTarget,
  Vector4, type Camera, type Scene, type WebGLRenderer,
} from "three";
import { FullScreenQuad } from "three/addons/postprocessing/Pass.js";

// Sample two reduced resolutions of the live frame so light can spill past the silhouette.
export function createAvatarBloom(renderer: WebGLRenderer, compact = false) {
  const frame = new WebGLRenderTarget(1, 1, {
    type: renderer.extensions.has("EXT_color_buffer_float") ? HalfFloatType : UnsignedByteType,
    generateMipmaps: true,
    minFilter: LinearMipmapLinearFilter,
  });
  const material = new ShaderMaterial({
    defines: compact ? { COMPACT_BLOOM: 1 } : {},
    depthTest: false,
    depthWrite: false,
    transparent: true,
    premultipliedAlpha: true,
    uniforms: {
      frame: { value: frame.texture }, strength: { value: 1 }, brackets: { value: 0 }, overlay: { value: 0 },
    },
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = vec4(position.xy, 0.0, 1.0);
      }
    `,
    fragmentShader: `
      uniform sampler2D frame;
      uniform float strength, brackets, overlay;
      varying vec2 vUv;
      // The scan brackets float in front of the mask, independent of head rotation.
      float scanFrame() {
        vec2 size = vec2(textureSize(frame, 0));
        vec2 uv = (vUv - 0.5) * size / size.y;
        float side = min(0.337, size.x * 0.45 / size.y);
        vec2 d = vec2(abs(uv.x) - side, uv.y + 0.24);
        float width = max(0.0014, 1.15 / size.y);
        float rail = exp(-abs(d.x) / width) * step(0.0, d.y) * step(d.y, 0.58);
        float bar = exp(-abs(d.y) / width) * step(-0.15, d.x) * step(d.x, 0.008);
        float led = length(vec2(min(abs(d.x), abs(d.x + 0.013)), d.y));
        float notch = exp(-abs(d.y - 0.42) / width) * step(-0.043, d.x) * step(d.x, 0.014);
        return rail * (0.09 + 0.13 * step(0.89, fract(uv.y * 17.0)))
            + bar * 0.45 + notch * 0.25 + 2.4 * exp(-led * 285.0) + 0.27 * exp(-led * 64.0);
      }
      vec3 scatter(float level) {
        #ifdef COMPACT_BLOOM
        // Interpolate coarser mip levels instead of gathering four neighbours.
        vec3 light = textureLod(frame, vUv, level + 0.5).rgb;
        #else
        vec2 d = vec2(exp2(level) * 0.54) / vec2(textureSize(frame, 0));
        vec3 light = textureLod(frame, vUv + d, level).rgb + textureLod(frame, vUv - d, level).rgb
          + textureLod(frame, vUv + vec2(d.x, -d.y), level).rgb
          + textureLod(frame, vUv + vec2(-d.x, d.y), level).rgb;
        light = (light + 2.0 * textureLod(frame, vUv, level).rgb) / 6.0;
        #endif
        return max(light - vec3(0.003, 0.006, 0.014), 0.0);
      }
      void main() {
        vec4 base = textureLod(frame, vUv, 0.0);
        float level = clamp(log2(float(textureSize(frame, 0).y) / 160.0), 1.0, 3.2);
        vec3 glow = strength > 0.0 ? (scatter(level) * 0.64 + scatter(level + 1.8) * 0.56) * strength : vec3(0.);
        gl_FragColor = vec4(base.rgb + glow, base.a);
        if (brackets > 0.0) gl_FragColor.rgb += vec3(0.025, 0.89, 1.0) * brackets * scanFrame();
        #include <colorspace_fragment>
        if (overlay > 0.0) {
          // Key out the dark portrait backing. Preserve the hue of bright details on gold or pale skin.
          vec3 light = clamp(gl_FragColor.rgb, 0.0, 1.0);
          float peak = max(light.r, max(light.g, light.b));
          float alpha = overlay * smoothstep(0.06, 0.83, peak);
          gl_FragColor = vec4(light * (alpha / max(peak, 0.001)), alpha);
        } else {
          gl_FragColor.a = max(base.a, min(1.0, gl_FragColor.b));
        }
      }
    `,
  });
  const quad = new FullScreenQuad(material);
  const previousScissor = new Vector4();
  const scissorBounds = new Vector4();
  return {
    render(scene: Scene, camera: Camera, glow: number, brackets: number, overlay = 0, bounds?: Vector4) {
      frame.setSize(renderer.domElement.width, renderer.domElement.height);
      material.uniforms.strength.value = glow;
      material.uniforms.brackets.value = brackets;
      material.uniforms.overlay.value = overlay;
      const autoClear = renderer.autoClear;
      const target = renderer.getRenderTarget();
      const scissor = renderer.getScissorTest();
      if (bounds) renderer.getScissor(previousScissor);
      try {
        renderer.setRenderTarget(frame);
        // Allocate the full mip chain on first use, then only refresh it when sampled.
        frame.texture.generateMipmaps = glow > 0;
        renderer.render(scene, camera);
        renderer.setRenderTarget(target);
        if (overlay > 0) renderer.autoClear = false;
        if (bounds) {
          renderer.clear();
          renderer.autoClear = false;
          renderer.setScissor(scissorBounds.copy(bounds).divideScalar(renderer.getPixelRatio()));
          renderer.setScissorTest(true);
        }
        quad.render(renderer);
      } finally {
        frame.texture.generateMipmaps = true;
        if (bounds) {
          renderer.setScissor(previousScissor);
          renderer.setScissorTest(scissor);
        }
        renderer.autoClear = autoClear;
        renderer.setRenderTarget(target);
      }
    },
    dispose() {
      frame.dispose();
      material.dispose();
      quad.dispose();
    },
  };
}
