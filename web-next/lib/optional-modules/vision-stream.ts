/** Transport shared by the console and the standalone XR bundle. No device controls. */
export type VisionSource =
  | "rider"
  | "loona"
  | "xiaomi"
  | "usb"
  | "quest"
  | "rtsp"
  | "rgbd";
export type VisionObject = {
  label: string;
  track_id: number;
  score: number;
  bbox: [number, number, number, number];
  center_offset: [number, number];
  motion: string;
  distance_m: number | null;
  category_id?: string | null;
  category_labels?: Partial<Record<"pl" | "en" | "de", string>>;
  catalog_object_id?: string | null;
  object_display_name?: string | null;
  association_status?: "proposed" | "confirmed" | "rejected" | "unknown" | "conflict" | "revoked" | null;
  catalog_revision?: number | null;
};

/** A detector label alone never establishes the identity of a physical object. */
export function confirmedCatalogObject(object: VisionObject) {
  const { catalog_object_id: id, object_display_name: name, catalog_revision: revision } = object;
  if (
    object.association_status !== "confirmed" ||
    typeof id !== "string" || !/^[a-zA-Z0-9_-]{1,128}$/.test(id) ||
    typeof name !== "string" || !name.trim() || name.length > 200 ||
    typeof revision !== "number" || !Number.isSafeInteger(revision) || revision < 1
  ) return null;
  return { id, name, revision };
}

export function visionObjectName(object: VisionObject, language?: string): string {
  const locale = (language ?? (typeof document !== "undefined" ? document.documentElement.lang : "en")).slice(0, 2).toLowerCase();
  const labels = object.category_labels;
  const localized = locale === "pl" || locale === "de" ? labels?.[locale] : labels?.en;
  return confirmedCatalogObject(object)?.name ??
    (typeof localized === "string" && localized.trim() ? localized : object.label);
}
export type VisionTaxonomy = {
  categories: { category_id: string; labels: Partial<Record<string, string>> }[];
  mappings: { provider: string; profile: string; raw_label: string; category_id: string }[];
  model_classes: Record<string, { class_id: number; raw_label: string; category_id: string }[]>;
};

function taxonomyRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function taxonomyText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function validTaxonomy(value: unknown): value is VisionTaxonomy {
  if (!taxonomyRecord(value) || !Array.isArray(value.categories) ||
      !Array.isArray(value.mappings) || !taxonomyRecord(value.model_classes)) return false;
  return value.categories.every(row =>
    taxonomyRecord(row) && taxonomyText(row.category_id) &&
    taxonomyRecord(row.labels) && Object.values(row.labels).every(taxonomyText)
  ) && value.mappings.every(row =>
    taxonomyRecord(row) && taxonomyText(row.provider) && taxonomyText(row.profile) &&
    taxonomyText(row.raw_label) && taxonomyText(row.category_id)
  ) && Object.values(value.model_classes).every(rows =>
    Array.isArray(rows) && rows.every(row =>
      taxonomyRecord(row) && typeof row.class_id === "number" &&
      Number.isSafeInteger(row.class_id) && row.class_id >= 0 &&
      taxonomyText(row.raw_label) && taxonomyText(row.category_id)
    )
  );
}

let taxonomyRequest: Promise<VisionTaxonomy> | undefined;
export function getVisionTaxonomy(): Promise<VisionTaxonomy> {
  taxonomyRequest ??= fetch("/api/vision/v1/taxonomy", { cache: "no-store" })
    .then(response => {
      if (!response.ok) throw new Error("vision_taxonomy_unavailable");
      return response.json().then((value: unknown) => {
        if (!validTaxonomy(value)) throw new Error("vision_taxonomy_invalid");
        return value;
      });
    }).catch(error => {
      taxonomyRequest = undefined;
      throw error;
    });
  return taxonomyRequest;
}

function categoryName(taxonomy: VisionTaxonomy, categoryId: string, language: string) {
  const labels = taxonomy.categories.find(category => category.category_id === categoryId)?.labels;
  const locale = language.slice(0, 2).toLowerCase();
  return labels && Object.hasOwn(labels, locale) ? labels[locale] : undefined;
}

export function visionSemanticName(taxonomy: VisionTaxonomy, provider: string, profile: string, rawLabel: string, language: string) {
  const match = taxonomy.mappings.find(item => item.provider === provider && item.profile === profile && item.raw_label === rawLabel);
  return match ? categoryName(taxonomy, match.category_id, language) ?? rawLabel : rawLabel;
}

