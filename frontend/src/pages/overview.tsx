import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { clusterQuery, queuesQuery, teamsQuery, type Schemas } from "../api/queries";
import { bytesOf, count, duration, percent, rounded } from "../format";
import { Figures } from "../ui/figures";
import { useNow } from "../ui/hooks";
import { Meter } from "../ui/meter";
import { Failure, Loading, Notice, Outdated, Page } from "../ui/page";
import { NODE_STATES, Simulated, StateLabel, type State } from "../ui/state";
import { Section, Table } from "../ui/table";
import { JOB_STATES } from "./jobs";

type Capacity = Schemas["Capacity"];

export function Overview() {
  const cluster = useQuery(clusterQuery());
  const now = useNow();
  const data = cluster.data;
  return (
    <Page title="Overview" summary={data && <Share share={data.simulated_share} />}>
      {cluster.isPending && <Loading what="cluster" />}
      {cluster.isError && !data && (
        <Failure what="cluster" error={cluster.error} retry={() => void cluster.refetch()} />
      )}
      {data && cluster.isError && <Outdated since={cluster.dataUpdatedAt} now={now} />}
      {data && (
        <>
          <Figures
            totals={{
              gpus: data.gpus.total,
              healthy: data.gpus.allocatable,
              allocated: data.gpus.allocated,
              measured: data.gpus_measured,
              busy: data.gpu_utilization_pct ?? 0,
            }}
            healthy="ready for jobs"
          />
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            <Card title="Nodes">
              <States
                counts={data.nodes_by_state}
                order={NODE_STATES}
                to="/nodes"
                none="No node is connected yet."
              />
            </Card>
            <Card title="Jobs" note="Finished ones of the last 24 hours">
              <States counts={data.jobs_by_state} order={JOB_STATES} to="/jobs" none="There is no job." />
            </Card>
            <Card title="Reserved for jobs" note="Of what jobs may use on ready nodes">
              <Reserved
                label="CPU"
                of={data.cpu_millis}
                text={`${rounded(data.cpu_millis.allocated / 1000)} / ${rounded(data.cpu_millis.allocatable / 1000)} cores`}
              />
              <Reserved
                label="Memory"
                of={data.memory_bytes}
                text={bytesOf(data.memory_bytes.allocated, data.memory_bytes.allocatable)}
              />
            </Card>
          </div>
          <Queues />
        </>
      )}
    </Page>
  );
}

function Share({ share }: { share: number }) {
  if (share === 0) return null;
  return (
    <span className="flex items-center gap-2">
      <Simulated />
      {share === 1 ? "All nodes are simulated" : `${percent(100 * share)} of the nodes are simulated`}
    </span>
  );
}

function Card({ title, note, children }: { title: string; note?: string; children: React.ReactNode }) {
  return (
    <section className="border-line bg-panel grid content-start gap-2 rounded-md border px-4 py-3">
      <div>
        <h2 className="font-semibold">{title}</h2>
        {note && <p className="text-soft text-sm">{note}</p>}
      </div>
      {children}
    </section>
  );
}

function States({
  counts,
  order,
  to,
  none,
}: {
  counts: Record<string, number>;
  order: readonly State[];
  to: string;
  none: string;
}) {
  const present = order.filter((state) => counts[state]);
  if (present.length === 0) return <p className="text-soft">{none}</p>;
  return (
    <ul className="grid gap-0.5">
      {present.map((state) => (
        <li key={state}>
          <Link
            to={`${to}?state=${state}`}
            className="hover:bg-sunken -mx-2 flex items-center justify-between rounded-sm px-2 py-0.5"
          >
            <StateLabel state={state} />
            <span className="font-medium">{counts[state]?.toLocaleString("en")}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

const Reserved = ({ label, of, text }: { label: string; of: Capacity; text: string }) => (
  <Meter
    label={label}
    value={of.allocatable ? (100 * of.allocated) / of.allocatable : undefined}
    text={text}
  />
);

function Queues() {
  const queues = useQuery(queuesQuery());
  const teams = useQuery(teamsQuery());
  const items = queues.data?.items ?? [];
  return (
    <Section title="Queues">
      {queues.isPending && <Loading what="queues" />}
      {queues.isError && !queues.data && (
        <Failure what="queues" error={queues.error} retry={() => void queues.refetch()} />
      )}
      {queues.data && items.length === 0 && (
        <Notice title="There is no queue">A new team gets a queue of the same name.</Notice>
      )}
      {items.length > 0 && (
        <Table
          label="Queues"
          wide="min-w-[34rem]"
          columns={["Queue", "Team", { text: "Waiting", end: true }, { text: "Longest wait", end: true }]}
        >
          {items.map((queue) => (
            <tr key={queue.id}>
              <th scope="row">
                {queue.name} {queue.paused && <span className="text-warn font-medium">Paused</span>}
              </th>
              <td>
                {queue.team_id
                  ? (teams.data?.items.find((x) => x.id === queue.team_id)?.name ?? "")
                  : "Whole organization"}
              </td>
              <td className="text-right">{count(queue.depth, "job")}</td>
              <td className="text-right">
                {queue.oldest_wait_seconds == null ? "–" : duration(queue.oldest_wait_seconds)}
              </td>
            </tr>
          ))}
        </Table>
      )}
    </Section>
  );
}
