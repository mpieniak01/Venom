import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { cleanup, render, fireEvent, waitFor } from "@testing-library/react";
import {
  VisionOverlay,
  confirmedCatalogObject,
  drawVisionResult,
  startVisionStream,
  visionObjectName,
  getVisionTaxonomy,
  visionSemanticName,
  visionModelClassName,
  type VisionResult,
} from "../lib/optional-modules/vision";

const object: VisionResult["objects"][number] = {
  label: "person",
  score: 0.91,
  track_id: 4,
  motion: "moving",
  bbox: [5, 5, 50, 45],
  center_offset: [0, 0],
  distance_m: null,
};
function fixture(
  t: import("node:test").TestContext,
  mismatch = false,
  quality?: unknown,
  detection = object,
) {
  const frames: VisionResult[] = [];
  t.mock.method(
    window.HTMLCanvasElement.prototype,
    "toDataURL",
    () => "data:image/jpeg;base64,ZmFrZQ==",
  );
  t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    assert.equal(url, "/api/vision/v1/live");
    const result = {
      ...JSON.parse(String(init.body)),
      origin: "upload",
      profile: "hog",
      quality,
      width: 300,
      height: 150,
      objects: mismatch ? [{}] : [detection],
    };
    frames.push(result);
    return Response.json(result);
  });
  t.after(() => cleanup());
  return frames;
}

test("Vision is opt-in and drops frozen frames, then clears on stop", async (t) => {
  const frames = fixture(t);
  const input = document.createElement("canvas");
  const values: (VisionResult | null)[] = [];
  const ui = render(
    <VisionOverlay
      source="usb"
      active
      getFrame={() => input}
      onResult={(value) => values.push(value)}
    />,
  );
  const toggle = ui.getByRole("button");
  assert.equal(toggle.getAttribute("aria-pressed"), "false");
  assert.equal(frames.length, 0);
  fireEvent.click(toggle);
  await waitFor(() => assert.equal(values[0]?.objects[0].label, "person"));
  await waitFor(() => assert.equal(values.at(-1), null), { timeout: 2500 });
  assert.equal(frames.length, 1);
  fireEvent.click(toggle);
  assert.equal(toggle.getAttribute("aria-pressed"), "false");
  ui.rerender(
    <VisionOverlay source="usb" active={false} getFrame={() => input} />,
  );
  assert.equal(ui.queryByRole("button"), null);
});

test("Malformed result is rejected before use in XR or PTZ", async (t) => {
  fixture(t, true);
  const values: (VisionResult | null)[] = [];
  const close = startVisionStream({
    source: "quest",
    getFrame: () => document.createElement("canvas"),
    onResult: (r) => values.push(r),
  });
  t.after(close);
  await waitFor(() => assert.deepEqual(values, [null]));
});

for (const median of [33, 256]) {
  test(`Vision validates exposure metadata with median ${median}`, async (t) => {
    const quality = { state: "low_light", enhanced: true, luma_median: median };
    fixture(t, false, quality);
    const values: (VisionResult | null)[] = [];
    t.after(startVisionStream({
      source: "rider",
      getFrame: () => document.createElement("canvas"),
      onResult: (r) => values.push(r),
    }));
    await waitFor(() => assert.equal(values.length, 1));
    if (median === 33) assert.deepEqual(values[0]?.quality, quality);
    else assert.equal(values[0], null);
  });
}

test("XR scales boxes, restores context, ignores invalid and stale results", () => {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d")!;
  let rectangle: number[] = [];
  ctx.strokeRect = (...args) => {
    rectangle = args;
  };
  const frame = {
    objects: [object],
    width: 100,
    height: 100,
    captured_ms: performance.now(),
  } as unknown as VisionResult;
  drawVisionResult(ctx, frame, 5, 10, 200, 300);
  assert.deepEqual(rectangle, [15, 25, 90, 120]);
  rectangle = [];
  drawVisionResult(
    ctx,
    { ...frame, captured_ms: performance.now() - 1300 },
    0,
    0,
    200,
    300,
  );
  drawVisionResult(ctx, { ...frame, objects: [{} as never] }, 0, 0, 200, 300);
  assert.deepEqual(rectangle, []);
});

const namedObject = {
  ...object,
  category_id: "furniture.chair",
  catalog_object_id: "0e17bf11-9204-4d3e-80db-5f07e975d693",
  object_display_name: "Krzesło przy biurku",
  association_status: "confirmed" as const,
  catalog_revision: 3,
};