export function visionModelClassName(taxonomy: VisionTaxonomy, model: string, classId: number, language: string) {
  const classes = Object.hasOwn(taxonomy.model_classes, model) ? taxonomy.model_classes[model] : undefined;
  const match = classes?.find(item => item.class_id === classId);
  return match ? categoryName(taxonomy, match.category_id, language) ?? match.raw_label : undefined;
}

export type VisionQuality = {
  state: "ok" | "low_light" | "too_dark" | "overexposed" | "low_contrast";
  luma_median: number;
  enhanced: boolean;
};
export type VisionResult = {
  quality?: VisionQuality;
  source_id: string;
  session_id: string;
  sequence: number;
  captured_ms: number;
  profile: string;
  analysis_location?: string;
  origin: "upload";
  width: number;
  height: number;
  objects: VisionObject[];
  observation_capability?: 1;
  frame_ref?: {
    source_id: string;
    session_id: string;
    sequence: number;
    device_id?: string | null;
    epoch: string;
    sha256: string;
  };
};
/** Original provider frame reference, distinct from the browser-uploaded JPEG. */
export type VisionSourceFrame = {
  camera_session: string;
  sequence: number;
  transport_epoch: number;
  pipeline_revision: number;
  frame_id: string;
  sha256: string;
};
export type VisionInput = {
  source: VisionSource;
  deviceId?: string;
  transportEpoch?: string;
  getSourceFrame?: () => VisionSourceFrame | undefined;
  getFrame: () =>
    | HTMLVideoElement
    | HTMLCanvasElement
    | HTMLImageElement
    | null;
  onResult: (value: VisionResult | null) => void;
  onError?: (error: string | null) => void;
};
export const VISION_TTL_MS = 1200;
const channelName = "venom-vision-live-v1";
function validQuality(value: VisionQuality | undefined) {
  return (
    value === undefined ||
    (value != null &&
      ["ok", "low_light", "too_dark", "overexposed", "low_contrast"].includes(value.state) &&
      Number.isFinite(value.luma_median) &&
      value.luma_median >= 0 &&
      value.luma_median <= 255 &&
      typeof value.enhanced === "boolean")
  );
}
function validObjects(objects: VisionObject[]) {
  return (
    Array.isArray(objects) &&
    objects.length <= 64 &&
    objects.every(
      (item) =>
        item &&
        Array.isArray(item.bbox) &&
        item.bbox.length === 4 &&
        item.bbox.every(Number.isFinite) &&
        typeof item.label === "string" &&
        typeof item.motion === "string" &&
        (item.distance_m === null || Number.isFinite(item.distance_m)) &&
        Number.isFinite(item.score) &&
        Number.isInteger(item.track_id) &&
        Array.isArray(item.center_offset) &&
        item.center_offset.length === 2 &&
        item.center_offset.every((v) => Number.isFinite(v) && Math.abs(v) <= 1),
    )
  );
}

function frameSize(node: NonNullable<ReturnType<VisionInput["getFrame"]>>) {
  if ("videoWidth" in node) return { width: node.videoWidth, height: node.videoHeight };
  if ("naturalWidth" in node) return { width: node.naturalWidth, height: node.naturalHeight };
  return { width: node.width, height: node.height };
}

function sample(
  canvas: HTMLCanvasElement,
  node: ReturnType<VisionInput["getFrame"]>,
) {
  if (!node) return null;
  if (
    "readyState" in node &&
    (node.readyState < 2 || node.paused || node.ended)
  )
    return null;
  const { width: w, height: h } = frameSize(node);
  const scale = Math.min(1, 640 / Math.max(w, h));
  if (Math.min(w, h) * scale < 64) return null;
  canvas.width = Math.round(w * scale);
  canvas.height = Math.round(h * scale);
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(node, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.82).split(",")[1];
}
function openRelay() {
  try {
    return new BroadcastChannel(channelName);
  } catch {
    return null;
  }
}

