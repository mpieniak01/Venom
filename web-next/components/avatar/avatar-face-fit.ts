import { Float32BufferAttribute, MathUtils, Matrix4, Vector3, Vector4, type Mesh } from "three";

// Dimensions in the centered 2.2-unit rest pose, facing the viewer.
// The vertex count and aspect ratios identify the mesh independently of its
// filename, display name, file units and the currently selected camera view.
const profiles = [
  {
    name: "Mira", vertices: 44439, width: 0.671715, depth: 0.78212, front: "+X",
    center: -0.003, eyeX: 0.278, eyeY: 0.305, eyeZ: 0.571,
    halfWidth: 0.129, height: 0.089, slope: 0.09, cornerDrop: 0.017,
    noseY: -0.049, lipX: 0.001, lipY: -0.237, halfMouth: 0.195, chinY: -0.559,
    lipOffsets: [-12, -8, 0, 4, 0, -3, 0, 2, -4, -12, -12],
  },
  {
    name: "Vega", vertices: 41016, width: 0.63361, depth: 0.7489, front: "+X",
    center: 0.010, eyeX: 0.260, eyeY: 0.291, eyeZ: 0.622,
    halfWidth: 0.136, height: 0.087, slope: 0.16, cornerDrop: 0.023,
    noseY: -0.096, lipX: 0.009, lipY: -0.272, halfMouth: 0.194, chinY: -0.543,
    lipOffsets: [-8, 0, 4, 4, 0, -4, 0, 4, 1, -4, -9],
  },
  {
    name: "Tutankhamun", vertices: 70506, width: 0.8212, depth: 0.82413, front: "+X",
    center: -0.006, eyeX: 0.185, eyeY: 0.483, eyeZ: 0.484,
    halfWidth: 0.098, height: 0.059, slope: 0.10, cornerDrop: 0.006,
    noseY: 0.285, lipX: 0.014, lipY: 0.159, halfMouth: 0.135, chinY: -0.023,
    lipOffsets: [-6, 0, 5, 7, 2, 3, 7, 3, -3, -11, -13],
  },
  {
    name: "Tripo OBJ", vertices: 46404, width: 0.61787, depth: 0.73395, front: "+Z",
    center: 0.004, eyeX: 0.238, eyeY: 0.153, eyeZ: 0.550,
    halfWidth: 0.125, height: 0.081, slope: 0.15, cornerDrop: 0.005,
    noseY: -0.175, lipX: 0.003, lipY: -0.357, halfMouth: 0.177, chinY: -0.661,
    lipOffsets: [-14, -14, 0, 11, 0, -9, 4, 5, -4, -14, -12],
  },
  {
    name: "Tripo P2", vertices: 46401, width: 0.75085, depth: 0.85540, front: "+X",
    center: 0, eyeX: 0.316, eyeY: 0.159, eyeZ: 0.61,
    halfWidth: 0.157, height: 0.116, slope: 0.085, cornerDrop: 0,
    noseY: -0.27, lipX: 0, lipY: -0.502, halfMouth: 0.294, chinY: -0.9,
    lipOffsets: [-19, -8, 0, 16, 14, 0, 14, 15, 3, -8, -19],
  },
] as const;

export type AvatarFaceProfile = typeof profiles[number];

export function avatarFaceProfile(size: Vector3, vertices: number) {
  return profiles.find(({ width, depth, front, vertices: count }) =>
    count === vertices && Math.abs((front === "+X" ? size.z : size.x) / size.y - width) < 0.0002
    && Math.abs((front === "+X" ? size.x : size.z) / size.y - depth) < 0.0002);
}

// Sampled offsets in thousandths of a portrait unit from left corner to right.
export function avatarLipSeam(x: number, face: {
  lipX: number; lipY: number; halfMouth: number; lipOffsets: readonly number[];
}) {
  const { lipX, lipY, halfMouth, lipOffsets } = face;
  const sample = MathUtils.clamp((x - lipX) / halfMouth + 1, 0, 2) * (lipOffsets.length - 1) / 2;
  const i = Math.min(Math.floor(sample), lipOffsets.length - 2);
  return lipY + MathUtils.lerp(lipOffsets[i], lipOffsets[i + 1], sample - i) / 1000;
}

export function fitAvatarFace(size: Vector3, vertices: number) {
  const profile = avatarFaceProfile(size, vertices);
  if (!profile || profile.name === "Tripo P2") return undefined;
  const { center, eyeX, eyeY, eyeZ, lipX, lipY, noseY, chinY } = profile;
  // Align both pupils and the lip seam to the original Tripo P2 shader space.
  const sx = 0.316 / eyeX;
  const sy = 0.659 / (eyeY - lipY);
  const skew = sx * (lipX - center) / (eyeY - lipY);
  const transform = new Matrix4().set(
    sx, skew, 0, -sx * center - skew * eyeY,
    0, sy, 0, 0.159 - sy * eyeY,
    0, 0, 0.61 / eyeZ, 0,
    0, 0, 0, 1,
  );
  const eye = new Vector4(0.157 / (sx * profile.halfWidth), 0.116 / (sy * profile.height),
    profile.slope * sy / sx, profile.cornerDrop * sy);
  const shape = new Vector4(0.159 + sy * (noseY - eyeY), 0.159 + sy * (chinY - eyeY),
    0.235 / (sx * profile.halfMouth), sx / sy);
  return { name: profile.name, front: profile.front, transform, eye, shape, eyeX, eyeY, eyeZ };
}

