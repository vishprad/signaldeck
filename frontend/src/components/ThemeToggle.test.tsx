import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ThemeToggle } from "./ThemeToggle";

afterEach(cleanup);

it("marks the current choice and reports a new one", () => {
  const change = vi.fn();
  render(<ThemeToggle choice="system" change={change} />);
  expect(screen.getByRole("group", { name: "Theme" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Auto" }).getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByRole("button", { name: "Dark" }).getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(screen.getByRole("button", { name: "Dark" }));
  expect(change).toHaveBeenCalledWith("dark");
});
