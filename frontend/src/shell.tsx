import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Cpu, LayoutDashboard, ListChecks, LogOut, Server, Settings, Users } from "lucide-react";
import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { NavLink } from "react-router";
import { Live } from "./api/live";
import { organizationsQuery, type Me } from "./api/queries";
import { session } from "./api/session";
import { chooseTheme, themeOf, type Theme } from "./theme";
import { Alert, Button, Select } from "./ui/controls";

/** With `needs`, only for people who can do something there. The server decides about the data. */
const PAGES = [
  { to: "/", text: "Overview", Icon: LayoutDashboard },
  { to: "/gpus", text: "GPU Explorer", Icon: Cpu },
  { to: "/nodes", text: "Nodes", Icon: Server },
  { to: "/jobs", text: "Jobs", Icon: ListChecks },
  { to: "/organizations", text: "Organizations", Icon: Building2, needs: "team:update" },
  { to: "/users", text: "Users", Icon: Users, needs: "member:manage" },
  { to: "/settings", text: "Settings", Icon: Settings },
];

export function Shell({ me, children }: { me: Me; children: ReactNode }) {
  const [problem, setProblem] = useState("");
  const paused = useLive(me.org_id);
  const leave = () => {
    session
      .logout()
      .catch(() => setProblem("You are still logged in, because the server did not answer. Try again."));
  };
  return (
    <div className="grid min-h-dvh grid-rows-[auto_1fr] lg:grid-cols-[14rem_1fr] lg:grid-rows-1">
      <a
        href="#content"
        className="bg-panel sr-only focus:not-sr-only focus:absolute focus:z-10 focus:m-2 focus:px-3 focus:py-2"
      >
        Skip to the content
      </a>
      <header className="border-line bg-panel flex flex-wrap items-center gap-x-4 gap-y-2 border-b px-4 py-2 lg:sticky lg:top-0 lg:h-dvh lg:flex-col lg:flex-nowrap lg:items-stretch lg:gap-4 lg:border-r lg:border-b-0 lg:p-3">
        <p className="px-2 font-semibold tracking-[0.14em] lg:pt-1">NEXUS</p>
        <Organization me={me} />
        <nav aria-label="Pages">
          <ul className="flex flex-wrap gap-1 lg:grid">
            {PAGES.filter((x) => !x.needs || me.permissions.includes(x.needs)).map(({ to, text, Icon }) => (
              <li key={to}>
                <NavLink
                  to={to}
                  end={to === "/"}
                  className="hover:bg-sunken aria-[current=page]:bg-sunken flex h-8 items-center gap-2 rounded-sm px-2 aria-[current=page]:font-semibold"
                >
                  <Icon aria-hidden size={16} />
                  {text}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <div className="ml-auto flex items-center gap-3 lg:mt-auto lg:ml-0 lg:grid lg:gap-2">
          <ThemeChoice />
          <p className="max-lg:sr-only min-w-0 px-2">
            <span className="block truncate font-medium">{me.user.display_name}</span>
            <span className="text-soft block truncate text-sm">{me.user.email}</span>
          </p>
          <Button onClick={leave}>
            <LogOut aria-hidden size={15} />
            Log out
          </Button>
          {problem && <Alert>{problem}</Alert>}
        </div>
      </header>
      <main id="content" tabIndex={-1} className="min-w-0 outline-none">
        {paused && (
          <p role="status" className="text-warn px-4 pt-4 font-medium lg:px-6">
            Live updates paused. The pages refresh every 10 seconds.
          </p>
        )}
        {children}
      </main>
    </div>
  );
}

/** One connection, for the organization of this tab. Returns whether the pages have to do without. */
function useLive(organization: string | null | undefined): boolean {
  const client = useQueryClient();
  const [live] = useState(() => new Live(client));
  useEffect(() => {
    if (!organization) return;
    live.start();
    return () => live.stop();
  }, [live, organization]);
  return useSyncExternalStore(live.subscribe, () => live.paused);
}

/** Members choose among their organizations, a Super Admin among all. */
function Organization({ me }: { me: Me }) {
  const client = useQueryClient();
  const [failed, setFailed] = useState(false);
  const everywhere = me.user.is_super_admin;
  const all = useQuery({ ...organizationsQuery(), enabled: everywhere });
  const own = me.organizations;
  const items = everywhere ? (all.data?.items ?? own) : own;
  const chosen = session.choice?.id ?? me.org_id ?? "";
  const only = items[0];
  if (!everywhere && items.length < 2)
    return <p className="truncate px-2 font-medium">{only?.name ?? "No organization"}</p>;

  const change = (id: string) => {
    setFailed(false);
    session
      .enter(id ? { id, byHeader: !own.some((x) => x.id === id) } : null)
      .then(() => client.invalidateQueries())
      .catch(() => setFailed(true));
  };
  return (
    <div className="grid gap-1 lg:w-full">
      <Select
        label="Organization"
        hideLabel
        value={chosen}
        onChange={change}
        options={[
          ...(chosen ? [] : [["", "Choose an organization"] as const]),
          ...items.map((x) => [x.id, x.name] as const),
        ]}
      />
      {failed && <Alert>The organization could not be changed.</Alert>}
    </div>
  );
}

function ThemeChoice() {
  const [theme, setTheme] = useState(themeOf);
  return (
    <Select
      label="Theme"
      hideLabel
      value={theme}
      onChange={(value) => {
        chooseTheme(value as Theme);
        setTheme(value as Theme);
      }}
      options={[
        ["system", "System theme"],
        ["light", "Light theme"],
        ["dark", "Dark theme"],
      ]}
    />
  );
}
