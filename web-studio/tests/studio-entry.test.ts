import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, mkdirSync, readFileSync, readdirSync, lstatSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { act, createContext, createElement, useContext, useEffect, useState } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";
import { prepareStudio } from "../scripts/prepare-studio.mjs";

const appRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repositoryRoot = path.dirname(appRoot);
const require = createRequire(import.meta.url);

function fixture() {
  const repository = mkdtempSync(path.join(os.tmpdir(), "venom-studio-entry-"));
  const app = path.join(repository, "web-studio");
  mkdirSync(app);
  writeFileSync(path.join(app, "package.json"), JSON.stringify({ name: "studio-fixture", version: "1.0.0" }));
  return { repository, app, shared: path.join(repository, "web-next", "node_modules") };
}

function installFixtureTree(shared: string) {
  mkdirSync(path.join(shared, "next"), { recursive: true });
  writeFileSync(path.join(shared, "next", "package.json"), "{}");
  const publicDir = path.join(path.dirname(shared), "public");
  mkdirSync(publicDir);
  writeFileSync(path.join(publicDir, "chat2-capture-worklet.js"), readFileSync(path.join(repositoryRoot, "web-next/public/chat2-capture-worklet.js")));
}

test("preparation refuses absent shared dependencies without partial installation", () => {
  const item = fixture();
  try {
    assert.throws(() => prepareStudio(item.app), /existing web-next\/node_modules/);
    assert.deepEqual(readdirSync(item.app), ["package.json"]);
  } finally { rmSync(item.repository, { recursive: true, force: true }); }
});

test("preparation shares dependencies idempotently and prepares only own metadata and required worklet", () => {
  const item = fixture();
  const originalRole = process.env.ENVIRONMENT_ROLE;
  try {
    process.env.ENVIRONMENT_ROLE = "preprod";
    installFixtureTree(item.shared);
    const sharedSentinel = path.join(path.dirname(item.shared), "shared-sentinel.json");
    writeFileSync(sharedSentinel, "untouched");
    prepareStudio(item.app);
    const link = path.join(item.app, "node_modules");
    assert.equal(lstatSync(link).isSymbolicLink(), true);
    assert.equal(realpathSync(link), realpathSync(item.shared));
    const inode = lstatSync(link).ino;
    const metadata = JSON.parse(readFileSync(path.join(item.app, "public/meta.json"), "utf8"));
    assert.equal(metadata.appName, "studio-fixture");
    assert.equal(metadata.version, "1.0.0");
    assert.equal(metadata.environmentRole, "preprod");
    assert.equal(metadata.generatedBy, "web-studio/scripts/prepare-studio.mjs");
    prepareStudio(item.app);
    assert.equal(lstatSync(link).ino, inode);
    assert.equal(readFileSync(sharedSentinel, "utf8"), "untouched");
    assert.deepEqual(readdirSync(path.dirname(item.shared)).sort(), ["node_modules", "public", "shared-sentinel.json"]);
    assert.deepEqual(readdirSync(item.app).sort(), ["lib", "node_modules", "package.json", "public"]);
    assert.match(readFileSync(path.join(item.app, "lib/studio-pilot.generated.ts"), "utf8"), /pilotLoader: .* = null;/);
  } finally {
    if (originalRole === undefined) delete process.env.ENVIRONMENT_ROLE;
    else process.env.ENVIRONMENT_ROLE = originalRole;
    rmSync(item.repository, { recursive: true, force: true });
  }
});

test("preparation copies real worklet bytes, refreshes changed source and omits unrelated assets", () => {
  const item = fixture();
  try {
    installFixtureTree(item.shared);
    const sharedPublic = path.join(path.dirname(item.shared), "public");
    const worklet = path.join(sharedPublic, "chat2-capture-worklet.js");
    const target = path.join(item.app, "public", "chat2-capture-worklet.js");
    const sha = (value: Uint8Array) => createHash("sha256").update(value).digest("hex");
    const actualSource = readFileSync(path.join(repositoryRoot, "web-next/public/chat2-capture-worklet.js"));
    writeFileSync(path.join(sharedPublic, "unrelated.svg"), "not copied");
    prepareStudio(item.app);
    assert.deepEqual(readFileSync(target), actualSource);
    const initialHash = sha(readFileSync(target));
    assert.equal(initialHash, sha(actualSource));
    const updated = Buffer.concat([actualSource, Buffer.from("\n// fixture source revision\n")]);
    writeFileSync(worklet, updated);
    prepareStudio(item.app);
    assert.deepEqual(readFileSync(target), updated);
    assert.equal(sha(readFileSync(target)), sha(readFileSync(worklet)));
    assert.notEqual(sha(readFileSync(target)), initialHash);
    assert.deepEqual(readdirSync(path.join(item.app, "public")).sort(), ["chat2-capture-worklet.js", "meta.json"]);
    assert.equal(readFileSync(path.join(sharedPublic, "unrelated.svg"), "utf8"), "not copied");
  } finally { rmSync(item.repository, { recursive: true, force: true }); }
});

