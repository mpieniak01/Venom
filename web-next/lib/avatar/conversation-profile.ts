import {
  builtInAvatarModels, conversationAvatarProfileChangedEvent, readAvatarModelFile,
  type ConversationAvatarProfile,
} from "./model-library";

const endpoint = "/api/v1/avatar/profile";
type Asset = "model" | "skin" | "iris" | "lips";
type Snapshot = {
  revision: string;
  profile: ConversationAvatarProfile;
  assets: Partial<Record<Asset, string>>;
};
export type SharedAvatar = { profile: ConversationAvatarProfile; model?: File };

function faceOf({ appearance }: ConversationAvatarProfile) {
  return appearance.mode === "natural" ? appearance.naturalFace : appearance.face;
}

function uploadTexture(data: FormData, key: Exclude<Asset, "model">, file: File) {
  const extensions: Record<string, string> = { "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp" };
  const extension = extensions[file.type];
  data.set(key, file, extension ? `${key}.${extension}` : file.name);
}

export async function publishAvatar(profile: ConversationAvatarProfile, model?: File) {
  const data = new FormData();
  const { appearance, modelId } = profile;
  const face = faceOf(profile);
  const natural = appearance.mode === "natural";
  const active = { ...appearance, face: natural ? undefined : face, naturalFace: natural ? face : undefined };
  data.set("profile", JSON.stringify({ ...profile, appearance: active },
    (key, value) => key === "texture" ? undefined : value));
  if (!builtInAvatarModels.some(entry => entry.id === modelId)) {
    data.set("model", model ?? await readAvatarModelFile(modelId));
  }
  if (appearance.mode === "texture" && appearance.texture) uploadTexture(data, "skin", appearance.texture);
  for (const key of ["iris", "lips"] as const) {
    const region = face?.[key];
    if (region?.mode === "texture" && region.texture) uploadTexture(data, key, region.texture);
  }
  const response = await fetch(endpoint, { method: "POST", body: data });
  if (!response.ok) throw new Error("Avatar publication failed");
  window.dispatchEvent(new Event(conversationAvatarProfileChangedEvent));
}

async function download(snapshot: Snapshot, key: Asset, signal: AbortSignal) {
  const name = snapshot.assets[key];
  if (!name) return undefined;
  const response = await fetch(`${endpoint}/assets/${key}?revision=${snapshot.revision}`, { cache: "no-store", signal });
  if (!response.ok) throw new Error("Avatar asset unavailable");
  const extension = name.split(".").pop();
  const imageSubtype = extension === "jpg" ? "jpeg" : extension;
  const type = key === "model" ? "application/octet-stream" : `image/${imageSubtype}`;
  return new File([await response.blob()], name, { type });
}

async function resolveSnapshot(snapshot: Snapshot, signal: AbortSignal): Promise<SharedAvatar> {
  const { profile } = snapshot;
  const face = faceOf(profile);
  const [model, skin, iris, lips] = await Promise.all(
    (["model", "skin", "iris", "lips"] as const).map(key => download(snapshot, key, signal)),
  );
  if (skin) profile.appearance.texture = skin;
  if (iris && face?.iris) face.iris.texture = iris;
  if (lips && face?.lips) face.lips.texture = lips;
  return { profile, model };
}

// Studio only needs the asset payload on first load.
export function watchAvatar(onChange: (avatar?: SharedAvatar) => void, includeAssets: boolean | "initial",
                            onFailure: () => void, savedRevision?: { current: string | null | undefined }) {
  let revision = savedRevision?.current;
  let generation = 0;
  let offline = false;
  let timer: number;
  let pending: AbortController | undefined;
  async function refresh() {
    window.clearTimeout(timer);
    pending?.abort();
    const current = ++generation;
    if (document.hidden && revision !== undefined) return;
    pending = new AbortController();
    const { signal } = pending;
    try {
      const response = await fetch(endpoint, { cache: "no-store", signal });
      if (!response.ok) throw new Error("Avatar profile unavailable");
      const snapshot: Snapshot | null = await response.json();
      const next = snapshot?.revision ?? null;
      if (current !== generation || (revision === next && !offline)) return;
      const downloadAssets = includeAssets === true || (includeAssets === "initial" && revision === undefined);
      const avatar = snapshot && downloadAssets ? await resolveSnapshot(snapshot, signal) : snapshot;
      if (current !== generation) return;
      revision = next;
      if (savedRevision) savedRevision.current = next;
      offline = false;
      onChange(avatar ?? undefined);
    } catch {
      if (current === generation) {
        offline = true;
        onFailure();
      }
    } finally {
      if (current === generation && !document.hidden) timer = window.setTimeout(refresh, 5000);
    }
  }
  void refresh();
  window.addEventListener(conversationAvatarProfileChangedEvent, refresh);
  window.addEventListener("focus", refresh);
  document.addEventListener("visibilitychange", refresh);
  return () => {
    generation++;
    pending?.abort();
    window.clearTimeout(timer);
    window.removeEventListener(conversationAvatarProfileChangedEvent, refresh);
    window.removeEventListener("focus", refresh);
    document.removeEventListener("visibilitychange", refresh);
  };
}
