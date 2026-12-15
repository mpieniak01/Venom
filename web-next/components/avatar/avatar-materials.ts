import {
  ACESFilmicToneMapping, DirectionalLight, Group, HemisphereLight, MeshStandardMaterial, NoToneMapping,
  PMREMGenerator, SRGBColorSpace, Texture, type Scene, type WebGLRenderer, type WebGLRenderTarget,
} from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import type { AvatarDisplay } from "./avatar-state";

export function createAvatarMaterials(scene: Scene, renderer: WebGLRenderer) {
  const effects = new Group();
  const studio = new Group();
  const light = (color: number, strength: number, x: number, y: number, z: number) => {
    const lamp = new DirectionalLight(color, strength);
    lamp.position.set(x, y, z);
    return lamp;
  };
  effects.add(new HemisphereLight(0xd2f5ff, 0x263e48, 1.9),
    light(0xddfaff, 2.8, -2.5, 3.6, 4), light(0x55e7ed, 2.6, 3.2, 1, -3));
  studio.add(new HemisphereLight(0xfffaff, 0xffefd9, 0.68),
    light(0xfff2dc, 2.1, 3, 5, 4), light(0xd4e7ff, 1.05, -3, 1, 3), light(0xffffee, 2.2, -1, 2, -2));
  scene.add(effects, studio);
  const skin = new MeshStandardMaterial({ roughness: 0.68, transparent: true });
  let environment: WebGLRenderTarget | undefined;
  let mode: AvatarDisplay["material"] | undefined;

  function update(display: AvatarDisplay, flipY: boolean, opacity: number) {
    if (mode !== display.material) {
      mode = display.material;
      const original = mode === "original";
      studio.visible = original || mode === "color" || mode === "texture";
      effects.visible = !studio.visible;
      if (original && !environment) {
        const room = new RoomEnvironment();
        const generator = new PMREMGenerator(renderer);
        environment = generator.fromScene(room, 0.03);
        generator.dispose();
        room.dispose();
      }
      scene.environment = original && environment ? environment.texture : null;
      scene.environmentIntensity = 0.76;
      renderer.toneMapping = original ? ACESFilmicToneMapping : NoToneMapping;
      renderer.toneMappingExposure = original ? 0.63 : 1;
    }
    const image = mode === "texture" ? display.skinTexture : undefined;
    if (skin.map?.image !== image || (skin.map && skin.map.flipY !== flipY)) {
      skin.map?.dispose();
      skin.map = image ? new Texture(image) : null;
      if (skin.map) {
        skin.map.flipY = flipY;
        skin.map.colorSpace = SRGBColorSpace;
        skin.map.needsUpdate = true;
      }
      skin.needsUpdate = true;
    }
    skin.color.set(image ? "#ffffff" : display.skinColor ?? "#c78c68");
    skin.opacity = opacity;
    return skin;
  }

  return {
    update,
    dispose() {
      environment?.dispose();
      skin.map?.dispose();
      skin.dispose();
    },
  };
}