test("Catalog names require a valid confirmed association and follow subsequent revisions", () => {
  assert.equal(visionObjectName(object), object.label);
  assert.equal(visionObjectName(namedObject), namedObject.object_display_name);
  assert.equal(visionObjectName({ ...namedObject, object_display_name: "Sessel", catalog_revision: 4 }), "Sessel");
  for (const patch of [
    { association_status: "unknown" as const },
    { association_status: "proposed" as const },
    { catalog_object_id: "../invalid" },
    { catalog_revision: 0 },
    { object_display_name: " " },
  ]) {
    assert.equal(confirmedCatalogObject({ ...namedObject, ...patch }), null);
    assert.equal(visionObjectName({ ...namedObject, ...patch }), object.label);
  }
});

test("Semantic names are presentation-only and keep confirmed catalog names", () => {
  const localized = {...object, category_id: "chair", category_labels: { pl: "Krzesło", en: "Chair", de: "Stuhl" }};
  assert.equal(visionObjectName(localized, "pl-PL"), "Krzesło");
  assert.equal(visionObjectName(localized, "de"), "Stuhl");
  assert.equal(visionObjectName(localized, "en"), "Chair");
  assert.equal(localized.label, object.label);
  assert.equal(visionObjectName({...namedObject, category_labels: localized.category_labels}, "de"), namedObject.object_display_name);
});

test("Current catalog association opens the same Vision object and disappears on expiry", async (t) => {
  fixture(t, false, undefined, namedObject);
  const ui = render(<VisionOverlay source="usb" active initialEnabled getFrame={() => document.createElement("canvas")} />);
  const link = await ui.findByRole("link", { name: namedObject.object_display_name });
  assert.equal(link.getAttribute("href"), `/vision?object=${namedObject.catalog_object_id}`);
  await waitFor(() => assert.equal(ui.queryByRole("link") === null, true), { timeout: 2500 });
});

test("Optional camera identity is sent only to a Vision producer advertising observation capability", async (t) => {
  let captures = 0;
  const requests: Record<string, unknown>[] = [];
  t.mock.method(window.HTMLCanvasElement.prototype, "toDataURL", () => `data:image/jpeg;base64,${++captures}`);
  t.mock.method(globalThis, "fetch", async (_url: string, init: RequestInit) => {
    const request = JSON.parse(String(init.body));
    requests.push(request);
    return Response.json({ ...request, origin: "upload", profile: "hog", width: 300, height: 150,
      objects: [object], observation_capability: requests.length === 2 ? 1 : undefined });
  });
  const canvas = document.createElement("canvas");
  const sourceFrame = { camera_session: "cam", sequence: 6, transport_epoch: 0,
    pipeline_revision: 1, frame_id: "cam-6", sha256: "a".repeat(64) };
  const stop = startVisionStream({ source: "rider", deviceId: "camera-origin-42", transportEpoch: "stream-2",
    getFrame: () => canvas, getSourceFrame: () => sourceFrame, onResult: () => {} });
  t.after(stop);
  await waitFor(() => assert.equal(requests.length >= 3, true));
  assert.equal(requests[0].device_id, undefined);
  assert.equal(requests[1].device_id, undefined);
  assert.equal(requests[1].source_frame, undefined);
  assert.match(String(requests[2].device_id), /^[a-f0-9]{64}$/);
  assert.match(String(requests[2].transport_epoch), /^[a-f0-9]{64}$/);
  assert.deepEqual(requests[2].source_frame, sourceFrame);
});


test("Rider preview switches owner before applying Venom profile", async (t) => {
  const { applyVisionMode } = await import("../lib/optional-modules/vision-mode");
  const profile = {analysis_location:"venom",local_engine:"canny",remote_transport:"mjpeg"};
  const p = { contract_id:"rider.camera_pipeline",contract_version:1,revision:7,state:"active",profile,
    capabilities:{analysis_locations:["local","venom"],local_engines:["ssd","canny"]} };
  const pi = {p,headers:{"X-Rider-Session":"s","X-Rider-Device-Session":"s","Content-Type":"application/json"}};
  const calls:string[]=[];
  let conflict=false;
  t.mock.method(globalThis,"fetch",async (url:string, init:RequestInit)=>{
    calls.push(init.method+" "+url);
    if(conflict)return new Response("",{status:409});
    const body=JSON.parse(String(init.body));
    if(init.method==="PUT"){
      assert.deepEqual(body,{source:"rider",profile:"hog"});
      return Response.json({});
    }
    assert.equal(body.expected_revision,p.revision);
    assert.equal(body.profile.remote_transport,"mjpeg");
    return Response.json({
      ...p, revision:p.revision+1, profile:body.profile,
      state:"stopped", active_profile:null,
    });
  });
  const post="POST /api/v1/rider/camera/pipeline";
  await applyVisionMode("rider","pi-ssd",pi);
  assert.deepEqual(calls,[post]);
  p.revision++;
  profile.analysis_location="local";
  profile.local_engine="ssd";
  await applyVisionMode("rider","hog",pi);
  assert.deepEqual(calls,[post,post,"PUT /api/vision/v1/live-profile"]);
  conflict=true;
  await assert.rejects(applyVisionMode("rider","hog",pi));
  await assert.rejects(applyVisionMode("rider","pi-unsupported",pi));
  assert.equal(calls.length,4);
});

