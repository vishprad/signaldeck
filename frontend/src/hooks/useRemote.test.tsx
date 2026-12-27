import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useRemote } from "./useRemote";

afterEach(() => vi.unstubAllGlobals());

function deferredFetch() {
  const pending = new Map<string, (value: unknown) => void>();
  const signals = new Map<string, AbortSignal>();
  vi.stubGlobal("fetch", vi.fn((url: string, init: RequestInit) => {
    signals.set(url, init.signal as AbortSignal);
    return new Promise(resolve => pending.set(url, body => resolve({ ok: true, json: async () => body })));
  }));
  return { pending, signals };
}

describe("useRemote", () => {
  it("does nothing for an empty path", () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const { result } = renderHook(() => useRemote(""));
    expect(result.current).toEqual({ data: null, error: "" });
    expect(fetch).not.toHaveBeenCalled();
  });

  it("never shows data fetched for a previous path", async () => {
    const { pending, signals } = deferredFetch();
    const { result, rerender } = renderHook(({ path }) => useRemote<string>(path), { initialProps: { path: "/a" } });
    rerender({ path: "/b" });
    expect(signals.get("/api/a")?.aborted).toBe(true);
    await act(async () => pending.get("/api/a")?.("stale"));
    expect(result.current.data).toBeNull();
    await act(async () => pending.get("/api/b")?.("fresh"));
    await waitFor(() => expect(result.current.data).toBe("fresh"));
  });

  it("reports request failures", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, json: async () => ({ detail: "Database busy" }) }));
    const { result } = renderHook(() => useRemote("/logs"));
    await waitFor(() => expect(result.current.error).toBe("Database busy"));
    expect(result.current.data).toBeNull();
  });
});
