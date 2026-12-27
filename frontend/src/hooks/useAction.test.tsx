import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useAction } from "./useAction";

function deferred() {
  let resolve!: () => void, reject!: (error: Error) => void;
  const promise = new Promise<void>((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

describe("useAction", () => {
  it("tracks pending by key and clears it when done", async () => {
    const { result } = renderHook(() => useAction());
    const task = deferred();
    let finished: Promise<boolean>;
    act(() => { finished = result.current.run("save", () => task.promise); });
    expect(result.current.pending).toBe("save");
    expect(result.current.isRunning("save")).toBe(true);
    expect(result.current.isRunning("load")).toBe(false);
    await act(async () => { task.resolve(); await finished; });
    expect(result.current.pending).toBe("");
    await expect(finished!).resolves.toBe(true);
  });

  it("keeps each key pending until its own action ends", async () => {
    const { result } = renderHook(() => useAction());
    const slow = deferred(), fast = deferred();
    act(() => { void result.current.run("slow", () => slow.promise); void result.current.run("fast", () => fast.promise); });
    await act(async () => { fast.resolve(); await fast.promise; });
    expect(result.current.isRunning("fast")).toBe(false);
    expect(result.current.isRunning("slow")).toBe(true);
    await act(async () => { slow.resolve(); await slow.promise; });
    expect(result.current.pending).toBe("");
  });

  it("reports the error message and clears it on the next run", async () => {
    const { result } = renderHook(() => useAction());
    let outcome: boolean | undefined;
    await act(async () => { outcome = await result.current.run("save", async () => { throw new Error("Database busy"); }); });
    expect(outcome).toBe(false);
    expect(result.current.error).toBe("Database busy");
    await act(async () => { await result.current.run("save", async () => {}); });
    expect(result.current.error).toBe("");
  });
});
