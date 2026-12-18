import {
  builtInAvatarEffects, cinematicAvatarEffects, hologramAvatarEffect, portraitAvatarEffects, resolveAvatarEffect,
  type AvatarEffect, type AvatarEffectAssignment, type AvatarEffectOrigin, type AvatarEffectSettings, type AvatarEffectSource,
} from "./effect-presets";
import { isIrisPreset, type IrisPreset } from "./iris-presets";
import { isLipPreset, type LipPreset } from "./lip-presets";
import type { AvatarFront } from "@/components/avatar/avatar-state";

export type AvatarModelFormat = "fbx" | "glb" | "gltf" | "obj";

export type AvatarFaceRegion = "iris" | "lips";

export type AvatarFaceAppearance<TTexture = File> = {
  mode: "original" | "color" | "texture";
  color: string;
  strength: number;
  texture?: TTexture;
  irisPreset?: IrisPreset;
  lipPreset?: LipPreset;
  sclera?: "auto" | "white" | "off";
};

export type AvatarFaceRegions<TTexture = File> = Partial<Record<AvatarFaceRegion, AvatarFaceAppearance<TTexture>>>;

export const skinPresets = ["marble", "malachite"] as const;
export type SkinPreset = typeof skinPresets[number];

export function skinPresetUrl(preset: SkinPreset) {
  return `/avatar/skin/${preset}.webp`;
}

export type AvatarAppearance = {
  mode: "neural" | "clay" | "pearl" | "copper" | "natural" | "original" | "color" | "texture";
  skinPreset?: SkinPreset;
  color: string;
  texture?: File;
  // Absent in older model checkpoints and published conversation profiles.
  effectMode?: "overlay" | "full" | "legacy";
  overlay?: boolean;
  overlayStrength?: number;
  face?: AvatarFaceRegions;
  naturalFace?: AvatarFaceRegions;
};

export type AvatarView = { azimuth: number; polar: number; distanceScale?: number };

export type ConversationAvatarProfile = {
  modelId: string;
  modelName: string;
  appearance: AvatarAppearance;
  effect: AvatarEffectSettings & { id?: string; name?: string };
  effectsVisible: boolean;
  hasEffect?: boolean;
  front?: AvatarFront;
  view?: AvatarView;
  jaw?: number | null;
  blink?: number | null;
};

export const conversationAvatarProfileChangedEvent = "venom:conversation-avatar-profile";

export function activeAvatarFace(appearance: AvatarAppearance): AvatarFaceRegions | undefined {
  if (appearance.mode !== "natural") return appearance.face;
  return {
    iris: { mode: "texture", irisPreset: "brownlight", sclera: "white", color: "#69442e", strength: 1 },
    lips: { mode: "texture", lipPreset: "rose", color: "#ae6c62", strength: 0.72 },
    ...appearance.naturalFace,
  };
}

export type AvatarLibraryEntry = {
  id: string;
  name: string;
  format: AvatarModelFormat;
  appearance?: AvatarAppearance;
} & ({ source: "built-in"; url: string } | { source: "imported"; displayName?: string; generator?: "humanforge" });

export const maxAvatarNameLength = 64;

const maskExport = "COi-dxl7ccOKYhCDBLQDr";

function exportMatch(name: string) {
  return /^([\w-]+)_model( \(\d+\))?\.fbx$/i.exec(name);
}

export function isTutankhamun(entry?: AvatarLibraryEntry) {
  return !!entry && exportMatch(entry.name)?.[1] === maskExport;
}

function newAvatarAppearance(originalMaterial: boolean): AvatarAppearance {
  return {
    mode: originalMaterial ? "original" : "neural",
    color: "#c78c68",
    effectMode: "overlay",
    overlay: !originalMaterial,
  };
}

export function avatarAppearance(entry?: AvatarLibraryEntry): AvatarAppearance {
  const saved = entry?.appearance;
  if (saved?.skinPreset !== undefined && !skinPresets.includes(saved.skinPreset)) {
    return { ...saved, skinPreset: undefined };
  }
  // Older databases and backups may have an assignment but no explicit appearance.
  return saved ?? {
    mode: isTutankhamun(entry) ? "original" : "neural",
    color: "#c78c68",
  };
}