test("Vision mode loads Pi capabilities, selects local analysis, then switches to Venom", async (t) => {
  const { VisionMode } = await import("../lib/optional-modules/vision-mode");
  const config = { device_guard_version: 1, session: "session", device_id: "rider-test" };
  let pipeline = {
    contract_id: "rider.camera_pipeline",
    contract_version: 1,
    revision: 1,
    state: "active",
    profile: { analysis_location: "venom", local_engine: "ssd", remote_transport: "mjpeg" },
    active_profile: { analysis_location: "venom", local_engine: "ssd", remote_transport: "mjpeg" },
    capabilities: { analysis_locations: ["local", "venom"], local_engines: ["ssd", "canny"] },
  };
  const catalog = {
    live_profiles: { default: "raw", rider: "inherit" },
    models: [
      { id: "hog", name: "HOG", available: true, features: ["objects"] },
      { id: "demo", name: "Demo", available: true, features: ["objects"] },
      { id: "disabled", name: "Disabled", available: false, features: ["objects"] },
      { id: "depth", name: "Depth", available: true, features: ["depth"] },
    ],
  };
  const changes: boolean[] = [];
  let offline = false;
  t.mock.method(globalThis, "fetch", async (url: string, init?: RequestInit) => {
    if (url.endsWith("/config")) return Response.json(offline ? {} : config);
    if (url.endsWith("/camera/pipeline")) {
      assert.equal((init?.headers as Record<string, string>)["X-Rider-Session"], config.session);
      if (init?.method === "POST") {
        const { expected_revision, profile } = JSON.parse(String(init.body));
        assert.equal(expected_revision, pipeline.revision);
        pipeline = { ...pipeline, profile, active_profile: profile, revision: pipeline.revision + 1 };
      }
      return Response.json(pipeline);
    }
    if (url.endsWith("/live-profile")) {
      catalog.live_profiles.rider = JSON.parse(String(init?.body)).profile;
      return Response.json({});
    }
    assert.ok(url.endsWith("/status"));
    return Response.json(catalog);
  });
  t.after(cleanup);
  const ui = render(<VisionMode source="rider" language="en-US" owner="local"
    onChange={(local) => changes.push(local)} />);
  const details = ui.container.querySelector("details")!;
  assert.match(details.textContent!, /Rider-Pi/);
  fireEvent.click(details.querySelector("summary")!);
  const select = await ui.findByRole("combobox") as HTMLSelectElement;
  await waitFor(() => assert.equal(select.disabled, false));
  assert.equal(select.value, "inherit");
  assert.ok(ui.getByRole("option", {name: "Default · Raw · no analysis"}));
  assert.equal(ui.queryByRole("option", {name: "Venom · Demo"}), null);
  fireEvent.change(select, { target: { value: "pi-canny" } });
  await waitFor(() => assert.equal(select.value, "pi-canny"));
  await waitFor(() => assert.equal(select.disabled, false));
  assert.deepEqual(changes, [true]);
  fireEvent.change(select, { target: { value: "hog" } });
  await waitFor(() => assert.equal(select.value, "hog"));
  await waitFor(() => assert.equal(select.disabled, false));
  assert.deepEqual(changes, [true, false]);
  offline = true;
  fireEvent.click(ui.getByRole("button", { name: "Refresh" }));
  await ui.findByRole("alert");
  assert.match(details.textContent!, /Pi status unknown/);
  assert.equal(ui.queryByRole("combobox"), null);
});

