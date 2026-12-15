import {
  AdditiveBlending, BufferAttribute, BufferGeometry, InstancedMesh, Matrix4, Mesh, Points, ShaderMaterial, Vector3,
  type IUniform, type Object3D,
} from "three";
import { MeshSurfaceSampler } from "three/addons/math/MeshSurfaceSampler.js";
import { mouthInteriorMeshName } from "./avatar-model";

export const sparkSurfaceIds = { crystal: 1, eclipse: 2, lattice: 4, nova: 5, hologram: 6 };

function areaScale(matrix: Matrix4) {
  const x = new Vector3(), y = new Vector3(), z = new Vector3();
  matrix.extractBasis(x, y, z);
  const xx = x.lengthSq(), yy = y.lengthSq(), zz = z.lengthSq();
  const tolerance = 1e-6 * Math.max(xx, yy, zz);
  const distortion = Math.max(Math.abs(xx - yy), Math.abs(xx - zz),
    Math.abs(x.dot(y)), Math.abs(x.dot(z)), Math.abs(y.dot(z)));
  return distortion <= tolerance ? xx : undefined;
}

function scaledSampler(mesh: Mesh, matrix: Matrix4) {
  const positions = mesh.geometry.attributes.position;
  const scaled = new BufferAttribute(new Float32Array(positions.count * 3), 3);
  const linear = matrix.clone().setPosition(0, 0, 0);
  const vertex = new Vector3();
  for (let i = 0; i < positions.count; i++) {
    vertex.fromBufferAttribute(positions, i).applyMatrix4(linear).toArray(scaled.array, i * 3);
  }
  const geometry = new BufferGeometry().setAttribute("position", scaled).setIndex(mesh.geometry.index);
  return new MeshSurfaceSampler(new Mesh(geometry, mesh.material)).build();
}

function meshTransforms(mesh: Mesh, parentInverse: Matrix4) {
  const matrix = new Matrix4().multiplyMatrices(parentInverse, mesh.matrixWorld);
  if (!(mesh instanceof InstancedMesh)) return [matrix];
  const local = new Matrix4();
  return Array.from({ length: mesh.count }, (_, index) => {
    mesh.getMatrixAt(index, local);
    return matrix.clone().multiply(local);
  });
}

// Weight triangles by area so fine topology around the ears doesn't attract more dust.
export function sampleAvatarSurface(root: Object3D) {
  const surfaces: { mesh: Mesh; sampler?: MeshSurfaceSampler; matrix: Matrix4; end: number }[] = [];
  let total = 0;
  root.updateWorldMatrix(true, true);
  const inverse = root.parent ? root.parent.matrixWorld.clone().invert() : new Matrix4();
  root.traverseVisible((child) => {
    if (!(child instanceof Mesh) || child.name === mouthInteriorMeshName) return;
    if (!child.geometry.attributes.position) return;
    let original: MeshSurfaceSampler | undefined;
    for (const matrix of meshTransforms(child, inverse)) {
      const factor = areaScale(matrix);
      const sampler = factor === undefined ? undefined : (original ??= new MeshSurfaceSampler(child).build());
      const weights = (sampler ?? scaledSampler(child, matrix)).distribution;
      const area = (weights?.at(-1) ?? 0) * (factor ?? 1);
      if (!Number.isFinite(area) || area <= 0) continue;
      total += area;
      surfaces.push({ mesh: child, sampler, matrix, end: total });
    }
  });
  const count = total ? 18000 : 0;
  const points = new Float32Array(count * 3);
  const vertex = new Vector3();
  let i = 0;
  for (const { mesh, sampler, matrix, end } of surfaces) {
    const limit = Math.round(count * end / total);
    if (i === limit) continue;
    // Keep only the current transformed sampler for nonuniform instances.
    const weighted = sampler ?? scaledSampler(mesh, matrix);
    const offset = new Vector3().setFromMatrixPosition(matrix);
    while (i < limit) {
      weighted.sample(vertex);
      if (sampler) vertex.applyMatrix4(matrix);
      else vertex.add(offset);
      vertex.toArray(points, i * 3);
      i++;
    }
  }
  return points;
}