test("preparation refreshes the shared avatar model and presets without copying other public files", () => {
  const item = fixture();
  try {
    installFixtureTree(item.shared);
    const shared = path.join(path.dirname(item.shared), "public", "avatar");
    const target = path.join(item.app, "public", "avatar");
    mkdirSync(path.join(shared, "skin"), { recursive: true });
    writeFileSync(path.join(shared, "skin", "sample.webp"), "sample");
    const model = "venom-tripo-p2-open-mouth.glb";
    for (const version of ["first", "second"]) {
      writeFileSync(path.join(shared, model), version);
      prepareStudio(item.app);
      assert.equal(readFileSync(path.join(target, model), "utf8"), version);
      assert.equal(readFileSync(path.join(target, "skin", "sample.webp"), "utf8"), "sample");
    }
    rmSync(path.join(shared, "skin", "sample.webp"));
    prepareStudio(item.app);
    assert.equal(existsSync(path.join(target, "skin", "sample.webp")), false);
  } finally { rmSync(item.repository, { recursive: true, force: true }); }
});

test("preparation fails before writes when the required shared worklet is absent", () => {
  const item = fixture();
  try {
    installFixtureTree(item.shared);
    rmSync(path.join(path.dirname(item.shared), "public", "chat2-capture-worklet.js"));
    assert.throws(() => prepareStudio(item.app), /chat2-capture-worklet/);
    assert.deepEqual(readdirSync(item.app), ["package.json"]);
  } finally { rmSync(item.repository, { recursive: true, force: true }); }
});

test("preparation enables only the configured Smart Life module and removes its mirror when disabled", (t) => {
  const item = fixture();
  const flag = process.env.NEXT_PUBLIC_FEATURE_SMART_HOME;
  const modules = process.env.API_OPTIONAL_MODULES;
  t.after(() => {
    if (flag === undefined) delete process.env.NEXT_PUBLIC_FEATURE_SMART_HOME;
    else process.env.NEXT_PUBLIC_FEATURE_SMART_HOME = flag;
    if (modules === undefined) delete process.env.API_OPTIONAL_MODULES;
    else process.env.API_OPTIONAL_MODULES = modules;
    rmSync(item.repository, { recursive: true, force: true });
  });
  installFixtureTree(item.shared);
  const smartLife = "venom-module-smart-life";
  for (const name of [smartLife, "venom-module-rider"]) {
    const source = path.join(item.repository, "modules", name, "web-next");
    mkdirSync(source, { recursive: true });
    writeFileSync(path.join(source, "page.tsx"), "export default function Page() { return null; }");
  }
  process.env.NEXT_PUBLIC_FEATURE_SMART_HOME = "true";
  process.env.API_OPTIONAL_MODULES = "manifest:modules/venom-module-rider/module.json";
  prepareStudio(item.app);
  const generated = path.join(item.app, "lib/studio-pilot.generated.ts");
  assert.match(readFileSync(generated, "utf8"), /pilotLoader: .* = null;/);

  process.env.API_OPTIONAL_MODULES += ",manifest:modules/venom-module-smart-life/module.json";
  prepareStudio(item.app);
  const mirrors = path.join(item.app, "optional-modules");
  assert.deepEqual(readdirSync(mirrors), [smartLife]);
  assert.match(readFileSync(generated, "utf8"), /import.*venom-module-smart-life/);

  process.env.NEXT_PUBLIC_FEATURE_SMART_HOME = "false";
  prepareStudio(item.app);
  assert.deepEqual(readdirSync(mirrors), []);
  assert.match(readFileSync(generated, "utf8"), /pilotLoader: .* = null;/);
});

