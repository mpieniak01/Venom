import {
  AdditiveBlending, BufferAttribute, BufferGeometry, Matrix4, Points, ShaderMaterial, type Camera, type IUniform,
} from "three";

import { fullSurfaceSamples } from "./avatar-sampling";

// Cyber and Supernova generate all their highlights on the face itself.
export const sparkSurfaceIds = { crystal: 1, eclipse: 2, lattice: 4, hologram: 6 };

// In the lattice shader the mask is zero to the left of view x = .29,
// before any drift or projection. A custom origin can light either side.
const latticeStart = 0.29;

function latticeSelection(sparks: Points, points: Float32Array) {
  const count = points.length / 3;
  const view = new Matrix4();
  const previous = new Matrix4();
  let indices: BufferAttribute | undefined;
  let selected = false;
  return (camera?: Camera) => {
    if (!camera || !count || count >= 65535) {
      if (selected) sparks.geometry.setDrawRange(0, count);
      selected = false;
      return;
    }
    sparks.updateWorldMatrix(true, false);
    camera.updateMatrixWorld();
    view.multiplyMatrices(camera.matrixWorldInverse, sparks.matrixWorld);
    if (selected && previous.equals(view)) return;
    previous.copy(view);
    selected = true;
    // Keep an identity range for camera motion and other effects. The second
    // range preserves gl_VertexID, so the hash, pulse and trajectories do not change.
    if (!indices) {
      indices = new BufferAttribute(new Uint16Array(count * 2), 1);
      for (let i = 0; i < count; i++) indices.setX(i, i);
      sparks.geometry.setIndex(indices);
    }
    const m = view.elements;
    let visible = 0;
    for (let i = 0; i < count; i++) {
      const j = i * 3;
      const x = m[0] * points[j] + m[4] * points[j + 1] + m[8] * points[j + 2] + m[12];
      // Allow for separate float32 model and camera transforms in the shader.
      if (x >= latticeStart - 0.001) indices.setX(count + visible++, i);
    }
    indices.needsUpdate = true;
    sparks.geometry.setDrawRange(count, visible);
  };
}

export function createAvatarSparks(points: Float32Array, uniforms: Record<string, IUniform>, compact = false) {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(points, 3));
  const material = new ShaderMaterial({
    // Preserve the expected number of sparse highlights in smaller point clouds.
    uniforms: { ...uniforms, uSampleRatio: { value: fullSurfaceSamples / Math.max(1, points.length / 3) } },
    blending: AdditiveBlending, transparent: true, depthWrite: false,
    vertexShader: `
      uniform float uSampleRatio, uTime, uDensity, uGlow, uActivity, uHeight, uOpacity, uGradation;
      uniform int uSurface;
      uniform bool uHasOrigin, uCustomTint;
      uniform vec3 uTint;
      uniform vec3 uOrigin;
      varying vec4 vColor;
      varying float vBlur;
      void main() {
        vec3 seed = fract(vec3(float(gl_VertexID) + 1.) * vec3(.1031, .11369, .13787));
        seed += dot(seed, seed.yzx + 19.19);
        seed = fract((seed.xxy + seed.yzz) * seed.zyx);
        bool ice = uSurface == ${sparkSurfaceIds.crystal};
        bool lattice = uSurface == ${sparkSurfaceIds.lattice};
        bool hologram = uSurface == ${sparkSurfaceIds.hologram};
        // Keep gl_VertexID and the visible trajectories intact. A custom origin
        // can revive the hologram mask, but never a point outside the density gate.
        if (seed.z < 1. - uDensity || (hologram && !uHasOrigin && seed.y < 1. - .09 * uSampleRatio)) {
          gl_Position = vec4(2., 2., 2., 1.);
          gl_PointSize = 1.;
          return;
        }
        vec3 world = (modelMatrix * vec4(position, 1.)).xyz;
        vec3 p = (viewMatrix * vec4(world, 1.)).xyz;
        float side = smoothstep(.05, .73, ice ? -p.x : p.x);
        float edge = smoothstep(.32, .75, abs(world.x));
        float neck = 1. - smoothstep(-1., -.48, world.y);
        float mask = ice ? max(side, .45 * edge) : max(neck, edge * (.54 + .46 * side));
        float depth = pow(seed.x, 3.);
        float drift = uTime + 6.283 * seed.y;
        float reach = ice ? .06 + side * .27 : .016 + .044 * side;
        if (lattice) {
          mask = side * smoothstep(${latticeStart}, .75, abs(p.x));
          reach = .04 + .36 * side;
        }
        if (hologram) {
          mask = smoothstep(.43, .69, abs(p.x)) * step(1. - .09 * uSampleRatio, seed.y);
          reach = .09 + .85 * seed.z;
        }
        vec2 spread = p.xy;
        if (uHasOrigin) {
          float radius = mix(.76, .52, uGradation);
          float focus = 1. - smoothstep(.075, radius, distance(world, uOrigin));
          mask = max(.14 * mask, focus);
          reach = ice ? .04 + .45 * focus : .015 + .09 * focus;
          vec3 originView = (viewMatrix * vec4(uOrigin, 1.)).xyz;
          spread = (p.xy - originView.xy) * 1.8;
        }
        if (mask == 0.) {
          gl_Position = vec4(2., 2., 2., 1.);
          gl_PointSize = 1.;
          return;
        }
        p.xy += (spread + .26 * vec2(sin(drift), cos(drift))) * reach * depth;
        p.z += .008 + reach * depth;
        gl_Position = projectionMatrix * vec4(p, 1.);
        vBlur = depth * (ice ? .4 + .6 * side : .35 + .55 * neck);
        if (lattice) vBlur = depth * .95;
        float size = .8 + 2.4 * seed.z * seed.z + vBlur * (ice ? 14. : 5.);
        if (lattice) size += 9. * vBlur;
        if (hologram) {
          vBlur = smoothstep(.81, 1., seed.x);
          size = .7 + 2.1 * seed.z + vBlur * (4. + 25. * seed.z * seed.z);
        }
        gl_PointSize = clamp(size * uHeight / (155. * -p.z), ${compact ? "1.35" : "1.0"}, 40.);
        vec3 tint = mix(vec3(.12, .95, .97), ice ? vec3(.86, .96, 1.) : vec3(.58, 1., .89), smoothstep(.4, .7, seed.y));
        float pulse = .78 + (.15 + .07 * uActivity) * sin(drift + 20. * seed.z);
        float opacity = mask * pulse * uGlow * uOpacity * (1. - .76 * vBlur);
        if (lattice) {
          tint = mix(vec3(.12, .29, 1.), vec3(.45, .68, 1.), seed.y);
          opacity *= .039;
        }
        if (hologram) {
          tint = mix(vec3(.03, .15, .95), vec3(.32, .61, 1.), fract(seed.z * 11.));
          opacity *= .39;
        }
        if (uCustomTint) tint = uTint * max(tint.r, max(tint.g, tint.b));
        vColor = vec4(tint, opacity);
      }
    `,
    fragmentShader: `
      varying vec4 vColor;
      varying float vBlur;
      void main() {
        float r = length(gl_PointCoord - .5) * 2.;
        float core = 1. - smoothstep(.15 + vBlur * .35, .65 + vBlur * .35, r);
        float halo = .22 * (1. - smoothstep(.0, 1., r));
        gl_FragColor = vec4(vColor.rgb, vColor.a * (core + halo));
      }
    `,
  });
  const sparks = new Points(geometry, material);
  sparks.renderOrder = 2;
  return Object.assign(sparks, { selectLattice: latticeSelection(sparks, points) });
}
