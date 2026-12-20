import { execFileSync } from "node:child_process";
import { copyFileSync, existsSync, lstatSync, mkdirSync, readdirSync, rmSync, watch } from "node:fs";
import path from "node:path";

// Next watches only web-next. Update existing generated mirrors in place so
// Fast Refresh sees source edits without tearing down unrelated modules.
export function watchModuleSources(webRoot) {
  const mirrors = path.join(webRoot, "optional-modules");
  if (!existsSync(mirrors)) return [];
  const watchers = [];
  // The registry spans all modules. Retry a failed generation on the next edit.
  let registryPending = false;
  for (const entry of readdirSync(mirrors, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const source = path.resolve(webRoot, "../modules", entry.name, "web-next");
    const target = path.join(mirrors, entry.name);
    if (!lstatSync(source, { throwIfNoEntry: false })?.isDirectory()) continue;
    const report = (error) => console.warn("[modules]", entry.name, error.message);
    try {
      const watcher = watch(source, { recursive: true, persistent: false }, (_, file) => {
        if (!file || file.split(path.sep).some((part) => !part || part.startsWith("."))) return;
        try {
          const registered = /^page\.[jt]sx?$/.test(file) || file === "telemetry-route.mjs" || file === "supervision-route.mjs";
          const mirrored = path.join(target, file);
          const existed = registered && existsSync(mirrored);
          syncFile(source, target, file);
          if (registered && existed !== existsSync(mirrored)) registryPending = true;
          if (registryPending) {
            execFileSync(process.execPath, [path.join(webRoot, "scripts/generate-optional-modules.mjs")]);
            registryPending = false;
          }
        } catch (error) { report(error); }
      });
      watcher.on("error", report);
      watchers.push(watcher);
    } catch (error) { report(error); }
  }
  return watchers;
}

function syncFile(source, target, file) {
  if (!lstatSync(target, { throwIfNoEntry: false })?.isDirectory()) return;
  for (const part of file.split(path.sep)) {
    source = path.join(source, part);
    target = path.join(target, part);
    if (lstatSync(source, { throwIfNoEntry: false })?.isSymbolicLink() ||
        lstatSync(target, { throwIfNoEntry: false })?.isSymbolicLink()) return;
  }
  const stat = lstatSync(source, { throwIfNoEntry: false });
  if (stat?.isFile()) {
    mkdirSync(path.dirname(target), { recursive: true });
    copyFileSync(source, target);
  } else if (!stat) {
    rmSync(target, { recursive: true, force: true });
  }
}