/** Evaluate real TSX with inert boundary adapters; no fetch, media or runtime. */
function loadTsx(file: string, imports: Record<string, unknown>) {
  const code = ts.transpileModule(readFileSync(file, "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText;
  const loaded = { exports: {} as Record<string, unknown> };
  const resolve = (name: string) => {
    if (Object.hasOwn(imports, name)) return imports[name];
    if (["react", "react/jsx-runtime"].includes(name)) return require(name);
    throw new Error("Unexpected Studio test dependency: " + name);
  };
  new Function("require", "module", "exports", code)(resolve, loaded, loaded.exports);
  return loaded.exports;
}

const nativeReference = {
  runtime: "omni-native-peft-text", adapter_id: "omni-p13-145",
  weights_sha256: "9f6863cda26a452e89085ea28628a57cd7f10742d9a0337ade100fd0eb58c493",
  config_sha256: "b".repeat(64), snapshot_sha256: "c".repeat(64),
  runtime_id: "omni-native-peft-text:omni-p13-145:9f6863cda26a452e89085ea28628a57cd7f10742d9a0337ade100fd0eb58c493",
};

function shellExports(selection: typeof nativeReference | null = null, onController?: (input: Record<string, unknown>) => void, overrides: Record<string, unknown> = {}) {
  const noCall = () => { throw new Error("No runtime/transport expected during SSR"); };
  const nullComponent = () => null;
  const imports: Record<string, unknown> = {
    "react": { ...require("react"), useSyncExternalStore: () => true },
    "next/link": ({ children, prefetch, scroll, onNavigate, ...props }: React.PropsWithChildren<Record<string, unknown>>) => {
      void prefetch; void scroll; void onNavigate;
      return createElement("a", props, children);
    },
    "@/components/ui/select": {
      Select: nullComponent, SelectContent: nullComponent, SelectItem: nullComponent, SelectTrigger: nullComponent,
    },
    "@/components/ui/sheet": { Sheet: nullComponent, SheetContent: nullComponent, SheetTitle: nullComponent, SheetTrigger: nullComponent },
    "next/dynamic": () => nullComponent,
    "lucide-react": new Proxy({}, { get: () => nullComponent }),
    "@/lib/i18n": { useLanguage: () => ({ t: (key: string) => key, language: "pl", setLanguage: noCall }) },
    "@/lib/i18n/preferences": loadTsx(path.join(repositoryRoot, "web-next/lib/i18n/preferences.ts"), {}),
    "@/lib/theme": { useTheme: () => ({ theme: "venom-dark", setTheme: noCall }) },
    "@/components/ui/ui-style-picker": { UiStylePicker: nullComponent },
    "@/lib/session": { useSession: () => ({ sessionId: "fixture-session", setSessionId: noCall }) },
    "@/lib/api-client": { apiFetch: noCall },
    "@/hooks/use-api": { cancelSimpleChatStream: noCall },
    "@/lib/chat-sessions": { readChatSessions: () => [] },
    "@/lib/chat-materials": { materialBlocked: () => false },
    "@/lib/chat-audio": { supportsLocalOmniVoice: () => false },
    "@/components/cockpit/hooks/use-cockpit-interactive-state": { useCockpitInteractiveState: () => ({
      state: { sending: false, chatMode: "direct", selectedLlmModel: "fixture", selectedLlmServer: "ollama" },
      setters: { setMessage: noCall, setSending: noCall }, optimistic: { simpleRequestDetails: {} },
    }) },
    "@/components/cockpit/hooks/use-cockpit-layout": { useCockpitLayout: () => ({}) },
    "./use-conversation-controller": { useConversationController: (input: Record<string, unknown>) => {
      onController?.(input);
      return { historyMessages: [], normalRequestIds: [], chatUi: { handleSend: noCall, handleChatScroll: noCall },
        sessionActions: { handleSessionReset: noCall } };
    } },
    "./use-native-text-chat": { useNativeTextChat: () => ({
      state: {selection, previous: null, persistent: false},
      adapters: [{...nativeReference, label: "P13"}], ready: true, busy: false, error: null,
      refresh: noCall, change: noCall,
    }) },
    "./use-conversation-data": { useConversationData: () => ({ data: {}, loading: false, error: null, refresh: noCall }) },
    "./use-session-draft": { useSessionDraft: () => useState("") },
    "./use-chat-materials": { useChatMaterials: () => ({ items: [], capabilities: null, uploading: false, upload: noCall }) },
    "@/components/cockpit/cockpit-chat-send": { resolveEffectiveChatModelSelection: () => "" },
    "./studio-model-picker": { StudioModelPicker: nullComponent, resolveStudioModelSelection: (_catalog: unknown, _server: string, model: string) => model },
    "./studio-operation-simulator": {
      StudioOperationSimulator: () => createElement("aside", { "data-testid": "operation-simulator" }),
    },
    "./studio-materials": { StudioMaterials: nullComponent },
    "./studio-thread": { StudioThread: nullComponent },
    "./studio.css": {},
  };
  imports["./studio-drafts"] = loadTsx(path.join(repositoryRoot, "web-next/components/chat/studio-drafts.tsx"), imports);
  imports["@/components/avatar/use-conversation-avatar-visibility"] = loadTsx(
    path.join(repositoryRoot, "web-next/components/avatar/use-conversation-avatar-visibility.ts"), {},
  );
  imports["@/components/avatar/avatar-state"] = loadTsx(
    path.join(repositoryRoot, "web-next/components/avatar/avatar-state.ts"),
    { "@/lib/status": loadTsx(path.join(repositoryRoot, "web-next/lib/status.ts"), {}) },
  );
  imports["@/lib/studio-operation-simulator"] = loadTsx(
    path.join(repositoryRoot, "web-next/lib/studio-operation-simulator.ts"),
    { "./api-client": { apiFetch: noCall } },
  );
  const nativeApi = loadTsx(path.join(repositoryRoot, "web-next/lib/native-text-chat.ts"), {
    "./api-client": {apiFetch: noCall},
  });
  imports["./native-text-picker"] = loadTsx(path.join(repositoryRoot, "web-next/components/chat/native-text-picker.tsx"), {
    "@/lib/i18n": imports["@/lib/i18n"], "@/lib/native-text-chat": nativeApi,
  });
  return loadTsx(path.join(repositoryRoot, "web-next/components/chat/studio-shell.tsx"), {...imports, ...overrides});
}

function loadChatLayout(
  StudioShell: React.ComponentType<import("../../web-next/components/chat/studio-shell").StudioShellProps>,
  pilotEnabled = false,
  pathname = "/chat2",
) {
  const StudioRouteShell = loadTsx(path.join(repositoryRoot, "web-next/components/chat/studio-route-shell.tsx"), {
    "next/navigation": { usePathname: () => pathname },
    "./studio-shell": { StudioShell },
  }).StudioRouteShell;
  return loadTsx(path.join(appRoot, "app/chat2/layout.tsx"), {
    "@/components/chat/studio-route-shell": { StudioRouteShell },
    "@/lib/studio-pilot.server": { isStudioPilotEnabled: () => pilotEnabled },
  }).default as (props: { children?: React.ReactNode }) => React.ReactElement<{
    lightNormal: boolean;
    operationSimulatorEnabled: boolean;
    operationChatProposalsEnabled: boolean;
  }>;
}

test("standalone Studio keeps ordinary sending available without native text routes", () => {
  const unsupported = () => { throw new Error("Standalone Studio must not call native text routes"); };
  const nativeApi = {
    fetchNativeTextState: unsupported,
    fetchNativeTextCatalog: unsupported,
    selectNativeText: unsupported,
    rollbackNativeText: unsupported,
  };
  const realHook = loadTsx(path.join(repositoryRoot, "web-next/components/chat/use-native-text-chat.ts"), {
    "@/lib/native-text-chat": nativeApi,
  });
  const StudioShell = shellExports(null, undefined, {
    "./use-native-text-chat": realHook,
    "./use-session-draft": { useSessionDraft: (key: string) => useState(key.startsWith("materials:") ? "" : "Gotowe") },
    "@/components/cockpit/cockpit-chat-send": { resolveEffectiveChatModelSelection: () => "fixture" },
  }).StudioShell;
  const Page = loadChatLayout(StudioShell as React.ComponentType);

  const html = renderToStaticMarkup(createElement(Page));
  assert.doesNotMatch(html, /chat2\.nativeText\./);
  const send = html.match(/<button[^>]*class="studio-button studio-send"[^>]*>/)?.[0];
  assert.ok(send);
  assert.doesNotMatch(send, /disabled/);
});

test("disabled native text stays idle on mount, focus, and explicit actions", async () => {
  const { JSDOM } = await import("jsdom");
  const dom = new JSDOM('<div id="root"></div>');
  const globals = { window: dom.window, document: dom.window.document, IS_REACT_ACT_ENVIRONMENT: true };
  const originals = new Map(
    Object.keys(globals).map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]),
  );
  for (const [key, value] of Object.entries(globals)) {
    Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
  }
  const calls = { state: 0, catalog: 0, select: 0, rollback: 0 };
  const state = { selection: nativeReference, previous: null, persistent: false };
  type Native = ReturnType<typeof import("../../web-next/components/chat/use-native-text-chat").useNativeTextChat>;
  const useNative = loadTsx(
    path.join(repositoryRoot, "web-next/components/chat/use-native-text-chat.ts"),
    { "@/lib/native-text-chat": {
      fetchNativeTextState: async () => { calls.state++; return state; },
      fetchNativeTextCatalog: async () => { calls.catalog++; return []; },
      selectNativeText: async () => { calls.select++; return state; },
      rollbackNativeText: async () => { calls.rollback++; return state; },
    } },
  ).useNativeTextChat as (enabled: boolean) => Native;
  function Probe() {
    const { refresh, change } = useNative(false);
    useEffect(() => {
      void refresh();
      void change(nativeReference.adapter_id);
      void change();
    }, [refresh, change]);
    return null;
  }
  const { createRoot } = await import("react-dom/client");
  const root = createRoot(dom.window.document.getElementById("root")!);
  try {
    await act(async () => { root.render(createElement(Probe)); });
    await act(async () => {
      dom.window.dispatchEvent(new dom.window.Event("focus"));
    });
    assert.deepEqual(calls, { state: 0, catalog: 0, select: 0, rollback: 0 });
  } finally {
    await act(async () => { root.unmount(); });
    dom.window.close();
    for (const [key, descriptor] of originals) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else Reflect.deleteProperty(globalThis, key);
    }
  }
});

