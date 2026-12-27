import { afterEach, describe, expect, it } from "vitest";
import { THEME_KEY, applyTheme, resolveTheme, storedChoice } from "./theme";

afterEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
});

describe("theme", () => {
  it("resolves Auto from the operating system preference", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
    expect(resolveTheme("light", true)).toBe("light");
  });

  it("saves an explicit choice and forgets it for Auto", () => {
    expect(applyTheme("dark", false)).toBe("dark");
    expect(window.localStorage.getItem(THEME_KEY)).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(storedChoice()).toBe("dark");
    applyTheme("system", false);
    expect(window.localStorage.getItem(THEME_KEY)).toBeNull();
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(storedChoice()).toBe("system");
  });

  it("ignores unknown stored values", () => {
    window.localStorage.setItem(THEME_KEY, "sepia");
    expect(storedChoice()).toBe("system");
  });
});
