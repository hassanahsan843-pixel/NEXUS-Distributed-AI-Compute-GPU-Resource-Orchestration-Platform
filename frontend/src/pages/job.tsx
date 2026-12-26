import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router";
import {
  jobEventsQuery,
  jobQuery,
  membersQuery,
  queuesQuery,
  teamsQuery,
  type Job,
  type Schemas,
} from "../api/queries";
import { duration, words } from "../format";
import { ButtonLink } from "../ui/controls";
import { useFilter, useNow } from "../ui/hooks";
import { may, useMe } from "../ui/me";
import { Back, Failure, Loading, Moment, Outdated, Page } from "../ui/page";
import { Simulated, StateLabel } from "../ui/state";
import { Facts, Section, Table } from "../ui/table";
import { gpusOf, reasonOf } from "./jobs";
import { textOfSpec } from "./spec";

/** "USER:0197…" as a name. */
export function actorOf(actor: string, members: readonly Schemas["Membership"][]): string {
  const [kind, id] = actor.split(":");
  if (kind === "SYSTEM") return "NEXUS";
  if (kind === "API_KEY") return "An API key";
  return members.find((x) => x.user_id === id)?.display_name ?? "Somebody who is not a member";
}

export function JobDetail() {
  const me = useMe();
  const { id = "" } = useParams();
  const query = useQuery(jobQuery(id));
  const teams = useQuery(teamsQuery());
  const queues = useQuery(queuesQuery());
  const members = useQuery(membersQuery());
  const now = useNow();
  const [view, setView] = useFilter("view", ["specification"]);
  const job = query.data;
  const back = <Back to="/jobs" text="Jobs" />;
  if (!job)
    return (
      <Page title="Job" back={back}>
        {query.isPending ? (
          <Loading what="job" />
        ) : (
          <Failure what="job" error={query.error} retry={() => void query.refetch()} />
        )}
      </Page>
    );
  const people = members.data?.items ?? [];
  const { resources, execution } = job.spec;
  return (
    <Page
      title={job.name}
      back={back}
      summary={
        <span className="text-ink flex flex-wrap items-center gap-x-3">
          <StateLabel state={job.state} />
          <span>{reasonOf(job)}</span>
          {job.simulated && <Simulated />}
        </span>
      }
      tools={
        may(me, "job:create", job.team_id) && (
          <ButtonLink to={`/jobs/new?from=${job.id}`}>Submit again with changes</ButtonLink>
        )
      }
    >
      {query.isError && <Outdated since={query.dataUpdatedAt} now={now} />}
      <Facts
        items={[
          ["Type", words(job.type)],
          ["Team", teams.data?.items.find((x) => x.id === job.team_id)?.name ?? ""],
          ["Queue", queues.data?.items.find((x) => x.id === job.queue_id)?.name ?? ""],
          ["Priority", words(job.spec.scheduling?.priority ?? "NORMAL")],
          ["Submitted by", members.data ? actorOf(`USER:${job.submitted_by}`, people) : ""],
          ["Submitted", <Moment key="submitted" time={job.submitted_at} now={now} />],
          ["Duration", durationOf(job, now)],
          ["GPUs", gpusOf(job.spec)],
          ["CPU and memory of each node", `${resources.cpu} cores, ${resources.memory}`],
          ["Image", execution.image],
        ]}
      />
      <Section
        title={view ? "Specification" : "History"}
        action={
          <button
            type="button"
            className="font-medium underline"
            onClick={() => setView(view ? "" : "specification")}
          >
            {view ? "Show the history" : "Show the specification"}
          </button>
        }
      >
        {view ? (
          <pre
            // It can be wider than the window. With the focus it scrolls by keyboard.
            // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
            tabIndex={0}
            role="region"
            aria-label="Specification"
            className="border-line bg-panel overflow-x-auto rounded-md border p-4 font-mono text-sm"
          >
            {textOfSpec(job.spec)}
          </pre>
        ) : (
          <History job={job} people={people} now={now} />
        )}
      </Section>
    </Page>
  );
}

export function durationOf(job: Job, now: number): string {
  if (!job.started_at) return "Not started";
  const end = job.finished_at ? Date.parse(job.finished_at) : now;
  return duration((end - Date.parse(job.started_at)) / 1000);
}

function History({ job, people, now }: { job: Job; people: Schemas["Membership"][]; now: number }) {
  const events = useQuery(jobEventsQuery(job.id, job.version));
  if (events.isPending) return <Loading what="history" />;
  if (!events.data)
    return <Failure what="history" error={events.error} retry={() => void events.refetch()} />;
  return (
    <Table
      label="History"
      wide="min-w-[34rem]"
      columns={["State", "Reason", "By", { text: "When", end: true }]}
    >
      {events.data.items.toReversed().map((event) => (
        <tr key={event.id}>
          <th scope="row">{event.to_state ? <StateLabel state={event.to_state} /> : words(event.kind)}</th>
          <td>{event.reason ? words(event.reason) : "–"}</td>
          <td>{actorOf(event.actor, people)}</td>
          <td className="text-right whitespace-nowrap">
            <Moment time={event.created_at} now={now} />
          </td>
        </tr>
      ))}
    </Table>
  );
}