// Keep the eye line in the upper third, even for busts where the head takes
// up only a fraction of the mesh. The camera looks slightly down at the origin.
export function portraitFraming(face: NonNullable<ReturnType<typeof fitAvatarFace>>,
  zoom: number, distance: number, fov: number, fit: number) {
  const scale = 1 + (zoom + Math.min(0.5, Math.max(0, 0.27 / face.eyeX - 1))) * fit;
  const elevation = face.eyeY - cameraPitch * face.eyeZ;
  const span = 2 * (distance - face.eyeZ) * Math.tan(fov * Math.PI / 360);
  const top = (0.15 + 0.06 * zoom - scale * elevation / span) * fit;
  return { scale, top };
}

export const cameraPitch = 0.034;

export const faceShader = `
  uniform mat4 uFaceTransform;
  uniform vec4 uFaceShape, uEyeShape;
  vec3 avatarFace(vec3 position) {
    if (uFaceShape.w == 0.0) return position;
    vec3 p = (uFaceTransform * vec4(position, 1.)).xyz;
    // Smooth corrections vanish at the eyes and lip seam. Keep the grid
    // continuous across the nose and taper the width adjustment at the cheeks.
    float nose = smoothstep(-0.5, uFaceShape.x, p.y) * (1. - smoothstep(uFaceShape.x, 0.159, p.y));
    float chin = 1. - smoothstep(uFaceShape.y, -0.5, p.y);
    p.y += (-0.27 - uFaceShape.x) * nose + (-0.90 - uFaceShape.y) * chin;
    float lips = (1. - smoothstep(0.0, 0.21, abs(p.y + 0.5))) * (1. - smoothstep(0.24, 0.44, abs(p.x)));
    p.x *= mix(1., uFaceShape.z, lips);
    return p;
  }
  vec2 avatarEye(vec3 p, float slope) {
    vec2 eye = vec2(abs(p.x) - 0.316, p.y - 0.159);
    if (uFaceShape.w == 0.0) return vec2(eye.x, eye.y - slope * eye.x);
    float corner = smoothstep(0., 0.157, abs(eye.x) * uEyeShape.x);
    eye.y += uEyeShape.w * corner - uEyeShape.z * eye.x;
    return eye * uEyeShape.xy;
  }
  // Only the lids follow the canthus slope. Cancel the nonuniform face
  // scaling for the circular iris. A zero ratio selects the original shader.
  vec2 avatarIris(vec3 p, vec2 eye) {
    if (uFaceShape.w == 0.0) return eye;
    return vec2(eye.x, (p.y - 0.159) * uFaceShape.w * uEyeShape.x);
  }
`;

type EyeFit = readonly [x: number, y: number, radius: number, z: number];
type LipFit = readonly [depth: number, upper: number, lower: number];
type RegionFit = readonly [left: EyeFit, right: EyeFit, lips: LipFit];

// Centers and depths measured on each frontal rest mesh. Lip heights follow
// the visible contour above and below the profile's sampled crease.
const regions: Record<AvatarFaceProfile["name"], RegionFit> = {
  "Tripo P2": [[-0.316, 0.159, 0.066, 0.611], [0.304, 0.166, 0.066, 0.619], [0.735, 0.094, 0.084]],
  Mira: [[-0.277, 0.305, 0.053, 0.571], [0.263, 0.307, 0.054, 0.575], [0.714, 0.045, 0.052]],
  Vega: [[-0.249, 0.292, 0.049, 0.621], [0.247, 0.296, 0.051, 0.628], [0.652, 0.045, 0.057]],
  Tutankhamun: [[-0.174, 0.483, 0.039, 0.486], [0.163, 0.487, 0.040, 0.491], [0.658, 0.041, 0.044]],
  "Tripo OBJ": [[-0.223, 0.158, 0.044, 0.548], [0.226, 0.157, 0.045, 0.548], [0.670, 0.052, 0.054]],
};

export const avatarFaceRegionAttribute = "avatarRegionRestPosition";

export function setAvatarFaceRegionCoordinates(mesh: Mesh, profile: AvatarFaceProfile, toPortrait: Matrix4, preRigged: boolean) {
  const positions = mesh.geometry.attributes.position;
  const coordinates = new Float32BufferAttribute(new Float32Array(4 * positions.count), 4);
  const point = new Vector3();
  // Tripo 2's native split follows a slightly shallower curve than the
  // procedural cut used when importing the original archival FBX.
  const seam = preRigged && profile.name === "Tripo P2"
    ? { ...profile, lipOffsets: [7, 5, 2, 12, 8, 0, 8, 12, 2, 5, 7] } : profile;
  for (let i = 0; i < positions.count; i++) {
    point.fromBufferAttribute(positions, i).applyMatrix4(toPortrait);
    coordinates.setXYZW(i, point.x, point.y, point.z, point.y - avatarLipSeam(point.x, seam));
  }
  mesh.geometry.setAttribute(avatarFaceRegionAttribute, coordinates);
  const [left, right, lips] = regions[profile.name];
  return { left, right, lips, mouth: [profile.lipX, profile.halfMouth] as const, eye: profile };
}
export type AvatarFaceRegionFit = ReturnType<typeof setAvatarFaceRegionCoordinates>;

export function namedAvatarFaceRegion(name: string) {
  switch (name.toLowerCase().replaceAll(/[^a-z]/g, "")) {
    case "iris": case "irises": case "leftiris": case "rightiris": case "liris": case "riris":
    case "irisleft": case "irisright": case "irisl": case "irisr":
      return "iris";
    case "lip": case "lips": case "upperlip": case "lowerlip": case "lipupper": case "liplower":
      return "lips";
  }
}
