import { useRef, useState } from "react";

export function useAvatarOperation() {
  const active = useRef(false);
  const [busy, setBusy] = useState(false);

  async function run<T>(action: () => Promise<T>) {
    if (active.current) return undefined;
    active.current = true;
    setBusy(true);
    try {
      return await action();
    } finally {
      active.current = false;
      setBusy(false);
    }
  }

  return { busy, run };
}
