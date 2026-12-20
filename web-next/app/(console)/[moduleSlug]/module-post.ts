import { isOptionalModuleEnabled, resolveOptionalModuleBySlug } from "@/lib/generated/optional-modules.generated";

type Handler = (request: Request) => Promise<Response>;

export function modulePost(loaders: Record<string, () => Promise<Handler>>,
  resolve = resolveOptionalModuleBySlug,
) {
  return async function POST(request: Request, context: { params: Promise<{ moduleSlug: string }> }) {
    const { moduleSlug } = await context.params;
    const manifest = resolve(moduleSlug);
    if (!manifest || !Object.hasOwn(loaders, manifest.moduleId) ||
        !isOptionalModuleEnabled(manifest)) {
      return new Response(null, { status: 404 });
    }
    const handle = await loaders[manifest.moduleId]();
    return handle(request);
  };
}