const defaultFaceColors: Record<AvatarFaceRegion, string> = { iris: "#6d825f", lips: "#a85f62" };

export function avatarFaceAppearance(face: AvatarFaceRegions | undefined, region: AvatarFaceRegion): AvatarFaceAppearance {
  const saved = face?.[region];
  if (!saved) return { mode: "original", color: defaultFaceColors[region], strength: 1 };
  const irisPreset = region === "iris" && isIrisPreset(saved.irisPreset) ? saved.irisPreset : undefined;
  const lipPreset = region === "lips" && isLipPreset(saved.lipPreset) ? saved.lipPreset : undefined;
  if (saved.irisPreset !== irisPreset || saved.lipPreset !== lipPreset) {
    return { ...saved, irisPreset, lipPreset };
  }
  return saved;
}

// Keep the export name for source identification, including imports saved before aliases existed.
export function importedAvatarLabel(entry: { name: string; displayName?: string }, tutankhamun: string) {
  if (entry.displayName) return entry.displayName;
  const match = exportMatch(entry.name);
  if (!match) return entry.name;
  const suffix = match[2] ?? "";
  switch (match[1]) {
    case maskExport: return tutankhamun + suffix;
    case "wsPFyoAjIRq-bKeV3-TQq": return "Mira" + suffix;
    case "adybemkpPAqaw-QPMMZkV": return "Vega" + suffix;
    default: return entry.name;
  }
}

export const builtInAvatarModels = [
  {
    id: "tripo-p2-open-mouth",
    name: "Tripo 2",
    format: "glb",
    source: "built-in",
    appearance: newAvatarAppearance(false),
    url: "/avatar/venom-tripo-p2-open-mouth.glb",
  },
] as const satisfies readonly AvatarLibraryEntry[];

export const retiredTripoId = "tripo-p2-original";

export const avatarModelAccept = ".fbx,.glb,.gltf,.obj";
const maximumModelBytes = 32 * 1024 * 1024;
type AvatarModelImportReason = "unsupported-format" | "empty-file" | "too-large";

export class AvatarModelImportError extends Error {
  constructor(
    public readonly fileName: string,
    public readonly reason: AvatarModelImportReason,
  ) {
    super(`Avatar model import failed: ${fileName} (${reason})`);
    this.name = "AvatarModelImportError";
  }
}

const databaseName = "venom-avatar-library";
const entriesStore = "models";
const filesStore = "files";
const effectsStore = "effects";
const assignmentsStore = "effect-assignments";
const originsStore = "effect-origins";
const archiveStore = "model-archive";
const profileStore = "conversation-profile";
const activeProfileKey = "active";
const modelStores = [entriesStore, archiveStore, filesStore, effectsStore, assignmentsStore, originsStore];

// The imported bytes in filesStore are immutable. Restoring a model always
// reuses its id, so saving a checkpoint never duplicates a large model file.
type AvatarArchive = {
  id: string;
  original: AvatarLibraryEntry;
  checkpoint?: { savedAt: number; entry: AvatarLibraryEntry; effect?: AvatarEffect };
};

function originalModel(entry: AvatarLibraryEntry): AvatarLibraryEntry {
  if (entry.source === "built-in") return builtInAvatarModels[0];
  const { id, name, format, source, generator } = entry;
  return { id, name, format, source, ...(generator ? { generator } : {}) };
}

async function initializeArchive(transaction: IDBTransaction, version: number) {
  if (version > 0 && version < 7) await mergeTripoModels(transaction);
  const [models, effects, assignments, origins] = await Promise.all([
    readRequest<AvatarLibraryEntry[]>(transaction.objectStore(entriesStore).getAll()),
    readRequest<AvatarEffect[]>(transaction.objectStore(effectsStore).getAll()),
    readRequest<AvatarEffectAssignment[]>(transaction.objectStore(assignmentsStore).getAll()),
    readRequest<AvatarEffectOrigin[]>(transaction.objectStore(originsStore).getAll()),
  ]);
  const archive = transaction.objectStore(archiveStore);
  const savedAt = Date.now();
  for (const entry of models) {
    const effect = resolveAvatarEffect(effects, assignments, entry.id, origins);
    archive.add({
      id: entry.id, original: originalModel(entry),
      checkpoint: version ? { savedAt, entry, effect } : undefined,
    } satisfies AvatarArchive);
  }
  // An earlier removal remains effective until the user explicitly restores it.
  for (const original of builtInAvatarModels) {
    if (!models.some(m => m.id === original.id)) archive.add({ id: original.id, original });
  }
}

