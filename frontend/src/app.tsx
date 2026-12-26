import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";
import { createBrowserRouter, Navigate, Outlet, RouterProvider, useRouteError } from "react-router";
import { createQueryClient, meQuery } from "./api/queries";
import { session } from "./api/session";
import { Gpus } from "./pages/gpus";
import { Jobs } from "./pages/jobs";
import { Login } from "./pages/login";
import { NewPassword } from "./pages/password";
import { Shell } from "./shell";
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
  if (status === "out") return <Login />;
  return <Inside />;
}

function Inside() {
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
  return (
    <Shell me={me.data}>
      <Outlet />
    </Shell>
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
    children: [
      { index: true, element: <Navigate to="/gpus" replace /> }, // the Overview follows in G1-T15
      { path: "gpus", element: <Gpus /> },
      { path: "jobs", element: <Jobs /> },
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
