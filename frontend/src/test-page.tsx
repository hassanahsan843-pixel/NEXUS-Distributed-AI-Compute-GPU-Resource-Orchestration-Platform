import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { createQueryClient, type Me, type Schemas } from "./api/queries";
import { MeContext } from "./ui/me";

type Role = Schemas["Role"];
export const membership = (user: string, role: Role, team?: string): Schemas["Membership"] => ({
  id: `m-${user}-${team ?? "org"}`,
  org_id: "org",
  user_id: user,
  email: `${user}@example.test`,
  display_name: user,
  role,
  ...(team && { team_id: team }),
});

const EACH = ["org:read", "job:read", "node:read", "apikey:manage"];
const MORE: Record<Role | "SUPER", string[]> = {
  VIEWER: [],
  ML_ENGINEER: ["job:create"],
  TEAM_MANAGER: ["job:create", "team:update", "member:manage"],
  ORG_ADMIN: ["job:create", "team:update", "member:manage", "org:update", "team:create"],
  SUPER: [
    "job:create",
    "team:update",
    "member:manage",
    "org:update",
    "team:create",
    "org:create",
    "node:manage",
  ],
};

/** Ada, with a role in a team or in the organization, or as a Super Admin. */
export const ada = (role: Role | "SUPER", team?: string): Me => ({
  user: {
    id: "ada",
    email: "ada@example.test",
    display_name: "ada",
    status: "ACTIVE",
    is_super_admin: role === "SUPER",
    created_at: "2026-12-01T00:00:00Z",
  },
  org_id: "org",
  organizations: [{ id: "org", name: "Org", slug: "org" }],
  memberships: role === "SUPER" ? [] : [membership("ada", role, team)],
  permissions: [...EACH, ...MORE[role]],
});

const Address = () => {
  const { pathname, search } = useLocation();
  return <output data-path={pathname}>{search}</output>;
};
export const pathNow = () => document.querySelector("output")?.dataset.path;

export function show(page: ReactNode, address = "/", me = ada("ORG_ADMIN"), route = "*") {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MeContext value={me}>
        <MemoryRouter initialEntries={[address]}>
          <Routes>
            <Route path={route} element={page} />
            <Route path="*" element={<p>another page</p>} />
          </Routes>
          <Address />
        </MemoryRouter>
      </MeContext>
    </QueryClientProvider>,
  );
}
