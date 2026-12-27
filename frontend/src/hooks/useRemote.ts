import { useEffect, useState } from "react";
import { api } from "../api";

/** Fetch `path` and refetch when it or `revision` changes; never returns data fetched for a previous path. */
export function useRemote<T>(path: string, revision = 0) {
  const [store, setStore] = useState<{ path: string; result: T } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!path) return;
    let active = true;
    const controller = new AbortController();
    api<T>(path, undefined, "GET", controller.signal).then(result => {
      if (active) { setStore({ path, result }); setError(""); }
    }).catch(cause => { if (active) setError(cause.message); });
    return () => { active = false; controller.abort(); };
  }, [path, revision]);
  return { data: store?.path === path ? store.result : null, error };
}
