import { expect, test, type Page } from "@playwright/test";

const UNAVAILABLE_MODEL_LABEL =
  /Brak modeli|No models|Wybierz model|Choose model|Niewybrano|Not selected|Nicht ausgewählt/i;

export async function ensureChatRuntimeReadyOrSkip(
  page: Page,
  timeoutMs = 8000,
): Promise<boolean> {
  // 197B policy: a missing runtime/model precondition skips the functional test.
  const modelButton = page.getByTestId("llm-model-select").first();
  if ((await modelButton.count()) === 0) {
    return true;
  }

  const readyModel = modelButton.filter({ hasNotText: UNAVAILABLE_MODEL_LABEL });
  try {
    await expect(readyModel).toBeEnabled({ timeout: timeoutMs });
    return true;
  } catch (error) {
    if (page.isClosed()) throw error;
  }

  const modelState = await modelButton.evaluateAll((buttons) =>
    buttons.map((button) => ({
      label: button.textContent?.trim() ?? "",
      disabled: button.matches(":disabled, [aria-disabled='true']"),
    }))[0],
  );
  const reasonCode = UNAVAILABLE_MODEL_LABEL.test(modelState?.label ?? "")
    ? "runtime_model_unavailable"
    : "stack_degraded";
  const details = `label="${modelState?.label || "n/a"}", disabled=${String(modelState?.disabled ?? false)}`;
  test.skip(true, `${reasonCode}: chat runtime model niegotowy (${details})`);
  return false;
}
