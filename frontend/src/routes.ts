import { ChartNoAxesCombined, FlaskConical, Layers3, Logs, Sparkles, Waypoints } from "lucide-react";

export type Page = "overview" | "logs" | "incidents" | "assistant" | "sources" | "evaluation";

export const navigation = [
  { page: "overview", label: "Overview", icon: ChartNoAxesCombined },
  { page: "logs", label: "Log explorer", icon: Logs },
  { page: "incidents", label: "Incidents", icon: Waypoints },
  { page: "assistant", label: "Assistant", icon: Sparkles },
  { page: "sources", label: "Sources", icon: Layers3 },
  { page: "evaluation", label: "Evaluation", icon: FlaskConical },
] as const;

/** Read the page and optional incident id from the URL hash, e.g. `#incidents/12`. */
export function currentRoute(hash = window.location.hash): { page: Page; incident: number | null } {
  const [name, identifier] = hash.replace("#", "").split("/");
  const page = navigation.some(item => item.page === name) ? name as Page : "overview";
  const incident = page === "incidents" && /^\d+$/.test(identifier ?? "") ? Number(identifier) : null;
  return { page, incident };
}
