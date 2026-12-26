import { useInfiniteQuery } from "@tanstack/react-query";
import { jobsQuery, type Job } from "../api/queries";
import { ago, count, words } from "../format";
import { Button, Select } from "../ui/controls";
import { useClearFilters, useFilter, useNow } from "../ui/hooks";
import { Failure, Loading, Notice, Outdated, Page } from "../ui/page";
import { Simulated, StateLabel } from "../ui/state";

const STATES = [
  "SUBMITTED",
  "VALIDATING",
  "QUEUED",
  "SCHEDULED",
  "ALLOCATING",
  "RUNNING",
  "RETRYING",
  "RECOVERING",
  "SUSPENDED",
  "COMPLETED",
  "FAILED",
  "CANCELLED",
] as const satisfies readonly Job["state"][];
const TYPES = [
  "TRAINING",
  "DISTRIBUTED_TRAINING",
  "FINE_TUNING",
  "EVALUATION",
  "INFERENCE",
  "PREPROCESSING",
  "BATCH",
] as const satisfies readonly Job["type"][];

/** What the job waits for or why it ended, in the words of the server. */
export function reasonOf(job: Job): string {
  const place = job.queue_position === undefined ? "" : `Position ${job.queue_position} in its queue`;
  return [job.reason_text ?? (job.reason && words(job.reason)), place].filter(Boolean).join(". ") || "–";
}

export function gpusOf({ resources, distributed }: Job["spec"]): string {
  const each = resources.gpu;
  const nodes = distributed?.nodes ?? 1;
  return nodes > 1 && each ? `${nodes} × ${each}` : `${each}`;
}

export function Jobs() {
  const [state, setState] = useFilter("state", STATES);
  const [type, setType] = useFilter("type", TYPES);
  const query = useInfiniteQuery(jobsQuery({ ...(state && { state }), ...(type && { type }) }));
  const now = useNow();
  const clear = useClearFilters();
  const jobs = query.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <Page
      title="Jobs"
      summary={
        jobs.length > 0 &&
        `${count(jobs.length, "job")}${query.hasNextPage ? " loaded, there are more" : ""}, the newest first`
      }
      tools={
        <>
          <Select
            label="State"
            value={state ?? ""}
            onChange={setState}
            options={[["", "All"], ...STATES.map((x) => [x, words(x)] as const)]}
          />
          <Select
            label="Type"
            value={type ?? ""}
            onChange={setType}
            options={[["", "All"], ...TYPES.map((x) => [x, words(x)] as const)]}
          />
        </>
      }
    >
      {query.isPending && <Loading what="jobs" />}
      {query.isError && !query.data && (
        <Failure what="jobs" error={query.error} retry={() => void query.refetch()} />
      )}
      {query.data && query.isError && <Outdated since={query.dataUpdatedAt} now={now} />}
      {query.data && jobs.length === 0 && (state || type) && (
        <Notice title="No job matches the filter" action={<Button onClick={clear}>Show all</Button>} />
      )}
      {query.data && jobs.length === 0 && !state && !type && (
        <Notice title="No job has been submitted yet">
          Jobs of your teams appear here, with the reason for their state.
        </Notice>
      )}
      {jobs.length > 0 && (
        <div
          // The table can be wider than the window. With the focus it scrolls by keyboard.
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          className="border-line bg-panel overflow-x-auto rounded-md border"
          role="region"
          aria-label="Jobs"
        >
          <table className="w-full min-w-[56rem] border-collapse text-left">
            <thead className="text-soft text-sm">
              <tr className="[&>th]:border-line [&>th]:border-b [&>th]:px-3 [&>th]:py-2 [&>th]:font-medium">
                <th scope="col">State</th>
                <th scope="col">Job</th>
                <th scope="col">Reason</th>
                <th scope="col">Type</th>
                <th scope="col">Priority</th>
                <th scope="col" className="text-right">
                  GPUs
                </th>
                <th scope="col" className="text-right">
                  Submitted
                </th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((job) => (
                <Row key={job.id} job={job} now={now} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {query.hasNextPage && (
        <div>
          <Button busy={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
            {query.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        </div>
      )}
    </Page>
  );
}

function Row({ job, now }: { job: Job; now: number }) {
  return (
    <tr className="[&>*]:border-line [&>*]:px-3 [&>*]:py-1.5 [&>*]:align-top [&:not(:last-child)>*]:border-b">
      <td>
        <StateLabel state={job.state} />
      </td>
      <th scope="row" className="max-w-72 font-medium break-words">
        {job.name} {job.simulated && <Simulated />}
      </th>
      <td className="max-w-96">{reasonOf(job)}</td>
      <td className="whitespace-nowrap">{words(job.type)}</td>
      <td>{words(job.spec.scheduling?.priority ?? "NORMAL")}</td>
      <td className="text-right whitespace-nowrap">{gpusOf(job.spec)}</td>
      <td className="text-right whitespace-nowrap">
        <time dateTime={job.submitted_at} title={new Date(job.submitted_at).toLocaleString("en")}>
          {ago(job.submitted_at, now)}
        </time>
      </td>
    </tr>
  );
}
