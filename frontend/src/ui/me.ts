import { createContext, use } from "react";
import type { Me, Schemas } from "../api/queries";

export const MeContext = createContext<Me | null>(null);

/** The person who is logged in. Everything below the frame of the pages knows this. */
export function useMe(): Me {
  const me = use(MeContext);
  if (!me) throw new Error("used outside of the frame");
  return me;
}

type Role = Schemas["Role"];
/** Roles that have a permission only in their own teams (API guide, section 3). The server decides; this only
 * keeps actions away that it would refuse. */
const IN_TEAMS = {
  "member:manage": ["TEAM_MANAGER"],
  "team:update": ["TEAM_MANAGER"],
  "job:create": ["TEAM_MANAGER", "ML_ENGINEER"],
} as const satisfies Record<string, readonly Role[]>;

/** Whether somebody may do something for a team. Without a team: for the whole organization. */
export function may(me: Me, permission: keyof typeof IN_TEAMS, team?: string): boolean {
  if (!me.permissions.includes(permission)) return false;
  if (me.user.is_super_admin || me.memberships.some((x) => x.role === "ORG_ADMIN")) return true;
  const roles: readonly Role[] = IN_TEAMS[permission];
  return me.memberships.some((x) => x.team_id && x.team_id === team && roles.includes(x.role));
}
