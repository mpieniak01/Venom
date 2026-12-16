// Runs after Three's lighting pass, before opacity, tone mapping and sRGB conversion.
export const crystalSurface = `
{
  vec3 p = vAvatarSurface;
  vec3 eye = normalize(vViewPosition);
  vec3 key = normalize(vec3(0.86, 0.62, 0.32));
  float facing = clamp(dot(normal, eye), 0.0, 1.0);
  float rim = pow(1.0 - facing, 3.0);
  float lit = max(dot(normal, key), 0.0);
  float spec = pow(max(dot(normal, normalize(key + eye)), 0.0), 28.0);
  float relief = 0.028 + 0.08 * facing + 0.74 * lit * lit + 0.6 * spec;
  vec3 silver = vec3(0.76, 0.91, 1.0);
  vec3 teal = mix(vec3(0.008, 0.87, 0.81), uTint, 0.23);

  // Use rest-space cells so jaw and eyelid morphs carry the facets with them.
  float scale = mix(124.0, 88.0, uGradation);
  vec3 grid = p * scale;
  vec3 cell = floor(grid);
  float seed = avatarHash(cell);
  float hue = avatarHash(cell + vec3(37.0, 19.0, 7.0));
  vec3 d = abs(fract(grid) - 0.5);
  float box = max(max(d.x, d.y), d.z);
  float radius = mix(0.30, 0.49, hue);
  float footprint = max(length(dFdx(grid)), length(dFdy(grid)));
  float aa = clamp(0.42 * footprint, 0.025, 0.23);
  float facet = 1.0 - smoothstep(radius - aa, radius + aa, box);
  // Fade subpixel contrast on small screens and grazing surfaces.
  float detail = 1.0 - smoothstep(0.55, 1.5, footprint);
  float focus = 0.0;
  float glowDensity = uDensity;
  if (uHasOrigin) {
    focus = 1.0 - smoothstep(0.07, mix(0.68, 0.48, uGradation), distance(p, uOrigin));
    glowDensity = min(1.0, uDensity * mix(0.65, 1.55, focus));
  }
  float grain = mix(0.28 * glowDensity, facet * step(1.0 - glowDensity, seed) * seed, detail);

  float axis = uVertical ? p.y : -p.x;
  float cluster = sin(dot(p, vec3(13.0, 8.0, 17.0))) * sin(dot(p, vec3(-6.0, 19.0, 11.0)));
  float wave = 0.5 + 0.5 * sin(axis * 12.0 + p.z * 7.0 + cluster * 2.0 - uSweepTime);
  float pulse = wave * wave * (0.25 + 0.75 * uActivity);
  float cyan = step(0.76 - 0.16 * cluster + 0.12 * lit, hue) * detail;
  vec3 base = vec3(0.12, 0.17, 0.21) * relief + teal * rim * 0.085;
  vec3 facets = mix(silver * relief, teal * (0.14 + 0.58 * relief), cyan);
  if (uDetailStrength > 0.0) {
    base = vec3(0.);
    grain = facet * step(1.0 - glowDensity, seed) * seed * detail;
  }
  base += facets * grain * (0.48 + uGlow * (0.76 + pulse));

  // Larger inclusions catch light independently of the fine pixel lattice.
  vec3 coarse = grid * 0.41;
  float gem = avatarHash(floor(coarse));
  float dist = length(fract(coarse) - 0.5);
  float width = clamp(footprint * 0.18, 0.025, 0.2);
  float core = 1.0 - smoothstep(0.18 - width, 0.18 + width, dist);
  float halo = 1.0 - smoothstep(0.0, 0.52, dist);
  float flash = pow(0.5 + 0.5 * sin(2.0 * uTime + 79.0 * gem), 5.0);
  float sparkle = step(1.0 - glowDensity * (0.31 + 0.15 * cluster + 0.33 * focus), gem)
    * (core + 0.24 * halo * halo) * (1.0 - smoothstep(1.1, 2.4, footprint));
  vec3 glint = mix(teal, silver, step(0.87, gem));
  outgoingLight = base + glint * sparkle * uGlow * (0.28 + relief + pulse + 1.7 * flash + 0.75 * focus);
}
`;
