import type { Incident, Plan } from "../types";
import { IN_PROGRESS } from "./format";

/** Priority rank of every incident the planner has seen (1 = most urgent). */
export function rankMap(plan: Plan): Record<string, number> {
  const m: Record<string, number> = {};
  plan.assignments.forEach((a) => { m[a.incident_id] = a.rank; });
  plan.unassigned.forEach((u) => { m[u.incident_id] = u.rank; });
  return m;
}

function group(i: Incident): number {
  if (i.status === "awaiting_review") return 0;
  if (i.status === "pending_confirmation") return 1;
  if (IN_PROGRESS.includes(i.status)) return 2;
  return 3;
}

/** Needs-review first by planner rank, then waiting-on-driver, in progress, finished. */
export function sortIncidents(incidents: Incident[], ranks: Record<string, number>): Incident[] {
  return [...incidents].sort((a, b) => {
    const g = group(a) - group(b);
    if (g) return g;
    if (group(a) === 0) return (ranks[a.id] ?? 99) - (ranks[b.id] ?? 99);
    return a.detected_sim_t - b.detected_sim_t;
  });
}
