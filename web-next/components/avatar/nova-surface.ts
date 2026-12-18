// The star field and irises share the calibrated face space.
export const novaSurface = `
{
  vec3 p = avatarFace(vAvatarSurface);
  float front = smoothstep(0.22, 0.49, p.z);
  vec2 eye = avatarEye(p, 0.075);
  float energy = (0.12 + 1.08 * uGlow) * (0.83 + 0.30 * uActivity);
  vec3 blue = vec3(0.003, 0.115, 1.0);
  vec3 cyan = mix(vec3(0.026, 0.82, 1.0), uTint, 0.13);

  // A cool rim separates the silhouette from the sky without floating sprites.
  vec3 viewDir = normalize(vViewPosition);
  vec3 key = normalize(vec3(-0.64, 0.78, 0.45));
  float keyLight = max(0.0, dot(normal, key));
  float sheen = pow(max(0.0, dot(normal, normalize(key + viewDir))), 46.0);
  float rim = pow(1.0 - clamp(dot(viewDir, normal), 0.0, 1.0), 3.2);
  float grain = avatarHash(floor(p * 325.0));
  float brow = eye.y - 0.107 - 0.047 * sin(11.0 * eye.x);
  float shade = exp(-680.0 * brow * brow - 40.0 * eye.x * eye.x);
  float socket = exp(-dot(eye * vec2(41., 140.), eye));
  float edge = max(0.0, dot(normal, normalize(vec3(0.91, 0.36, -0.5))));
  outgoingLight = vec3(0.002, 0.003, 0.009) + vec3(0.018, 0.015, 0.031) * keyLight;
  outgoingLight += vec3(0.042, 0.066, 0.108) * sheen;
  outgoingLight += energy * (vec3(0.09, 0.38, 1.) * edge * edge * (0.26 + 0.7 * rim)
    + vec3(0.054, 0.042, 0.25) * rim);
  outgoingLight *= (0.94 + 0.12 * grain) * (1.0 - 0.82 * front * max(shade, socket));

  // Relocating the star field leaves the glowing irises attached to the eyes.
  vec3 offset = uHasOrigin ? p - avatarFace(uOrigin) : vec3(p.x, p.y - 0.105, p.z - 0.61);
  float spread = mix(1.45, 0.8, uGradation);
  // Tilt the default nebula across the temples. A picked origin stays isotropic.
  vec3 field = uHasOrigin ? offset / 0.39
    : vec3(offset.x, offset.y - 0.46 * offset.x, offset.z) / vec3(0.61, 0.255, 0.46);
  float mask = exp(-dot(field, field) / (spread * spread));
  if (!uHasOrigin) {
    mask *= front;
  }
  float axis = uVertical ? offset.y : offset.x;
  float wave = 0.84 + 0.16 * cos(axis * 17.0 - uSweepTime);
  float intensity = energy * mask * wave * smoothstep(0.002, 0.02, mask);
  if (uDetailStrength > 0.0) outgoingLight = vec3(0.);
  outgoingLight += blue * intensity * (0.063 + 0.16 * rim);

  // Three sizes of model-space sparks, with a soft halo around the largest.
  float footprint = max(length(dFdx(p)), length(dFdy(p)));
  if (intensity > 0.0 && uDensity > 0.0) {
    for (int layer = 0; layer < 3; ++layer) {
      float scale = layer == 0 ? 12.0 : (layer == 1 ? 29.0 : 72.0);
      vec3 grid = p * scale;
      vec3 cell = floor(grid);
      float seed = avatarHash(cell);
      vec3 jitter = vec3(seed, avatarHash(cell + 17.0), avatarHash(cell + 37.0));
      vec3 delta = fract(grid) - mix(vec3(0.3), vec3(0.7), jitter);
      float strength = avatarHash(cell + 53.0);
      float radius = 0.087 + 0.13 * strength;
      float width = max(radius, min(0.44, 0.68 * footprint * scale));
      float d2 = dot(delta, delta);
      float spark = exp(-2.2 * d2 / (width * width)) * (radius * radius) / (width * width);
      float halo = layer == 0 ? 0.16 * max(0.0, exp(-30.0 * d2) - 0.04) : 0.;
      float flicker = 0.68 + 0.32 * sin(2.0 * uTime + seed * 6.283185);
      float light = step(1.0 - uDensity, seed) * intensity * flicker * (0.45 + 6.5 * strength * strength);
      float weight = layer == 2 ? 0.68 : 1.34;
      outgoingLight += weight * light * (mix(blue, cyan, 0.58 * strength * strength) * spark + blue * halo);
    }
  }

  // The almond-shaped aperture follows the blink morph via rest coordinates.
  float aperture = 1.0 - smoothstep(0.76, 1.05, abs(eye.y) / 0.052 + pow(abs(eye.x) / 0.136, 2.0));
  vec2 opticCenter = avatarIris(p, eye);
  float r = length(opticCenter);
  float iris = 1.0 - smoothstep(0.048, 0.061, r);
  float ring = 1.0 - smoothstep(0.001, 0.007, abs(r - 0.042));
  float pupil = smoothstep(0.013, 0.021, r);
  float rays = 0.78 + 0.22 * cos(33.0 * atan(opticCenter.y, opticCenter.x + 0.00001) + grain * 2.0);
  float pulse = 0.92 + 0.08 * sin(uTime * 2.0);
  float haze = exp(-68.0 * r * r);
  vec2 reflection = opticCenter + vec2(0.014,-0.012);
  float glint = exp(-21000.0 * dot(reflection, reflection));
  float lid = eye.y - 0.057 + 2.85 * eye.x * eye.x;
  float lash = exp(-156.0 * abs(lid)) * (1.0 - smoothstep(0.13, 0.2, abs(eye.x)));
  float lens = aperture * (1.0 - smoothstep(0.011, 0.055, abs(eye.y)));
  outgoingLight *= 1.0 - 0.96 * front * max(lash, socket);
  outgoingLight += front * energy * pulse * uEyeOpen * (
    blue * (0.019 * haze + lens * 0.09 * pupil + lash * 0.068)
    + cyan * lens * pupil * (0.026 + 0.64 * iris * rays + 0.52 * ring)
    + vec3(2.1) * glint * aperture);
}
`;