export function createAvatarSparks(root: Object3D, uniforms: Record<string, IUniform>) {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(sampleAvatarSurface(root), 3));
  const material = new ShaderMaterial({
    uniforms, blending: AdditiveBlending, transparent: true, depthWrite: false,
    vertexShader: `
      uniform float uTime, uDensity, uGlow, uActivity, uHeight, uOpacity, uGradation;
      uniform int uSurface;
      uniform bool uHasOrigin;
      uniform vec3 uOrigin;
      varying vec4 vColor;
      varying float vBlur;
      void main() {
        vec3 seed = fract(vec3(float(gl_VertexID) + 1.) * vec3(.1031, .11369, .13787));
        seed += dot(seed, seed.yzx + 19.19);
        seed = fract((seed.xxy + seed.yzz) * seed.zyx);
        bool ice = uSurface == ${sparkSurfaceIds.crystal};
        bool lattice = uSurface == ${sparkSurfaceIds.lattice};
        bool nova = uSurface == ${sparkSurfaceIds.nova};
        bool hologram = uSurface == ${sparkSurfaceIds.hologram};
        if (nova && (seed.z < .993 || fract(seed.x * 17.) < 1. - uDensity)) {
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
          mask = side * smoothstep(.29, .75, abs(p.x));
          reach = .04 + .36 * side;
        }
        if (hologram) {
          mask = smoothstep(.43, .69, abs(p.x)) * step(.91, seed.y);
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
        p.xy += (spread + .26 * vec2(sin(drift), cos(drift))) * reach * depth;
        p.z += .008 + reach * depth;
        // Two receding banks of defocused light below the cheeks.
        if (nova) {
          float t = seed.x;
          float flank = seed.y < .5 ? -1. : 1.;
          p = vec3(flank * (.54 + .46 * t), -.31 - .52 * t, -4.13 + .29 * t);
          p.xy += .19 * (fract(seed.yz * 6.) - .5) + .015 * vec2(sin(drift), cos(drift));
          mask = 1.;
        }
        gl_Position = projectionMatrix * vec4(p, 1.);
        vBlur = depth * (ice ? .4 + .6 * side : .35 + .55 * neck);
        if (lattice) vBlur = depth * .95;
        float size = .8 + 2.4 * seed.z * seed.z + vBlur * (ice ? 14. : 5.);
        if (lattice) size += 9. * vBlur;
        if (nova) {
          vBlur = .66 + .3 * seed.x;
          size = 8. + 59. * pow(fract(seed.y * 17.), 2.);
        }
        if (hologram) {
          vBlur = smoothstep(.81, 1., seed.x);
          size = .7 + 2.1 * seed.z + vBlur * (4. + 25. * seed.z * seed.z);
        }
        gl_PointSize = clamp(size * uHeight / (155. * -p.z), 1., 40.);
        vec3 tint = mix(vec3(.12, .95, .97), ice ? vec3(.86, .96, 1.) : vec3(.58, 1., .89), smoothstep(.4, .7, seed.y));
        float pulse = .78 + (.15 + .07 * uActivity) * sin(drift + 20. * seed.z);
        float opacity = mask * pulse * uGlow * uOpacity * (1. - .76 * vBlur);
        if (lattice) {
          tint = mix(vec3(.12, .29, 1.), vec3(.45, .68, 1.), seed.y);
          opacity *= .039;
        }
        if (nova) {
          tint = mix(vec3(.002, .045, 1.), vec3(.005, .73, 1.), pow(fract(seed.y * 21.), 4.));
          opacity *= 1.6;
        }
        if (hologram) {
          tint = mix(vec3(.03, .15, .95), vec3(.32, .61, 1.), fract(seed.z * 11.));
          opacity *= .39;
        }
        vColor = vec4(tint, opacity * step(1. - uDensity, seed.z));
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
  return sparks;
}