test("Vision mode configures non-Pi sources directly and translates source defaults", async (t) => {
  const { VisionMode } = await import("../lib/optional-modules/vision-mode");
  let profile = "inherit";
  const changes: boolean[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, init?: RequestInit) => {
    if (url.endsWith("/live-profile")) {
      const body = JSON.parse(String(init?.body));
      assert.equal(body.source, "quest");
      profile = body.profile;
      return Response.json({});
    }
    assert.ok(url.endsWith("/status"));
    return Response.json({ live_profiles: { default: "provider", quest: profile }, models: [] });
  });
  t.after(cleanup);
  const ui = render(<VisionMode source="quest" language="de-DE" onChange={(value) => changes.push(value)} />);
  fireEvent.click(ui.container.querySelector("summary")!);
  const select = await ui.findByRole("combobox") as HTMLSelectElement;
  await waitFor(() => assert.equal(select.disabled, false));
  assert.ok(ui.getByRole("option", {name: "Standard · Laut Quelle"}));
  fireEvent.change(select, { target: { value: "raw" } });
  await waitFor(() => assert.equal(select.value, "raw"));
  await waitFor(() => assert.equal(select.disabled, false));
  assert.deepEqual(changes, [false]);
});

test("Pi rechecks unchanged configuration and rejects an unconfirmed revision or active owner", async (t) => {
  const { applyVisionMode } = await import("../lib/optional-modules/vision-mode");
  const profile = {analysis_location: "local", local_engine: "ssd", remote_transport: "mjpeg"};
  const pipeline = {
    contract_id: "rider.camera_pipeline", contract_version: 1, revision: 5,
    state: "active", profile, active_profile: profile,
    capabilities: {analysis_locations: ["local", "venom"], local_engines: ["ssd"]},
  };
  let next = pipeline;
  t.mock.method(globalThis, "fetch", async (url: string, init?: RequestInit) => {
    assert.equal(url, "/api/v1/rider/camera/pipeline");
    assert.equal(init?.method, undefined);
    return Response.json(next);
  });
  const pi = {p: pipeline, headers: {"X-Rider-Session":"s","X-Rider-Device-Session":"s","Content-Type":"application/json"}};
  await applyVisionMode("rider", "pi-ssd", pi);
  next = {...pipeline, revision: 4};
  await assert.rejects(applyVisionMode("rider", "pi-ssd", pi), /unconfirmed/);
  next = {...pipeline, active_profile: {...profile, analysis_location: "venom"}};
  await assert.rejects(applyVisionMode("rider", "pi-ssd", pi), /unconfirmed/);
  await assert.rejects(applyVisionMode("rider", "pi-ssd"), /unconfirmed/);
});

test("Shared taxonomy retries invalid responses and resolves model classes and aliases", async (t) => {
  const taxonomy = {
    categories: [{ category_id: "chair", labels: { pl: "Krzesło", en: "Chair" } }],
    mappings: [{ provider: "test", profile: "objects", raw_label: "seat", category_id: "chair" }],
    model_classes: { example: [{ class_id: 0, raw_label: "seat", category_id: "chair" }] },
  };
  const invalid = [
    {},
    { ...taxonomy, categories: [null] },
    { ...taxonomy, categories: [{ category_id: "chair", labels: { pl: 42 } }] },
    { ...taxonomy, mappings: [null] },
    { ...taxonomy, mappings: [{ ...taxonomy.mappings[0], raw_label: 42 }] },
    { ...taxonomy, model_classes: [] },
    { ...taxonomy, model_classes: { example: [null] } },
    { ...taxonomy, model_classes: { example: [{ ...taxonomy.model_classes.example[0], class_id: -1 }] } },
  ];
  let requests = 0;
  t.mock.method(globalThis, "fetch", async () => {
    requests++;
    if (requests === 1) return new Response(null, { status: 503 });
    return Response.json(invalid[requests - 2] ?? taxonomy);
  });
  await assert.rejects(getVisionTaxonomy(), /vision_taxonomy_unavailable/);
  for (let index = 0; index < invalid.length; index++) await assert.rejects(getVisionTaxonomy(), /vision_taxonomy_invalid/);
  const loaded = await getVisionTaxonomy();
  assert.equal(await getVisionTaxonomy(), loaded);
  assert.equal(requests, invalid.length + 2);
  assert.equal(visionSemanticName(loaded, "test", "objects", "seat", "pl-PL"), "Krzesło");
  assert.equal(visionSemanticName(loaded, "other", "objects", "seat", "pl"), "seat");
  assert.equal(visionSemanticName(loaded, "test", "objects", "seat", "fr"), "seat");
  assert.equal(visionModelClassName(loaded, "example", 0, "en"), "Chair");
  assert.equal(visionModelClassName(loaded, "example", 0, "fr"), "seat");
  assert.equal(visionModelClassName(loaded, "unknown", 0, "pl"), undefined);
  assert.equal(visionModelClassName(loaded, "__proto__", 0, "pl"), undefined);
});
