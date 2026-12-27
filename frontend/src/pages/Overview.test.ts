import { describe, expect, it } from "vitest";
import { overviewSummary } from "./Overview";

describe("overviewSummary", () => {
  it("leads with what needs attention, then the volume behind it", () => {
    expect(overviewSummary({ events: 1355, errors: 15, anomalies: 0, open_incidents: 3 }, "Last 15 minutes")).toEqual({
      incidents: "3 incidents need attention.",
      activity: "1,355 events in the last 15 minutes, 1.1% of them errors.",
    });
  });

  it("handles one incident, anomalies and an empty window", () => {
    expect(overviewSummary({ events: 40, errors: 0, anomalies: 2, open_incidents: 1 }, "Last hour").activity)
      .toBe("40 events in the last hour, no errors. 2 flagged as unusual.");
    expect(overviewSummary({ events: 40, errors: 0, anomalies: 0, open_incidents: 1 }, "Last hour").incidents).toBe("1 incident needs attention.");
    expect(overviewSummary({ events: 0, errors: 0, anomalies: 0, open_incidents: 0 }, "Last hour"))
      .toEqual({ incidents: "No open incidents.", activity: "No events in the last hour." });
  });
});
