#!/usr/bin/env node

import {
  cpSync,
  existsSync,
  lstatSync,
  mkdirSync,
  readlinkSync,
  readdirSync,
  rmSync,
  symlinkSync,
} from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.join(__dirname, "..");
const repoRoot = path.join(webRoot, "..");
const modulesRoot = path.join(repoRoot, "modules");
const webNodeModules = path.join(webRoot, "node_modules");
const webOptionalModulesRoot = path.join(webRoot, "optional-modules");

function ensureModuleNodeModulesLink(moduleDir) {
  const targetPath = path.join(moduleDir, "node_modules");
  const relativeTarget = path.relative(moduleDir, webNodeModules);

  if (!existsSync(targetPath)) {
    symlinkSync(relativeTarget, targetPath, "dir");
    return { status: "created", moduleDir, targetPath, relativeTarget };
  }

  try {
    const stat = lstatSync(targetPath);
    if (stat.isSymbolicLink()) {
      const existing = readlinkSync(targetPath);
      if (existing === relativeTarget) {
        return { status: "ok", moduleDir, targetPath, relativeTarget };
      }
      return {
        status: "skip",
        moduleDir,
        targetPath,
        reason: `existing symlink points to ${existing}`,
      };
    }
    return {
      status: "skip",
      moduleDir,
      targetPath,
      reason: "path exists and is not a symlink",
    };
  } catch (error) {
    return {
      status: "skip",
      moduleDir,
      targetPath,
      reason: String(error),
    };
  }
}

function ensureOptionalModuleWebMirror(moduleDir, moduleDirName) {
  const sourceWebPath = path.join(moduleDir, "web-next");
  const targetPath = path.join(webOptionalModulesRoot, moduleDirName);

  try {
    rmSync(targetPath, { recursive: true, force: true });
    cpSync(sourceWebPath, targetPath, { recursive: true, force: true, dereference: true });
    return { status: "synced" };
  } catch (error) {
    return { status: "skip", reason: String(error) };
  }
}

function main() {
  if (!existsSync(webNodeModules)) {
    console.log("[modules] web-next/node_modules missing, skipping node_modules link prep.");
    return;
  }

  const moduleEntries = existsSync(modulesRoot) ? readdirSync(modulesRoot, { withFileTypes: true }) : [];
  const moduleNames = new Set(
    moduleEntries
      .filter((entry) => entry.isDirectory() && existsSync(path.join(modulesRoot, entry.name, "web-next")))
      .map((entry) => entry.name),
  );

  mkdirSync(webOptionalModulesRoot, { recursive: true });
  if (!lstatSync(webOptionalModulesRoot).isDirectory()) {
    throw new Error("[modules] expected a generated web-next/optional-modules directory");
  }

  let removedWebMirrors = 0;
  for (const entry of readdirSync(webOptionalModulesRoot, { withFileTypes: true })) {
    if ((entry.isDirectory() || entry.isSymbolicLink()) && !moduleNames.has(entry.name)) {
      rmSync(path.join(webOptionalModulesRoot, entry.name), { recursive: true, force: true });
      removedWebMirrors += 1;
    }
  }

  let createdNodeModules = 0;
  let reusedNodeModules = 0;
  let syncedWebMirrors = 0;
  const skipped = [];

  for (const moduleName of moduleNames) {
    const moduleDir = path.join(modulesRoot, moduleName);
    const nodeModulesLinkResult = ensureModuleNodeModulesLink(moduleDir);
    if (nodeModulesLinkResult.status === "created") {
      createdNodeModules += 1;
    } else if (nodeModulesLinkResult.status === "ok") {
      reusedNodeModules += 1;
    } else {
      skipped.push(`${moduleName}: ${nodeModulesLinkResult.reason}`);
    }

    const webMirrorResult = ensureOptionalModuleWebMirror(moduleDir, moduleName);
    if (webMirrorResult.status === "synced") {
      syncedWebMirrors += 1;
    } else if (webMirrorResult.status === "skip" && webMirrorResult.reason) {
      skipped.push(`${moduleName}: ${webMirrorResult.reason}`);
    }
  }

  console.log(
    `[modules] optional module prep: node_modules(created=${createdNodeModules}, reused=${reusedNodeModules}), web-mirrors(synced=${syncedWebMirrors}, removed=${removedWebMirrors}), skipped=${skipped.length}`,
  );
  for (const item of skipped) {
    console.warn(`[modules] skip: ${item}`);
  }
}

main();