function shell() {
  return shellExports().StudioShell as React.ComponentType<{ showLegacyLink?: boolean }>;
}

test("shared Full shell retains its legacy navigation by default", () => {
  const html = renderToStaticMarkup(createElement(shell()));
  assert.match(html, /data-testid="chat2-shell"/);
  assert.match(html, /href="\/chat"/);
  assert.match(html, /aria-label="chat2.back"/);
});

test("the Chat 2.0 avatar flag hides the control and card independently of Orb", () => {
  const keys = ["NEXT_PUBLIC_CHAT2_AVATAR_ENABLED", "NEXT_PUBLIC_ORB_AVATAR_ENABLED"] as const;
  const previous = keys.map(key => process.env[key]);
  const ServerShell = shell();
  const StudioShell = shellExports(null, undefined, {
    "@/components/avatar/use-conversation-avatar-visibility": {
      useConversationAvatarVisibility: (open: boolean) => ({ open, active: open }),
    },
  }).StudioShell as typeof ServerShell;
  const renderShell = () => renderToStaticMarkup(createElement(StudioShell));
  try {
    delete process.env.NEXT_PUBLIC_CHAT2_AVATAR_ENABLED;
    process.env.NEXT_PUBLIC_ORB_AVATAR_ENABLED = "false";
    // The server cannot read the saved preference. Only mount after hydration.
    const initial = renderToStaticMarkup(createElement(ServerShell));
    assert.match(initial, /chat2\.avatar/);
    assert.doesNotMatch(initial, /aria-controls="studio-conversation-avatar"/);
    const defaultHtml = renderShell();
    assert.match(defaultHtml, /chat2\.avatar/);
    assert.match(defaultHtml, /aria-controls="studio-conversation-avatar"/);
    assert.doesNotMatch(defaultHtml, /studio-with-avatar/);

    process.env.NEXT_PUBLIC_CHAT2_AVATAR_ENABLED = "false";
    process.env.NEXT_PUBLIC_ORB_AVATAR_ENABLED = "true";
    const disabled = renderShell();
    assert.doesNotMatch(disabled, /chat2\.avatar|studio-conversation-avatar/);
    assert.match(disabled, /aria-label="chat2.placeholder"/);

    process.env.NEXT_PUBLIC_CHAT2_AVATAR_ENABLED = "true";
    assert.match(renderShell(), /aria-controls="studio-conversation-avatar"/);
  } finally {
    keys.forEach((key, index) => {
      const value = previous[index];
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    });
  }
});

