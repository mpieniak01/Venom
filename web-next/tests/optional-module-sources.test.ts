import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, symlinkSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { watchModuleSources } from "../scripts/watch-module-sources.mjs";

test("loaders require a prepared page and dev edits update the mirror", async (t) => {
  const root = mkdtempSync(join(tmpdir(), "venom-web-"));
  t.after(() => rmSync(root, { force: true, recursive: true }));
  const web = join(root, "web-next");
  const source = join(root, "modules", "sample");
  const target = join(web, "optional-modules", "sample");
  const page = join(source, "web-next", "page.tsx");
  const mirrored = join(target, "page.tsx");
  const script = "generate-optional-modules.mjs";
  const generator = join(web, "scripts", script);
  for (const dir of [join(web, "scripts"), join(source, "web-next"), target]) {
    mkdirSync(dir, { recursive: true });
  }
  copyFileSync(join(process.cwd(), "scripts", script), generator);
  writeFileSync(join(source, "module.json"), JSON.stringify({
    module_id: "sample", frontend: { nav_path: "/sample" },
  }));
  function loaders() {
    return readFileSync(join(web, "lib/generated/optional-module-components.generated.server.ts"), "utf8");
  }
  writeFileSync(page, "initial");
  execFileSync(process.execPath, [generator]);
  assert.doesNotMatch(loaders(), /sample\/page/);
  copyFileSync(page, mirrored);
  execFileSync(process.execPath, [generator]);
  assert.match(loaders(), /sample\/page/);
  const old = join(source, "web-next", "old");
  const copy = join(target, "old");
  mkdirSync(old);
  mkdirSync(copy);
  writeFileSync(join(old, "child.ts"), "example");
  copyFileSync(join(old, "child.ts"), join(copy, "child.ts"));
  symlinkSync(join(source, "module.json"), join(copy, "link"));
  const watchers = watchModuleSources(web);
  t.after(() => watchers.forEach((watcher) => watcher.close()));
  for (const route of ["telemetry", "supervision"]) {
    const handler = join(source, "web-next", `${route}-route.mjs`);
    const imported = () => loaders().includes(`sample/${route}-route.mjs`);
    assert.equal(imported(), false);
    writeFileSync(handler, "export async function POST() {}");
    for (let i = 0; i < 100 && !imported(); i++) await delay(20);
    assert.equal(imported(), true);
    unlinkSync(handler);
    for (let i = 0; i < 100 && imported(); i++) await delay(20);
    assert.equal(imported(), false);
  }
  writeFileSync(page, "updated");
  for (let i = 0; i < 100 && readFileSync(mirrored, "utf8") !== "updated"; i++) await delay(20);
  assert.equal(readFileSync(mirrored, "utf8"), "updated");
  unlinkSync(page);
  for (let i = 0; i < 100 && existsSync(mirrored); i++) await delay(20);
  assert.equal(existsSync(mirrored), false);
  assert.doesNotMatch(loaders(), /sample\/page/);
  writeFileSync(generator, "process.exit(1);");
  writeFileSync(page, "restored");
  for (let i = 0; i < 100 && !existsSync(mirrored); i++) await delay(20);
  assert.ok(existsSync(mirrored));
  assert.doesNotMatch(loaders(), /sample\/page/);
  copyFileSync(join(process.cwd(), "scripts", script), generator);
  writeFileSync(join(source, "web-next", "other.ts"), "retry");
  for (let i = 0; i < 100 && !loaders().includes("sample/page"); i++) await delay(20);
  assert.match(loaders(), /sample\/page/);

  renameSync(old, join(root, "moved"));
  for (let i = 0; i < 100 && existsSync(copy); i++) await delay(20);
  assert.equal(existsSync(copy), false);
  assert.ok(existsSync(join(source, "module.json")));
});
