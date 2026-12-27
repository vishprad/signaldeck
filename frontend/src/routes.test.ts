import { describe, expect, it } from "vitest";
import { currentRoute } from "./routes";

describe("currentRoute", () => {
  it("reads the page from the hash", () => {
    expect(currentRoute("#sources")).toEqual({ page: "sources", incident: null });
  });

  it("reads an incident id only on the incidents page", () => {
    expect(currentRoute("#incidents/12")).toEqual({ page: "incidents", incident: 12 });
    expect(currentRoute("#logs/12")).toEqual({ page: "logs", incident: null });
  });

  it("ignores ids that are not whole numbers", () => {
    expect(currentRoute("#incidents/abc")).toEqual({ page: "incidents", incident: null });
  });

  it("falls back to the overview for unknown or empty hashes", () => {
    expect(currentRoute("")).toEqual({ page: "overview", incident: null });
    expect(currentRoute("#nowhere")).toEqual({ page: "overview", incident: null });
  });
});