async function privateSourceId(source: string, value: string | undefined) {
  if (!value || !globalThis.crypto?.subtle) return undefined;
  const bytes = new TextEncoder().encode(`${source}\0${value}`);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function startVisionStream({
  source,
  deviceId,
  transportEpoch,
  getSourceFrame,
  getFrame,
  onResult,
  onError,
}: VisionInput): () => void {
  const session_id = Array.from(
    crypto.getRandomValues(new Uint8Array(16)),
    (b) => b.toString(16).padStart(2, "0"),
  ).join("");
  const canvas = document.createElement("canvas");
  const relay = openRelay();
  let stopped = false;
  let previous: string | null = null;
  let sequence = 0;
  let next: ReturnType<typeof setTimeout>;
  let expire: ReturnType<typeof setTimeout>;
  let controller: AbortController | undefined;
  let metadataSupported = false;
  let identity: Promise<(string | undefined)[]> | undefined;
  function clear(reason: string) {
    clearTimeout(expire);
    onResult(null);
    onError?.(reason);
    relay?.postMessage({ session_id, ended: true });
  }
  async function send(rgb: string, captured_ms: number, sourceFrame?: VisionSourceFrame) {
    if (metadataSupported && !identity) {
      identity = Promise.all([
        privateSourceId(source, deviceId),
        privateSourceId(source, transportEpoch),
      ]).catch(() => []);
    }
    const [device_id, transport_epoch] = metadataSupported ? await identity ?? [] : [];
    if (stopped) return null;
    controller = new AbortController();
    const timeout = setTimeout(() => controller?.abort(), 12000);
    try {
      const response = await fetch("/api/vision/v1/live", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_id: source,
          session_id,
          captured_ms,
          profile: "auto",
          sequence: ++sequence,
          rgb,
          device_id,
          transport_epoch,
          source_frame: metadataSupported ? sourceFrame : undefined,
        }),
        signal: controller.signal,
        cache: "no-store",
        redirect: "error",
      });
      if (response.status === 422) metadataSupported = false;
      if (!response.ok) throw new Error("vision");
      const data: VisionResult = await response.json();
      if (
        data.source_id !== source ||
        data.session_id !== session_id ||
        data.sequence !== sequence ||
        data.captured_ms !== captured_ms ||
        data.origin !== "upload" ||
        !["segformer", "hog", "scene", "raw"].includes(data.profile) ||
        !validObjects(data.objects) ||
        (data.profile === "raw" && data.objects.length !== 0) ||
        !validQuality(data.quality) ||
        !(data.width > 0 && data.height > 0)
      )
        throw new Error("mismatch");
      metadataSupported = data.observation_capability === 1;
      return data;
    } finally {
      clearTimeout(timeout);
    }
  }
  async function read() {
    let delay = 200;
    try {
      const captured = performance.now();
      const rgb = sample(canvas, getFrame());
      if (!rgb) {
        previous = null;
        clear("frame");
        return;
      }
      // A stalled MJPEG tag or frozen texture must never drive repeated PTZ steps.
      if (previous === rgb) return;
      const result = await send(rgb, captured, getSourceFrame?.());
      if (stopped || !result) return;
      const remaining = VISION_TTL_MS - (performance.now() - captured);
      if (remaining <= 0) {
        clear("late");
        return;
      }
      previous = rgb;
      clearTimeout(expire);
      expire = setTimeout(() => clear("frame"), remaining);
      onError?.(null);
      onResult(result);
      if (!stopped) relay?.postMessage(result);
    } catch {
      delay = 1500;
      if (!stopped) clear("unavailable");
    } finally {
      if (!stopped) next = setTimeout(() => void read(), delay);
    }
  }
  void read();
  return () => {
    stopped = true;
    clearTimeout(next);
    clearTimeout(expire);
    controller?.abort();
    relay?.postMessage({ session_id, ended: true });
    relay?.close();
    onResult(null);
  };
}

export function drawVisionResult(
  context: CanvasRenderingContext2D,
  result: VisionResult | null,
  x: number,
  y: number,
  width: number,
  height: number,
  language?: string,
) {
  if (
    !result ||
    !validObjects(result.objects) ||
    performance.now() - result.captured_ms >= VISION_TTL_MS
  )
    return;
  context.save();
  try {
    context.beginPath();
    context.rect(x, y, width, height);
    context.clip();
    const size = Math.max(12, Math.round(width / 52));
    context.font = "600 " + size + "px sans-serif";
    context.lineWidth = Math.max(2, width / 500);
    context.textBaseline = "top";
    for (const object of result.objects) {
      const { bbox: [left, top, right, bottom], motion, score } = object;
      const px = x + (left * width) / result.width,
        py = y + (top * height) / result.height;
      const color = motion === "moving" ? "#ffd078" : "#62f6da";
      context.strokeStyle = color;
      context.strokeRect(
        px,
        py,
        ((right - left) * width) / result.width,
        ((bottom - top) * height) / result.height,
      );
      const text = visionObjectName(object, language);
      const caption = confirmedCatalogObject(object)
        ? text : text + " " + Math.round(score * 100) + "%";
      const tw = context.measureText(caption).width + 8;
      const tx = Math.max(x, Math.min(px, x + width - tw)),
        ty = py - y < size + 6 ? py : py - size - 6;
      context.fillStyle = "#061720e6";
      context.fillRect(tx, ty, tw, size + 6);
      context.fillStyle = color;
      context.fillText(caption, tx + 4, ty + 3);
    }
  } finally {
    context.restore();
  }
}