function parseModelFormat(file: File): AvatarModelFormat {
  const format = /\.(fbx|glb|gltf|obj)$/i.exec(file.name)?.[1]?.toLowerCase() as AvatarModelFormat | undefined;
  if (!format) throw new AvatarModelImportError(file.name, "unsupported-format");
  if (!file.size) throw new AvatarModelImportError(file.name, "empty-file");
  if (file.size > maximumModelBytes) throw new AvatarModelImportError(file.name, "too-large");
  return format;
}

export function isAvatarModelFile(file: File): boolean {
  try {
    parseModelFormat(file);
    return true;
  } catch (error) {
    if (error instanceof AvatarModelImportError) return false;
    throw error;
  }
}

// Keep the GLB's preferences on conflict. A library with only the old FBX
// gets the GLB, while a deliberate deletion of both entries still stands.
async function mergeTripoModels(transaction: IDBTransaction) {
  const models = transaction.objectStore(entriesStore);
  const assignments = transaction.objectStore(assignmentsStore);
  const origins = transaction.objectStore(originsStore);
  const tripo = builtInAvatarModels[0];
  const [current, retired, activeEffect, legacyEffect, legacyOrigins] = await Promise.all([
    readRequest<AvatarLibraryEntry | undefined>(models.get(tripo.id)),
    readRequest<AvatarLibraryEntry | undefined>(models.get(retiredTripoId)),
    readRequest(assignments.getKey(tripo.id)),
    readRequest<AvatarEffectAssignment | undefined>(assignments.get(retiredTripoId)),
    readRequest<AvatarEffectOrigin[]>(origins.index("modelId").getAll(retiredTripoId)),
  ]);
  if (current || retired) {
    models.put({ ...tripo, appearance: current?.appearance ?? retired?.appearance });
    if (!activeEffect && legacyEffect) assignments.put({ ...legacyEffect, modelId: tripo.id });
    for (const { effectId, origin } of legacyOrigins) {
      if (!await readRequest(origins.getKey([tripo.id, effectId]))) {
        // Generated FBX lip vertices do not share indices with the GLB.
        origins.put({ modelId: tripo.id, effectId, origin: { point: origin.point } });
      }
    }
  }
  for (const { effectId } of legacyOrigins) origins.delete([retiredTripoId, effectId]);
  assignments.delete(retiredTripoId);
  models.delete(retiredTripoId);
}

function upgradeEffectStores(db: IDBDatabase, transaction: IDBTransaction, version: number) {
  if (version < 2) {
    const effects = db.createObjectStore(effectsStore, { keyPath: "id" });
    for (const effect of builtInAvatarEffects) effects.add(effect);
    const assignments = db.createObjectStore(assignmentsStore, { keyPath: "modelId" });
    assignments.createIndex("effectId", "effectId");
  } else if (version === 2) {
    const effects = transaction.objectStore(effectsStore);
    for (const effect of cinematicAvatarEffects) effects.add(effect);
  } else if (version < 6) {
    // Keep earlier preset deletions and user-defined variants intact.
    const effects = transaction.objectStore(effectsStore);
    if (version < 5) {
      for (const effect of portraitAvatarEffects) effects.add(effect);
    }
    effects.add(hologramAvatarEffect);
  }
  if (version < 4) {
    const origins = db.createObjectStore(originsStore, { keyPath: ["modelId", "effectId"] });
    origins.createIndex("modelId", "modelId");
    origins.createIndex("effectId", "effectId");
  }
}

