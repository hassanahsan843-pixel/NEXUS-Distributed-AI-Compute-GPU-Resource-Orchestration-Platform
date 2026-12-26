import { useInfiniteQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { jobsQuery, type Job } from "../api/queries";
import { count, words } from "../format";
import { Button, ButtonLink, Select } from "../ui/controls";
import { useClearFilters, useFilter, useNow } from "../ui/hooks";
import { useMe } from "../ui/me";
import { Failure, Loading, Moment, Notice, Outdated, Page } from "../ui/page";
import { Simulated, StateLabel } from "../ui/state";
import { Table } from "../ui/table";

export const JOB_STATES = [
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
export const TYPES = [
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
  const me = useMe();
  const [state, setState] = useFilter("state", JOB_STATES);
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
            options={[["", "All"], ...JOB_STATES.map((x) => [x, words(x)] as const)]}
          />
          <Select
            label="Type"
            value={type ?? ""}
            onChange={setType}
            options={[["", "All"], ...TYPES.map((x) => [x, words(x)] as const)]}
          />
          {me.permissions.includes("job:create") && (
            <ButtonLink to="/jobs/new" kind="primary">
              Submit a job
            </ButtonLink>
          )}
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
        <Table
          label="Jobs"
          wide="min-w-[56rem]"
          columns={[
            "State",
            "Job",
            "Reason",
            "Type",
            "Priority",
            { text: "GPUs", end: true },
            { text: "Submitted", end: true },
          ]}
        >
          {jobs.map((job) => (
            <Row key={job.id} job={job} now={now} />
          ))}
        </Table>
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
    <tr>
      <td>
        <StateLabel state={job.state} />
      </td>
      <th scope="row" className="max-w-72 break-words">
        <Link to={`/jobs/${job.id}`} className="hover:underline">
          {job.name}
        </Link>{" "}
        {job.simulated && <Simulated />}
      </th>
      <td className="max-w-96">{reasonOf(job)}</td>
      <td className="whitespace-nowrap">{words(job.type)}</td>
      <td>{words(job.spec.scheduling?.priority ?? "NORMAL")}</td>
      <td className="text-right whitespace-nowrap">{gpusOf(job.spec)}</td>
      <td className="text-right whitespace-nowrap">
        <Moment time={job.submitted_at} now={now} />
      </td>
    </tr>
  );
}