test("ordinary Studio SSR exposes the real native picker without selecting or loading weights", () => {
  let controller: Record<string, unknown> | undefined;
  const StudioShell = shellExports(null, input => { controller = input; }).StudioShell as React.ComponentType;
  const html = renderToStaticMarkup(createElement(StudioShell));
  assert.equal(controller?.nativeSelection, null);
  assert.match(html, /aria-label="chat2.nativeText.title"/);
  assert.match(html, /chat2.nativeText.reference/);
  assert.match(html, /chat2.nativeText.ordinary/);
  assert.ok(html.includes("chat2.documents: chat2.unknown"));
  assert.doesNotMatch(html, /chat2.nativeText.probing/);
});

test("native overlay reaches the shared conversation controller and renders its pinned identity", () => {
  let controller: Record<string, unknown> | undefined;
  const StudioShell = shellExports(nativeReference, input => { controller = input; }).StudioShell as React.ComponentType;
  const html = renderToStaticMarkup(createElement(StudioShell));
  assert.deepEqual(controller?.nativeSelection, nativeReference);
  assert.match(html, new RegExp(nativeReference.weights_sha256));
  assert.match(html, /chat2.nativeText.rollback/);
  assert.match(html, /chat2.nativeText.direct/);
  for (const feature of ["documents", "images", "voice"]) {
    assert.ok(html.includes("chat2." + feature + ": chat2.unsupported"));
  }
  assert.match(html, /aria-label="chat2.chooseFiles"[^>]*disabled=""/);
  assert.doesNotMatch(html, /chat2.nativeText.ordinary/);
});

