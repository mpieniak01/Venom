export const latticeLighting = `
vec3 latticeLight(vec3 skin, vec3 weights, vec2 travel) {
  float wave = pow(0.5 + 0.5 * cos(9.0 * travel.x - uSweepTime), 5.0);
  float energy = (0.19 + uGlow) * (0.75 + (0.42 + 0.46 * uActivity) * wave);
  vec3 blue = mix(vec3(0.13, 0.23, 0.78), uTint, 0.03);
  vec3 light = mix(blue, vec3(0.54, 0.71, 1.0), travel.y);
  return skin + energy * (blue * weights.x + light * weights.y + vec3(0.29, 0.49, 1.) * weights.z);
}
`;

// Wrap the rows around the resting mesh so each light follows facial morphs.
export const latticeSurface = `
{
  vec3 p = avatarFace(vAvatarSurface);
  float front = smoothstep(0.23, 0.53, p.z);
  vec2 eye = avatarEye(p, 0.085);
  float orbit = front * exp(-dot(eye * vec2(20.0, 40.0), eye));
  float lipLine = p.y + 0.50 + 0.025 * smoothstep(0.15, 0.32, abs(p.x));
  float lips = front * exp(-lipLine * lipLine * 85.0 - p.x * p.x * 11.0);

  // An even number of columns closes the seam behind the head. Bend the
  // parallels around the orbital sockets, cheekbones and lip crease.
  vec2 radial = p.xz + vec2(0.0, 0.075);
  float longitude = atan(radial.x, radial.y + 0.00001) / 6.2831853;
  float rows = mix(17.0, 50.0, uDensity);
  float columns = 2.0 * floor(rows * 2.34 + 0.5);
  float latitude = p.y - 0.44 * eye.y * orbit - 0.28 * lipLine * lips;
  latitude += 0.09 * p.z * cos(4.0 * p.y) + 0.045 * p.x * p.x;
  vec2 grid = vec2(longitude * columns, latitude * rows);
  vec2 cell = abs(fract(grid + 0.5) - 0.5);

  // Integrate small lights over the pixel footprint. At grazing angles a
  // compressed row becomes a fine ribbon instead of aliasing into stripes.
  vec2 longitudeStep = vec2(dFdx(longitude), dFdy(longitude));
  float longitudeWidth = dot(abs(longitudeStep - round(longitudeStep)), vec2(columns));
  vec2 footprint = min(vec2(longitudeWidth, fwidth(grid.y)), vec2(1.0));
  vec2 variance = vec2(0.004) + 0.0833 * footprint * footprint;
  vec2 dots = exp(-0.5 * cell * cell / variance) * inversesqrt(variance) * 0.063;
  dots = mix(dots, vec2(0.158), smoothstep(vec2(0.55), vec2(1.0), footprint));
  float core = dots.x * dots.y;
  float halo = exp(-11.0 * dot(cell, cell));
  float net = dots.x + dots.y;

  float facing = clamp(dot(normal, normalize(vViewPosition)), 0.0, 1.0);
  float edge = pow(1.0 - facing, 2.2);
  // Concentrate the light at folds, leaving the forehead almost transparent.
  float fold = normal.y * normal.y;
  float nose = front * exp(-42.0 * p.x * p.x - 56.0 * pow(abs(p.y + 0.205), 2.0));
  float ear = smoothstep(0.58, 0.71, abs(p.x)) * exp(-12.0 * p.y * p.y);
  float details = (orbit + lips + nose) * (0.084 + 1.7 * fold) + ear * (0.55 + 1.4 * fold);
  vec2 index = floor(grid + 0.5);
  index.x = mod(index.x, columns);
  float seed = avatarHash(vec3(index, 3.0));
  float silhouette = smoothstep(0.47, 0.86, -p.y) * smoothstep(0.12, 0.33, p.z)
      + smoothstep(0.55, 0.96, p.y);
  float relief = 0.074 + (2.16 + 4.0 * silhouette) * edge + details;
  float arch = max(0.0, 1.0 - pow(abs(eye.x) / 0.158, 2.0));
  float eyelid = min(abs(eye.y - 0.067 * arch), abs(eye.y + 0.051 * arch));
  float eyeLine = exp(-136.0 * eyelid) * (1.0 - smoothstep(0.143, 0.179, abs(eye.x)));
  float iris = exp(-148.0 * abs(length(avatarIris(p, eye)) - 0.043)) * uEyeOpen;
  float mouth = exp(-115.0 * abs(lipLine + 0.015 * cos(29.0 * p.x))) * lips
    * (1.0 - smoothstep(0.20, 0.26, abs(p.x)));
  float nostril = p.y + 0.27 - 0.048 * smoothstep(0.0, 0.084, abs(p.x));
  float noseLine = exp(-116.0 * abs(nostril)) * nose;
  float features = front * (eyeLine + 0.75 * iris + 1.6 * mouth) + 0.38 * nose * fold + noseLine;
  float axis = uVertical ? p.y : -p.x;
  float travel = axis;
  float field = 1.0 - 0.74 * uGradation * smoothstep(0.14, 1.1, abs(axis));
  if (uHasOrigin) {
    vec3 stretch = uVertical ? vec3(1.45, 1.0, 1.0) : vec3(1.0, 1.45, 1.0);
    travel = length((p - avatarFace(uOrigin)) * stretch);
    field = 0.47 + 2.5 * (1.0 - smoothstep(0.04, mix(1.3, 0.42, uGradation), travel));
  }
  vec3 weights = field * vec3(0.059 * edge + 0.026 * details + 0.28 * edge * silhouette,
    relief * (core * (0.83 + seed) + 0.014 * net + 0.027 * halo),
    features * (0.32 + 1.6 * core + 0.31 * net));
  vec2 path = vec2(travel, smoothstep(0.42, 2.2, details));
  vec3 skin = uDetailStrength > 0.0 ? vec3(0.) : vec3(0.0006, 0.0009, 0.0026);
  if (uCachePass == 3) outgoingLight = weights;
  else if (uCachePass == 4) outgoingLight = vec3(path, 1.);
  else outgoingLight = latticeLight(skin, weights, path);
}
`;
