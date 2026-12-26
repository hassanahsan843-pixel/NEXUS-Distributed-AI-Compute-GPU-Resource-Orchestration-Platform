import { ArrowLeft } from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { Link } from "react-router";
import { ApiError } from "../api/problem";
import { ago } from "../format";
import { Button } from "./controls";

type PageProps = {
  title: string;
  back?: ReactNode;
  summary?: ReactNode;
  tools?: ReactNode;
  children: ReactNode;
};

export function Page({ title, back, summary, tools, children }: PageProps) {
  useTitle(title);
  return (
    <div className="grid gap-4 p-4 lg:px-6 lg:py-5">
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          {back}
          <h1 className="text-lg font-semibold break-words">{title}</h1>
          {summary && <div className="text-soft">{summary}</div>}
        </div>
        {tools && <div className="flex flex-wrap items-center gap-3">{tools}</div>}
      </header>
      {children}
    </div>
  );
}

/** To the list that a detail belongs to. */
export const Back = ({ to, text }: { to: string; text: string }) => (
  <Link to={to} className="text-soft inline-flex items-center gap-1 text-sm hover:underline">
    <ArrowLeft aria-hidden size={13} />
    {text}
  </Link>
);

export function useTitle(title: string) {
  useEffect(() => {
    document.title = `${title} · NEXUS`;
  }, [title]);
}

/** How long ago, with the exact time for the pointer. */
export function Moment({ time, now }: { time: string; now: number }) {
  return (
    <time dateTime={time} title={new Date(time).toLocaleString("en")}>
      {ago(time, now)}
    </time>
  );
}

/** What stands in the place of data. */
export function Notice({
  title,
  children,
  action,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="border-line bg-panel grid justify-items-start gap-2 rounded-md border px-5 py-8">
      <h2 className="font-semibold">{title}</h2>
      {children && <div className="text-soft max-w-prose">{children}</div>}
      {action}
    </div>
  );
}

export function Loading({ what }: { what: string }) {
  return (
    <p role="status" className="text-soft px-1 py-8">
      Loading {what}…
    </p>
  );
}

export function Failure({ error, what, retry }: { error: Error; what: string; retry?: () => void }) {
  if (error instanceof ApiError && error.code === "ORGANIZATION_REQUIRED")
    return (
      <Notice title="Choose an organization">
        This page shows the {what} of one organization. Choose it at the top of the navigation.
      </Notice>
    );
  if (error instanceof ApiError && error.status === 403)
    return (
      <Notice title={`You cannot see the ${what}`}>
        Your role does not include this. An administrator of your organization can change it.
      </Notice>
    );
  const known = error instanceof ApiError;
  return (
    <div role="alert">
      <Notice
        title={`The ${what} could not be loaded`}
        action={retry && <Button onClick={retry}>Try again</Button>}
      >
        <p>{known ? `${error.message}.` : "Something in the console failed."}</p>
        {known && error.detail && <p>{error.detail}</p>}
        {known && error.traceId && (
          <p>
            For support, name this number: <code className="font-mono text-sm">{error.traceId}</code>
          </p>
        )}
      </Notice>
    </div>
  );
}

/** The data on the screen is old, because the last refresh failed. */
export function Outdated({ since, now }: { since: number; now: number }) {
  const seconds = Math.floor((now - since) / 1000);
  return (
    <p role="status" className="text-warn font-medium">
      Not refreshed for {seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min`}. The console keeps
      trying.
    </p>
  );
}