function openLibrary(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(databaseName, 9);
    let blocked = false;
    request.onupgradeneeded = (event) => {
      const db = request.result;
      if (event.oldVersion === 0) {
        const entries = db.createObjectStore(entriesStore, { keyPath: "id" });
        db.createObjectStore(filesStore);
        for (const model of builtInAvatarModels) entries.add(model);
      }
      const transaction = request.transaction;
      if (!transaction) throw new Error("Missing avatar library upgrade transaction");
      upgradeEffectStores(db, transaction, event.oldVersion);
      if (event.oldVersion < 8) {
        db.createObjectStore(archiveStore, { keyPath: "id" });
        void initializeArchive(transaction, event.oldVersion).catch(() => transaction.abort());
      }
      if (event.oldVersion < 9) db.createObjectStore(profileStore);
    };
    request.onblocked = () => {
      blocked = true;
      reject(new Error("Avatar model library is open in another tab"));
    };
    request.onerror = () => reject(request.error ?? new Error("Cannot open the avatar library"));
    request.onsuccess = () => {
      const db = request.result;
      if (blocked) {
        db.close();
        return;
      }
      db.onversionchange = () => db.close();
      resolve(db);
    };
  });
}

export function readConversationAvatarProfile(): Promise<ConversationAvatarProfile | undefined> {
  return transact(profileStore, "readonly", (transaction) =>
    readRequest(transaction.objectStore(profileStore).get(activeProfileKey)),
  );
}

function notifyConversationProfileChanged() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(conversationAvatarProfileChangedEvent));
}

function readRequest<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("Avatar library request failed"));
  });
}

async function transact<T>(
  stores: string | string[],
  mode: IDBTransactionMode,
  schedule: (transaction: IDBTransaction) => T | Promise<T>,
): Promise<T> {
  const db = await openLibrary();
  try {
    const transaction = db.transaction(stores, mode);
    const completed = new Promise<void>((resolve, reject) => {
      transaction.oncomplete = () => resolve();
      transaction.onabort = () => reject(transaction.error ?? new Error("Avatar library transaction aborted"));
    });
    let result: T | Promise<T>;
    try {
      result = schedule(transaction);
    } catch (error) {
      transaction.abort();
      await completed.catch(() => undefined);
      throw error;
    }
    const [value] = await Promise.all([result, completed]);
    return value;
  } finally {
    db.close();
  }
}

export async function listAvatarModels(): Promise<AvatarLibraryEntry[]> {
  const entries = await transact<AvatarLibraryEntry[]>(entriesStore, "readonly", (transaction) =>
    readRequest(transaction.objectStore(entriesStore).getAll()),
  );
  const present = new Map(entries.map((entry) => [entry.id, entry]));
  const imported = entries.filter(({ source }) => source === "imported");
  imported.sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
  const builtIns = builtInAvatarModels.filter(({ id }) => present.has(id))
    .map((model) => ({ ...model, appearance: present.get(model.id)?.appearance }));
  return [...builtIns, ...imported];
}

export function saveAvatarAppearance(id: string, appearance: AvatarAppearance) {
  return transact(entriesStore, "readwrite", async (transaction) => {
    const models = transaction.objectStore(entriesStore);
    const entry = await readRequest<AvatarLibraryEntry | undefined>(models.get(id));
    if (!entry) throw new Error("Missing avatar");
    await readRequest(models.put({ ...entry, appearance }));
  });
}

