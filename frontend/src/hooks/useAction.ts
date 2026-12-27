import { useCallback, useState } from "react";

/**
 * Run async actions with shared pending and error state.
 * Each run has a key, so one component can track several actions at once (e.g. "status" and "similar").
 */
export function useAction() {
  const [running, setRunning] = useState<string[]>([]);
  const [error, setError] = useState("");
  const run = useCallback(async (key: string, action: () => Promise<unknown>) => {
    setRunning(keys => [...keys, key]);
    setError("");
    try {
      await action();
      return true;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
      return false;
    } finally {
      setRunning(keys => {
        const index = keys.indexOf(key);
        return index < 0 ? keys : [...keys.slice(0, index), ...keys.slice(index + 1)];
      });
    }
  }, []);
  const isRunning = useCallback((key: string) => running.includes(key), [running]);
  return { run, error, pending: running[0] ?? "", isRunning };
}
