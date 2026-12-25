import { afterEach, describe, expect, it, vi } from "vitest";
import { api, id, number, params, percent } from "./api";

describe("formatters", () => {
  it("pads incident ids", () => {
    expect(id(7)).toBe("INC-0007");
    expect(id(12345)).toBe("INC-12345");
  });

  it("formats percentages to one decimal", () => {
    expect(percent(0.1234)).toBe("12.3%");
    expect(percent(0)).toBe("0.0%");
  });

  it("groups numbers in the Indian style", () => {
    expect(number(1234567)).toBe("12,34,567");
  });
});

describe("params", () => {
  it("drops empty and undefined values", () => {
    expect(params({ mode: "live", q: "", limit: 50, cursor: undefined })).toBe("?mode=live&limit=50");
  });

  it("encodes values", () => {
    expect(params({ q: "a b&c" })).toBe("?q=a+b%26c");
  });

  it("keeps zero", () => {
    expect(params({ offset: 0 })).toBe("?offset=0");
  });
});

describe("api", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(response: Partial<Response>) {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}), ...response });
    vi.stubGlobal("fetch", fetch);
    return fetch;
  }

  it("issues a plain GET when there is no body", async () => {
    const fetch = stubFetch({ json: async () => ({ ok: 1 }) });
    await expect(api("/status", undefined, "GET")).resolves.toEqual({ ok: 1 });
    expect(fetch).toHaveBeenCalledWith("/api/status", { signal: undefined });
  });

  it("sends JSON bodies with a content type", async () => {
    const fetch = stubFetch({});
    await api("/sources", { path: "/var/log/app.log" });
    const [, init] = fetch.mock.calls[0];
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({ "Content-Type": "application/json" });
    expect(init.body).toBe('{"path":"/var/log/app.log"}');
  });

  it("sends form uploads without overriding the multipart boundary", async () => {
    const fetch = stubFetch({});
    const form = new FormData();
    await api("/import", form);
    const [, init] = fetch.mock.calls[0];
    expect(init.headers).toEqual({});
    expect(init.body).toBe(form);
  });

  it("surfaces the server's error detail", async () => {
    stubFetch({ ok: false, json: async () => ({ detail: "Enter an existing local file or directory." }) });
    await expect(api("/sources", {})).rejects.toThrow("Enter an existing local file or directory.");
  });

  it("falls back to a generic message when the error body is not usable", async () => {
    stubFetch({ ok: false, json: async () => { throw new SyntaxError("not json"); } });
    await expect(api("/sources", {})).rejects.toThrow("Check the request or reconnect to SignalDeck.");
  });
});