export async function addAvatarModels(
  files: readonly File[],
  options: { displayName?: string; originalMaterial?: boolean; generator?: "humanforge" } = {},
): Promise<AvatarLibraryEntry[]> {
  const { displayName, originalMaterial, generator } = options;
  const entries = files.map<AvatarLibraryEntry>((file) => {
    const format = parseModelFormat(file);
    const randomBytes = crypto.getRandomValues(new Uint8Array(16));
    const id = Array.from(randomBytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    const entry = {
      id, name: file.name, ...(displayName ? { displayName } : {}),
      ...(generator ? { generator } : {}), format, source: "imported",
    } as const;
    const appearance = newAvatarAppearance(originalMaterial || isTutankhamun(entry));
    return { ...entry, appearance };
  });
  if (!entries.length) return entries;

  await transact([entriesStore, filesStore, archiveStore], "readwrite", (transaction) => {
    const models = transaction.objectStore(entriesStore);
    const binaries = transaction.objectStore(filesStore);
    entries.forEach((entry, index) => {
      models.add(entry);
      binaries.add(files[index], entry.id);
      transaction.objectStore(archiveStore).add({ id: entry.id, original: originalModel(entry) });
    });
  });
  return entries;
}

export async function renameAvatarModel(id: string, name: string): Promise<Extract<AvatarLibraryEntry, { source: "imported" }>> {
  const displayName = name.trim();
  if (!displayName || displayName.length > maxAvatarNameLength) throw new Error("Invalid avatar name");
  return transact(entriesStore, "readwrite", async (transaction) => {
    const models = transaction.objectStore(entriesStore);
    const entry = await readRequest<AvatarLibraryEntry | undefined>(models.get(id));
    if (entry?.source !== "imported") throw new Error("Imported avatar is missing");
    const updated = { ...entry, displayName };
    await readRequest(models.put(updated));
    return updated;
  });
}

export async function readAvatarModelFile(id: string): Promise<File> {
  const file = await transact<File | undefined>(filesStore, "readonly", (transaction) =>
    readRequest(transaction.objectStore(filesStore).get(id)),
  );
  if (!file) throw new Error("Avatar model file is missing from the library");
  return file;
}

export function listAvatarArchive() {
  return transact(archiveStore, "readonly", transaction =>
    readRequest<AvatarArchive[]>(transaction.objectStore(archiveStore).getAll()));
}

export function saveAvatarCheckpoint(id: string) {
  return transact([entriesStore, archiveStore, effectsStore, assignmentsStore, originsStore], "readwrite", async transaction => {
    const [entry, [effects, assignments, origins]] = await Promise.all([
      readRequest<AvatarLibraryEntry | undefined>(transaction.objectStore(entriesStore).get(id)),
      readEffectSnapshot(transaction),
    ]);
    if (!entry) throw new Error("Missing avatar");
    const effect = resolveAvatarEffect(effects, assignments, id, origins);
    const checkpoint = { entry, effect, savedAt: Date.now() };
    await readRequest(transaction.objectStore(archiveStore).put({ id, original: originalModel(entry), checkpoint }));
  });
}

export function restoreAvatarModel(id: string, version: "original" | "checkpoint") {
  return transact(modelStores, "readwrite", async transaction => {
    const archive = await readRequest<AvatarArchive | undefined>(transaction.objectStore(archiveStore).get(id));
    if (!archive || (version === "checkpoint" && !archive.checkpoint)) throw new Error("Missing avatar backup");
    const original = archive.original;
    if (original.source === "imported" && !await readRequest(transaction.objectStore(filesStore).getKey(id))) {
      throw new Error("Missing avatar source");
    }
    const snapshot = version === "checkpoint" ? archive.checkpoint : undefined;
    const entry = snapshot?.entry ?? {
      ...original, appearance: newAvatarAppearance(true),
    };
    const assignments = transaction.objectStore(assignmentsStore);
    transaction.objectStore(entriesStore).put(entry);
    if (snapshot?.effect) {
      const { origin, ...preset } = snapshot.effect;
      const effects = transaction.objectStore(effectsStore);
      if (!await readRequest(effects.getKey(preset.id))) effects.add(preset);
      const assignment = { modelId: id, effectId: preset.id };
      assignments.put(assignment);
      const origins = transaction.objectStore(originsStore);
      if (origin) origins.put({ ...assignment, origin });
      else origins.delete([id, preset.id]);
    } else {
      assignments.delete(id);
    }
    return entry;
  });
}

export function purgeArchivedImport(id: string) {
  return transact([entriesStore, archiveStore, filesStore], "readwrite", async transaction => {
    const archive = transaction.objectStore(archiveStore);
    const item = await readRequest<AvatarArchive | undefined>(archive.get(id));
    if (item?.original.source !== "imported" || await readRequest(transaction.objectStore(entriesStore).getKey(id))) {
      throw new Error("Only removed imports can be purged");
    }
    archive.delete(id);
    transaction.objectStore(filesStore).delete(id);
  });
}

export async function removeAvatarModel(id: string): Promise<void> {
  const removedProfile = await transact([entriesStore, assignmentsStore, originsStore, profileStore], "readwrite", async (transaction) => {
    const origins = transaction.objectStore(originsStore);
    const profiles = transaction.objectStore(profileStore);
    const [originKeys, profile] = await Promise.all([
      readRequest(origins.index("modelId").getAllKeys(id)),
      readRequest<ConversationAvatarProfile | undefined>(profiles.get(activeProfileKey)),
    ]);
    await Promise.all([
      readRequest(transaction.objectStore(entriesStore).delete(id)),
      readRequest(transaction.objectStore(assignmentsStore).delete(id)),
      ...originKeys.map((key) => readRequest(origins.delete(key))),
    ]);
    if (profile?.modelId !== id) return false;
    await readRequest(profiles.delete(activeProfileKey));
    return true;
  });
  if (removedProfile) notifyConversationProfileChanged();
}

function readEffectSnapshot(transaction: IDBTransaction) {
  return Promise.all([
    readRequest<AvatarEffect[]>(transaction.objectStore(effectsStore).getAll()),
    readRequest<AvatarEffectAssignment[]>(transaction.objectStore(assignmentsStore).getAll()),
    readRequest<AvatarEffectOrigin[]>(transaction.objectStore(originsStore).getAll()),
  ]);
}

export function readAvatarEffectLibrary() {
  return transact([effectsStore, assignmentsStore, originsStore], "readonly", readEffectSnapshot);
}

// An omitted source keeps the saved one. Null restores the effect's default source for this model.
export function assignAvatarEffect(modelId: string, effectId: string, origin?: AvatarEffectSource | null) {
  return transact([entriesStore, effectsStore, assignmentsStore, originsStore], "readwrite", async (transaction) => {
    const [model, effect] = await Promise.all([
      readRequest(transaction.objectStore(entriesStore).getKey(modelId)),
      readRequest(transaction.objectStore(effectsStore).getKey(effectId)),
    ]);
    if (!model || !effect) throw new Error("Avatar model or effect is missing");
    const writes: Promise<unknown>[] = [];
    if (origin !== undefined) {
      const origins = transaction.objectStore(originsStore);
      if (origin === null) {
        writes.push(readRequest(origins.delete([modelId, effectId])));
      } else {
        const entry: AvatarEffectOrigin = { modelId, effectId, origin };
        writes.push(readRequest(origins.put(entry)));
      }
    }
    writes.push(readRequest(transaction.objectStore(assignmentsStore).put({ modelId, effectId })));
    await Promise.all(writes);
  });
}

export function saveAvatarEffect(name: string, settings: AvatarEffectSettings, modelId: string) {
  const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
  const { origin, ...preset } = settings;
  const effect: AvatarEffect = { ...preset, id, name };
  return transact([entriesStore, effectsStore, assignmentsStore, originsStore], "readwrite", async (transaction) => {
    if (!await readRequest(transaction.objectStore(entriesStore).getKey(modelId))) {
      throw new Error("Avatar model is missing");
    }
    const writes = [
      readRequest(transaction.objectStore(effectsStore).add(effect)),
      readRequest(transaction.objectStore(assignmentsStore).put({ modelId, effectId: id })),
    ];
    if (origin) {
      const entry: AvatarEffectOrigin = { modelId, effectId: id, origin };
      writes.push(readRequest(transaction.objectStore(originsStore).add(entry)));
    }
    await Promise.all(writes);
  });
}

export function removeAvatarEffect(id: string) {
  return transact([effectsStore, assignmentsStore, originsStore], "readwrite", async (transaction) => {
    const assignments = transaction.objectStore(assignmentsStore);
    const origins = transaction.objectStore(originsStore);
    const [modelIds, originKeys] = await Promise.all([
      readRequest(assignments.index("effectId").getAllKeys(id)),
      readRequest(origins.index("effectId").getAllKeys(id)),
    ]);
    await Promise.all([
      readRequest(transaction.objectStore(effectsStore).delete(id)),
      ...modelIds.map((modelId) => readRequest(assignments.delete(modelId))),
      ...originKeys.map((key) => readRequest(origins.delete(key))),
    ]);
  });
}

const activeModelKey = "venom:avatar:active-model";

export function rememberedModel() {
  try { return window.localStorage.getItem(activeModelKey); } catch { return null; }
}

export function rememberModel(id: string | undefined) {
  try {
    if (id) window.localStorage.setItem(activeModelKey, id);
    else window.localStorage.removeItem(activeModelKey);
  } catch {
    // The preview remains usable if browser preferences are unavailable.
  }
}

export async function saveHumanForgeAvatar(file: File) {
  const displayName = file.name.replace(/\.glb$/i, "").trim();
  const [entry] = await addAvatarModels([file], { displayName, originalMaterial: true, generator: "humanforge" });
  rememberModel(entry.id);
  return entry;
}
