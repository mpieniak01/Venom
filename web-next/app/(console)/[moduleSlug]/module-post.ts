import { getEnabledOptionalModuleNavItems, resolveOptionalModuleBySlug } from "@/lib/generated/optional-modules.generated";

type Handler = (request: Request) => Promise<Response>;

export function modulePost(loaders: Record<string, () => Promise<Handler>>) {
  return async function POST(request: Request, context: { params: Promise<{ moduleSlug: string }> }) {
    const { moduleSlug } = await context.params;
    const manifest = resolveOptionalModuleBySlug(moduleSlug);
    if (!manifest || !Object.hasOwn(loaders, manifest.moduleId) ||
        !getEnabledOptionalModuleNavItems().some((item) => item.href === manifest.routePath)) {
      return new Response(null, { status: 404 });
    }
    const handle = await loaders[manifest.moduleId]();
    return handle(request);
  };
}
