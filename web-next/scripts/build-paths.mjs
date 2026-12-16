import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

/** Environment builds stay in a single named directory under the web workspace. */
export function nextDistDir(env = process.env) {
  const value = env.NEXT_DIST_DIR || ".next";
  if (!/^\.next(?:-[a-z0-9-]+)?$/.test(value)) {
    throw new Error("NEXT_DIST_DIR must be .next or .next-<environment>");
  }
  return value;
}

export function prepareNextTsconfig(root, distDir) {
  const filename = `tsconfig${distDir}.generated.json`;
  const target = path.join(root, filename);
  const { include } = JSON.parse(readFileSync(path.join(root, "tsconfig.json"), "utf8"));
  const contents = JSON.stringify({
    extends: "./tsconfig.json",
    include: [...include, `${distDir}/types/**/*.ts`, `${distDir}/dev/types/**/*.ts`],
  }, null, 2) + "\n";

  if (!existsSync(target) || readFileSync(target, "utf8") !== contents) {
    writeFileSync(target, contents);
  }
  return filename;
}
