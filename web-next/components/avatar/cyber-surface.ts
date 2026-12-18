export const cyberLighting = `
vec3 cyberLight(vec3 skin, vec3 optics, vec3 trace) {
  vec3 cyan = mix(vec3(0.025, 0.72, 1.0), uTint, 0.17);
  float energy = (0.18 + uGlow) * (0.85 + 0.31 * uActivity);
  float pulse = pow(0.5 + 0.5 * cos(13.0 * trace.y - uSweepTime), 6.0);
  float signal = trace.x * (0.35 + 0.9 * pulse + 0.9 * trace.z);
  return skin + energy * (cyan * (optics.x + signal)
      + vec3(1., 0.47, 0.13) * optics.y + vec3(1., 0.91, 0.79) * optics.z);
}
`;

// Coordinates follow the normalized, forward-facing rest pose of Tripo P2.
export const cyberSurface = `
{
  vec3 p = avatarFace(vAvatarSurface);
  vec3 viewDir = normalize(vViewPosition);
  float front = smoothstep(0.18, 0.46, p.z);

  // Narrow grazing lights keep the mid-face in shadow.
  vec3 key = normalize(vec3(1.0, 0.29, -0.29));
  vec3 edge = normalize(vec3(-1.0, 0.12, -0.3));
  float rim = pow(1.0 - clamp(dot(viewDir, normal), 0.0, 1.0), 3.0);
  float keyLight = max(0.0, dot(normal, key));
  float warmLight = max(0.0, dot(normal, edge));
  float spec = max(0.0, dot(normal, normalize(key + viewDir)));
  float reflection = max(0.0, dot(normal, normalize(edge + viewDir)));
  float grain = avatarHash(floor(p * 242.0));
  float side = smoothstep(0.15, 0.59, abs(p.x));
  float shine = (0.42 + 0.58 * side) * (0.87 + grain * 0.24);
  outgoingLight *= vec3(0.028, 0.027, 0.043);
  outgoingLight += vec3(0.0019, 0.0014, 0.003) * grain;
  outgoingLight += shine * (vec3(0.105, 0.53, 0.93) * (0.21 * keyLight * keyLight
      + 0.43 * pow(spec, 24.0) + rim * (0.05 + 0.74 * keyLight))
    + vec3(0.62, 0.91, 1.0) * pow(spec, 74.0) * 0.81
    + vec3(1.0, 0.58, 0.31) * (0.40 * pow(reflection, 51.0)
      + 0.11 * warmLight * warmLight + 0.41 * rim * warmLight));

  if (uDetailStrength > 0.0) outgoingLight = vec3(0.);
  // Amber light fills the left aperture. The opposite iris remains in shadow.
  vec2 eye = avatarEye(p, 0.085);
  float lens = 1.0 - smoothstep(0.77, 1.05, abs(eye.y) / 0.056 + pow(abs(eye.x) / 0.136, 2.0));
  vec2 opticCenter = avatarIris(p, eye);
  float radius = length(opticCenter);
  float iris = smoothstep(0.012, 0.022, radius) * (1.0 - smoothstep(0.046, 0.052, radius));
  float spokes = 0.72 + 0.21 * cos(29.0 * atan(opticCenter.y, opticCenter.x + 0.00001) + 60.0 * radius + grain * 3.0);
  float glint = 1.0 - smoothstep(0.003, 0.011, length(opticCenter - vec2(-0.012, 0.015)));
  float left = 1.0 - step(0.0, p.x);
  float socket = exp(-dot(eye * vec2(37., 138.), eye));
  float brow = eye.y - 0.114 - 0.033 * sin(13.0 * eye.x);
  float browMask = exp(-850.0 * brow * brow - 48.0 * eye.x * eye.x);
  float lip = exp(-180.0 * pow(abs(p.y + 0.5), 2.0) - 13.0 * p.x * p.x);
  outgoingLight *= 1.0 - front * max(0.62 * lip, max(0.78 * browMask, 0.76 * socket));
  float pupil = 1.0 - smoothstep(0.016, 0.027, radius);
  float sclera = smoothstep(0.047, 0.057, radius);
  float shadow = 1.0 - smoothstep(0.004, 0.048, abs(eye.y + 0.005));
  float aperture = uEyeOpen * (0.03 * socket + lens * shadow * (0.18 * (1.0 - pupil) + 1.28 * iris * spokes));
  float arch = eye.y - 0.079 + 2.3 * eye.x * eye.x;
  float eyeRail = exp(-142.0 * abs(arch) - 33.0 * eye.x * eye.x) * (1.0 - smoothstep(0.14, 0.19, abs(eye.x)));
  vec3 optics = front * vec3(0.048 * (1. - left) * aperture + eyeRail * (0.08 + 1.24 * left),
    left * aperture, uEyeOpen * (glint * 0.68 + left * lens * shadow * (0.24 * iris + 0.23 * sclera)));

  // The travelling signal branches from the cheek implant or a user-selected node.
  vec3 source = uHasOrigin ? avatarFace(uOrigin) : vec3(-0.342, -0.046, 0.62);
  vec3 delta = p - source;
  float reach = length(delta * (uVertical ? vec3(1.65, 1.0, 1.0) : vec3(1.0, 1.65, 1.0)));
  float focus = 1.0 - smoothstep(0.04, mix(0.58, 0.26, uGradation), reach);

  // Each pair of endpoints describes a trace on the brow, temple or cheek.
  const vec4 traces[] = vec4[](
    vec4(-0.51, 0.19, -0.51, 0.29), vec4(-0.51, 0.29, -0.40, 0.36),
    vec4(-0.40, 0.36, -0.18, 0.29), vec4(-0.18, 0.29, -0.09, 0.22),
    vec4(-0.40, 0.36, -0.40, 0.78), vec4(-0.22, 0.31, -0.22, 0.55),
    vec4(-0.22, 0.55, -0.13, 0.64), vec4(-0.13, 0.64, 0.37, 0.64),
    vec4(-0.50, 0.13, -0.50, -0.07), vec4(-0.50, -0.07, -0.38, -0.20),
    vec4(-0.38, -0.20, -0.21, -0.15), vec4(-0.21, -0.15, -0.17, 0.04),
    vec4(-0.17, 0.04, -0.09, 0.12), vec4(-0.50, -0.07, -0.60, -0.17),
    vec4(0.12, 0.08, 0.29, -0.06), vec4(0.29, -0.06, 0.29, 0.06),
    vec4(0.53, 0.32, 0.53, -0.23), vec4(0.53, -0.23, 0.36, -0.40),
    vec4(0.36, -0.40, 0.36, -0.54), vec4(0.36, -0.54, 0.17, -0.73)
  );
  float wire = 1.0;
  float node = 1.0;
  for (int i = 0; i < traces.length(); ++i) {
    vec2 offset = p.xy - traces[i].xy;
    vec2 span = traces[i].zw - traces[i].xy;
    vec2 nearest = offset - span * clamp(dot(offset, span) / dot(span, span), 0.0, 1.0);
    wire = min(wire, dot(nearest, nearest));
    node = min(node, dot(offset, offset));
  }
  float pixel = clamp(length(fwidth(p.xy)), 0.002, 0.02);
  float line = 1.0 - smoothstep(0.0, pixel + 0.001, sqrt(wire));
  float plate = smoothstep(-0.2, -0.159, p.y + 0.33 * (p.x + 0.38))
      * (1.0 - smoothstep(0.025, 0.1, p.y)) * (1.0 - smoothstep(-0.21, -0.14, p.x))
      * smoothstep(-0.54, -0.46, p.x);
  outgoingLight *= 1.0 - front * plate * 0.65;
  optics *= 1.0 - front * plate * 0.65;
  float led = exp(-node * 14000.0) + 0.13 * exp(-node * 940.0);
  float tick = step(0.81, fract(p.y * 22.0 + p.x * 17.0));
  float rail = exp(-180.0 * abs(p.y + 0.458)) * smoothstep(0.34, 0.56, abs(p.x))
    * (1.0 - smoothstep(0.56, 0.63, abs(p.x)));
  float data = step(0.92, avatarHash(floor(p * 24.0))) * exp(-42.0 * dot(fract(p.xy * 24.0)-0.5, fract(p.xy * 24.0)-0.5));
  float amplitude = front * uDensity * (line * (0.11 + tick * 0.2) + led * 1.95
      + 0.53 * rail + data * (0.06 + 0.62 * side) * smoothstep(-0.49, -0.07, p.y));

  // A skew grid folds around the selected point, including side and rear views.
  vec2 plane = abs(source.x) > abs(source.z) ? delta.zy : delta.xy;
  if (abs(source.y) > max(abs(source.x), abs(source.z))) plane = delta.xz;
  vec2 grid = (plane + vec2(0.32, 0.21) * sin(plane.yx * 24.0) * 0.04) * (9.0 + uDensity * 16.0);
  grid.x += grid.y * 0.44;
  vec3 edges = abs(fract(vec3(grid, grid.x - grid.y) + 0.5) - 0.5);
  float width = clamp(pixel * 9.0, 0.026, 0.16);
  float net = 1.0 - smoothstep(0.0, width, min(edges.z, min(edges.x, edges.y)));
  float junction = 1.0 - smoothstep(0.0, 0.12, length(edges.xy));
  amplitude += focus * (uDensity * (0.061 * net + 0.24 * junction)
      + 0.014 + 1.7 * exp(-reach * reach * 5200.0));
  vec3 trace = vec3(amplitude, reach, focus);
  if (uCachePass == 4) outgoingLight = optics;
  else if (uCachePass == 5) outgoingLight = vec3(trace.xy, 1.);
  else if (uCachePass == 0) outgoingLight = cyberLight(outgoingLight, optics, trace);
}
`;