test("standalone entry renders the same shell without a dead classic link", () => {
  const StudioShell = shell();
  const Page = loadChatLayout(StudioShell as React.ComponentType);
  const html = renderToStaticMarkup(createElement(Page));
  assert.match(html, /data-testid="chat2-shell"/);
  assert.match(html, /aria-label="chat2.placeholder"/);
  assert.doesNotMatch(html, /href="\/chat"/);
  assert.match(html, /chat2.send/);
});

test("Studio Pilot is optional and its shared route renders next to the retained chat", () => {
  const disabled = renderToStaticMarkup(createElement(loadChatLayout(shell())));
  assert.doesNotMatch(disabled, /href="\/chat2\/pilot"/);

  const Layout = loadChatLayout(shell(), true, "/chat2/pilot");
  const html = renderToStaticMarkup(createElement(Layout, null, createElement("div", null, "Smart Life")));
  assert.match(html, /href="\/chat2"/);
  assert.match(html, /href="\/chat2\/pilot" aria-current="page"/);
  assert.match(html, /class="studio-chat-stage" inert=""/);
  assert.match(html, /aria-label="chat2.placeholder"/);
  assert.match(html, /data-testid="studio-pilot".*Smart Life/);
});

test("standalone Studio defaults to lightweight Normal", () => {
  const normal = "NEXT_PUBLIC_STUDIO_LIGHT_NORMAL";
  const previous = process.env[normal];
  const Page = loadChatLayout(() => null);
  try {
    delete process.env[normal];
    assert.equal(Page({}).props.lightNormal, true);
    process.env[normal] = "0";
    assert.equal(Page({}).props.lightNormal, false);
  } finally {
    if (previous === undefined) delete process.env[normal];
    else process.env[normal] = previous;
  }
});

test("standalone operation simulator is explicitly enabled and defaults to off", () => {
  const variable = "NEXT_PUBLIC_STUDIO_OPERATION_SIMULATOR";
  const previous = process.env[variable];
  const Page = loadChatLayout(shell());
  try {
    delete process.env[variable];
    assert.doesNotMatch(renderToStaticMarkup(createElement(Page)), /data-testid="operation-simulator"/);
    process.env[variable] = "1";
    assert.match(renderToStaticMarkup(createElement(Page)), /data-testid="operation-simulator"/);
  } finally {
    if (previous === undefined) delete process.env[variable];
    else process.env[variable] = previous;
  }
});

test("standalone chat proposals require explicit opt-in apart from the simulator", () => {
  const simulator = "NEXT_PUBLIC_STUDIO_OPERATION_SIMULATOR";
  const proposals = "NEXT_PUBLIC_STUDIO_OPERATION_CHAT_PROPOSALS";
  const previous = [process.env[simulator], process.env[proposals]];
  const Page = loadChatLayout(() => null);
  try {
    delete process.env[simulator];
    delete process.env[proposals];
    assert.equal(Page({}).props.operationSimulatorEnabled, false);
    assert.equal(Page({}).props.operationChatProposalsEnabled, false);
    process.env[simulator] = "1";
    assert.equal(Page({}).props.operationSimulatorEnabled, true);
    assert.equal(Page({}).props.operationChatProposalsEnabled, false);
    process.env[proposals] = "1";
    assert.equal(Page({}).props.operationChatProposalsEnabled, true);
    process.env[proposals] = "true";
    assert.equal(Page({}).props.operationChatProposalsEnabled, false);
  } finally {
    [simulator, proposals].forEach((key, index) => {
      if (previous[index] === undefined) delete process.env[key];
      else process.env[key] = previous[index];
    });
  }
});

