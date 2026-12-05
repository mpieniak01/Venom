import { relative } from "node:path";

export default async function* componentTestProgress(events) {
  const localGate = Boolean(process.env.VENOM_PR_FAST_SCOPE);
  for await (const event of events) {
    if (!localGate || event.type !== "test:dequeue" || !event.data.file) continue;

    const { entryFile, file, name } = event.data;
    const path = relative(process.cwd(), file);
    yield `▶ Component ${entryFile ? `${path} · ${name}` : path}\n`;
  }
}
