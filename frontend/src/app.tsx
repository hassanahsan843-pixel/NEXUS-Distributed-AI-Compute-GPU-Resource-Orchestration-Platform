import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";
import { createBrowserRouter, Outlet, RouterProvider, useLocation, useRouteError } from "react-router";
import { createQueryClient, meQuery } from "./api/queries";
import { session } from "./api/session";
import { Gpus } from "./pages/gpus";
import { Jobs } from "./pages/jobs";
import { Join, Register } from "./pages/join";
import { Login } from "./pages/login";
import { NodeDetail } from "./pages/node";
import { Nodes } from "./pages/nodes";
import { Organizations } from "./pages/organizations";
import { Overview } from "./pages/overview";
import { NewPassword } from "./pages/password";
import { Settings } from "./pages/settings";
import { Users } from "./pages/users";
import { Shell } from "./shell";
import { Button } from "./ui/controls";
import { MeContext } from "./ui/me";
import { Failure, Loading, Notice } from "./ui/page";

const useStatus = () => useSyncExternalStore(session.subscribe, () => session.status);

/** Nothing below is shown without a login. The address stays, so the wanted page opens after it. */
function Gate() {
  const status = useStatus();
  useEffect(() => {
    if (status === "starting") session.renew().catch(() => undefined); // the status tells it
  }, [status]);
  if (status === "starting") return <Alone>{<Loading what="your session" />}</Alone>;
  if (status === "unreachable")
    return (
      <Alone>
        <Failure
          what="console"
          error={new Error()}
          retry={() => void session.renew().catch(() => undefined)}
        />
      </Alone>
    );
  if (status === "out") return <Outside />;
  return <Inside />;
}

/** An account is created only with an invitation: without one, there would be nothing to see. */
function Outside() {
  const invited = useLocation().pathname === "/join";
  const [creates, setCreates] = useState(false);
  if (invited && creates) return <Register toLogin={() => setCreates(false)} />;
  return <Login>{invited && <Button onClick={() => setCreates(true)}>I have no account yet</Button>}</Login>;
}

function Inside() {
  const { pathname } = useLocation();
  const me = useQuery(meQuery());
  // From now on this tab stays in its organization, whatever another tab chooses.
  const organization = me.data?.org_id;
  useEffect(() => {
    if (organization && !session.choice) session.choice = { id: organization, byHeader: false };
  }, [organization]);
  if (me.isPending) return <Alone>{<Loading what="your account" />}</Alone>;
  if (!me.data)
    return (
      <Alone>
        <Failure what="account" error={me.error} retry={() => void me.refetch()} />
      </Alone>
    );
  if (me.data.user.status === "PENDING") return <NewPassword email={me.data.user.email} />;
  const { user, organizations } = me.data;
  const nowhere = !user.is_super_admin && organizations.length === 0;
  return (
    <MeContext value={me.data}>
      <Shell me={me.data}>
        {nowhere && !["/join", "/settings"].includes(pathname) ? (
          <div className="p-6">
            <Notice title="You belong to no organization yet">
              Ask an administrator for an invitation to {user.email}, and open its link.
            </Notice>
          </div>
        ) : (
          <Outlet />
        )}
      </Shell>
    </MeContext>
  );
}

const Alone = ({ children }: { children: React.ReactNode }) => (
  <main className="mx-auto max-w-lg p-6">{children}</main>
);

function Broken() {
  const error = useRouteError();
  return (
    <Alone>
      <Failure
        what="page"
        error={error instanceof Error ? error : new Error("unknown")}
        retry={() => window.location.reload()}
      />
    </Alone>
  );
}

const NotFound = () => (
  <div className="p-6">
    <Notice title="This page does not exist">Choose a page in the navigation.</Notice>
  </div>
);

const routes = [
  {
    element: <Gate />,
    errorElement: <Broken />,
    hydrateFallbackElement: (
      <Alone>
        <Loading what="page" />
      </Alone>
    ),
    children: [
      { index: true, element: <Overview /> },
      { path: "gpus", element: <Gpus /> },
      { path: "nodes", element: <Nodes /> },
      { path: "nodes/:id", element: <NodeDetail /> },
      { path: "jobs", element: <Jobs /> },
      // These two need a YAML library, which the first page should not wait for.
      { path: "jobs/new", lazy: async () => ({ Component: (await import("./pages/newjob")).NewJob }) },
      { path: "jobs/:id", lazy: async () => ({ Component: (await import("./pages/job")).JobDetail }) },
      { path: "organizations", element: <Organizations /> },
      { path: "users", element: <Users /> },
      { path: "settings", element: <Settings /> },
      { path: "join", element: <Join /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];

export function App() {
  const [router] = useState(() => createBrowserRouter(routes));
  const [client] = useState(createQueryClient);
  useEffect(
    () =>
      session.subscribe(() => {
        if (session.status === "out") client.clear();
      }),
    [client],
  );
  return (
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