test("standalone root redirects to chat2 without touching a provider", () => {
  const redirects: string[] = [];
  const Page = loadTsx(path.join(appRoot, "app/page.tsx"), {
    "next/navigation": { redirect: (url: string) => { redirects.push(url); } },
  }).default as () => void;
  Page();
  assert.deepEqual(redirects, ["/chat2"]);
});

test("route discovery stays inside the standalone app and cannot expose Full pages", () => {
  function pages(directory: string): string[] {
    return readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
      const absolute = path.join(directory, entry.name);
      if (entry.isDirectory()) return pages(absolute);
      return /^page\.(tsx?|jsx?)$/.test(entry.name) ? [path.relative(path.join(appRoot, "app"), absolute)] : [];
    });
  }
  assert.deepEqual(pages(path.join(appRoot, "app")).sort(), ["chat2/page.tsx", "chat2/pilot/page.tsx", "page.tsx"]);
  const config = JSON.parse(readFileSync(path.join(appRoot, "tsconfig.json"), "utf8"));
  assert.deepEqual(config.compilerOptions.paths["@/*"], ["../web-next/*"]);
  const layout = readFileSync(path.join(appRoot, "app/layout.tsx"), "utf8");
  assert.match(layout, /export \{ default \} from "@\/app\/layout"/);
  assert.doesNotMatch(layout, /Sidebar|ConsoleLayout|TopBar|SystemStatusBar|ModelIntrospection/);
});

for (const command of ["dev:turbo", "dev:turbo:debug"]) {
  test(`${command} prepares fresh dependencies and forwards UI host/port unchanged through npm`, () => {
    const item = fixture();
    try {
      installFixtureTree(item.shared);
      writeFileSync(path.join(item.app, "package.json"), readFileSync(path.join(appRoot, "package.json")));
      mkdirSync(path.join(item.app, "scripts"));
      writeFileSync(path.join(item.app, "scripts/prepare-studio.mjs"), readFileSync(path.join(appRoot, "scripts/prepare-studio.mjs")));
      const sharedScripts = path.join(path.dirname(item.shared), "scripts");
      mkdirSync(sharedScripts);
      writeFileSync(path.join(sharedScripts, "studio-pilot-config.mjs"), readFileSync(path.join(repositoryRoot, "web-next/scripts/studio-pilot-config.mjs")));
      const capture = path.join(item.repository, "arguments.json");
      writeFileSync(path.join(sharedScripts, "serve-with-proxy.mjs"), `
        import {writeFileSync,existsSync,realpathSync} from 'node:fs';
        writeFileSync(process.env.ARGV_CAPTURE, JSON.stringify({
          args:process.argv.slice(2), prepared:existsSync('public/chat2-capture-worklet.js'),
          dependencies:realpathSync('node_modules'), apiPort:process.env.PORT
        }));
      `);
      execFileSync("npm", ["run", command, "--", "--hostname", "127.0.0.1", "--port", "3300"], {
        cwd:item.app, env:{...process.env, PORT:"8800", ARGV_CAPTURE:capture}, stdio:"pipe",
      });
      const observed = JSON.parse(readFileSync(capture, "utf8"));
      assert.deepEqual(observed.args, ["dev", "--turbo", "--hostname", "127.0.0.1", "--port", "3300"]);
      assert.equal(observed.prepared, true);
      assert.equal(observed.dependencies, realpathSync(item.shared));
      assert.equal(observed.apiPort, "8800");
    } finally { rmSync(item.repository, {recursive:true, force:true}); }
  });
}


test("scoped task cancellation starts one task at a time and preserves order", async () => {
  const cancelInOrder = shellExports().cancelStudioTasksInOrder as (
    ids: readonly string[], cancel: (id: string) => Promise<void>
  ) => Promise<void>;
  const started: string[] = [];
  const releases = new Map<string, () => void>();
  const pending = cancelInOrder(["first", "second", "third"], id => {
    started.push(id);
    return new Promise<void>(resolve => { releases.set(id, resolve); });
  });
  assert.deepEqual(started, ["first"]);
  releases.get("first")!(); await Promise.resolve();
  assert.deepEqual(started, ["first", "second"]);
  releases.get("second")!(); await Promise.resolve();
  assert.deepEqual(started, ["first", "second", "third"]);
  releases.get("third")!(); await pending;
  assert.deepEqual(started, ["first", "second", "third"]);
});

