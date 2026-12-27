import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Incident } from "../api";
import { IncidentList, Severity } from "./ui";

afterEach(cleanup);

const incident = (id: number, title: string): Incident => ({
  id, title, service: "orders", severity: "high", status: "open",
  started: 1_790_000_000, updated: 1_790_000_060, count: 3, mode: "live", family: "",
});

describe("IncidentList", () => {
  it("shows an empty state", () => {
    render(<IncidentList items={[]} open={() => {}} />);
    expect(screen.getByText("No incidents to review")).toBeTruthy();
  });

  it("opens the incident that was clicked and marks the selected one", () => {
    const open = vi.fn();
    render(<IncidentList compact items={[incident(1, "Database down"), incident(2, "Slow checkout")]} open={open} selected={2} />);
    fireEvent.click(screen.getByText("Database down"));
    expect(open).toHaveBeenCalledWith(1);
    expect(screen.getByText("Slow checkout").closest("button")?.getAttribute("aria-current")).toBe("true");
  });
});

describe("Severity", () => {
  it("normalises case for display and styling", () => {
    const { container } = render(<Severity value="HIGH" />);
    expect(container.firstElementChild?.className).toBe("severity high");
    expect(screen.getByText("high")).toBeTruthy();
  });
});