test("cancellation sequence does not start later tasks after an unhandled callback failure", async () => {
  const cancelInOrder = shellExports().cancelStudioTasksInOrder as (
    ids: readonly string[], cancel: (id: string) => Promise<void>
  ) => Promise<void>;
  const started: string[] = [];
  await assert.rejects(cancelInOrder(["first", "second", "third"], async id => {
    started.push(id);
    if (id === "second") throw new Error("failed callback");
  }), /failed callback/);
  assert.deepEqual(started, ["first", "second"]);
});


test("session switch preserves the owner of an in-flight native adapter change", async () => {
  const { JSDOM } = await import("jsdom");
  const dom = new JSDOM('<!doctype html><div id="native-session-root"></div>', {
    url: "http://localhost/",
  });
  const globals: Record<string, unknown> = {
    window: dom.window,
    document: dom.window.document,
    HTMLElement: dom.window.HTMLElement,
    IS_REACT_ACT_ENVIRONMENT: true,
  };
  const originals = new Map(
    Object.keys(globals).map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]),
  );
  for (const [key, value] of Object.entries(globals)) {
    Object.defineProperty(globalThis, key, { value, writable: true, configurable: true });
  }
  Object.defineProperty(dom.window, "matchMedia", {
    value: () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }),
    configurable: true,
  });

  const { createRoot } = await import("react-dom/client");
  const { document } = dom.window;
  const root = createRoot(document.getElementById("native-session-root")!);
  const emptySelection = { selection: null, previous: null, persistent: false };
  let resolveSwitch!: (value: unknown) => void;
  const pendingSwitch = new Promise(resolve => { resolveSwitch = resolve; });
  let stateReads = 0;
  let switches = 0;
  const api = {
    fetchNativeTextState: async () => {
      stateReads++;
      return emptySelection;
    },
    fetchNativeTextCatalog: async () => [{ ...nativeReference, label: "P13" }],
    selectNativeText: () => {
      switches++;
      return pendingSwitch;
    },
    rollbackNativeText: async () => emptySelection,
  };
  type Native = ReturnType<typeof import("../../web-next/components/chat/use-native-text-chat").useNativeTextChat>;
  const realHook = loadTsx(
    path.join(repositoryRoot, "web-next/components/chat/use-native-text-chat.ts"),
    { "@/lib/native-text-chat": api },
  ).useNativeTextChat as () => Native;

  let native!: Native;
  let controller: Record<string, unknown> | undefined;
  const Session = createContext({
    sessionId: "first",
    setSessionId: (session: string) => { void session; },
  });
  const StudioShell = shellExports(null, input => { controller = input; }, {
    "@/lib/session": { useSession: () => useContext(Session) },
    "./use-native-text-chat": {
      useNativeTextChat: () => {
        native = realHook();
        return native;
      },
    },
  }).StudioShell as React.ComponentType;

  function Sessions() {
    const [sessionId, setSessionId] = useState("first");
    return createElement(
      Session.Provider,
      { value: { sessionId, setSessionId } },
      createElement("output", { id: "selected-session" }, sessionId),
      createElement("button", {
        id: "change-session",
        onClick: () => setSessionId("second"),
      }, "Change session"),
      createElement(StudioShell),
    );
  }

  try {
    await act(async () => { root.render(createElement(Sessions)); });
    assert.equal(native.ready, true);
    let change!: Promise<boolean>;
    act(() => { change = native.change(nativeReference.adapter_id); });
    assert.equal(native.busy, true);

    await act(async () => { document.getElementById("change-session")!.click(); });
    assert.equal(document.getElementById("selected-session")?.textContent, "second");
    assert.equal(controller?.nativeSelection, null);

    await act(async () => {
      resolveSwitch({ ...emptySelection, selection: nativeReference });
      await change;
    });
    assert.deepEqual(controller?.nativeSelection, nativeReference);
    assert.ok(document.body.textContent?.includes(nativeReference.weights_sha256));
    assert.equal(native.busy, false);
    assert.equal(stateReads, 1);
    assert.equal(switches, 1);
  } finally {
    await act(async () => { root.unmount(); });
    dom.window.close();
    for (const [key, descriptor] of originals) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else Reflect.deleteProperty(globalThis, key);
    }
  }
});
