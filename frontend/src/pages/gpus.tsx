import { useQuery } from "@tanstack/react-query";
import { nodesQuery, type Gpu, type Node } from "../api/queries";
import { bytesOf, count, duration, MISSING, percent, words } from "../format";
import { Button, Select } from "../ui/controls";
import { useClearFilters, useFilter, useNow } from "../ui/hooks";
import { Meter } from "../ui/meter";
import { Failure, Loading, Notice, Outdated, Page } from "../ui/page";
import { Simulated, StateLabel } from "../ui/state";

const OLD = 30; // seconds; older data shows its age
const HEALTH = ["HEALTHY", "DEGRADED", "UNHEALTHY", "MISSING"] as const;
const USE = ["free", "used"] as const;

export type Totals = { gpus: number; healthy: number; allocated: number; measured: number; busy: number };

/** Capacity, allocated and utilized are three different things. The last is a mean of those that report. */
export function totalsOf(nodes: readonly Node[]): Totals {
  const all = nodes.flatMap((node) => node.gpus);
  // A lost node still has its last values, but nobody measures them now.
  const now = nodes.filter((node) => node.state !== "LOST").flatMap((node) => node.gpus);
  const measured = now.flatMap((gpu) => gpu.utilization_pct ?? []);
  return {
    gpus: all.length,
    healthy: now.filter((gpu) => gpu.health === "HEALTHY").length,
    allocated: all.filter((gpu) => gpu.allocated).length,
    measured: measured.length,
    busy: measured.reduce((sum, value) => sum + value, 0) / (measured.length || 1),
  };
}

export function Gpus() {
  const query = useQuery(nodesQuery());
  const now = useNow();
  const clear = useClearFilters();
  const [model, setModel] = useFilter("model");
  const [health, setHealth] = useFilter("health", HEALTH);
  const [use, setUse] = useFilter("use", USE);

  const nodes = query.data?.items.filter((node) => node.state !== "REMOVED") ?? [];
  const models = [...new Set(nodes.flatMap((node) => node.gpus.map((gpu) => gpu.model)))].sort();
  const filtered = Boolean(model ?? health ?? use);
  const fits = (gpu: Gpu) =>
    (!model || gpu.model === model) &&
    (!health || gpu.health === health) &&
    (!use || gpu.allocated === (use === "used"));
  const shown = nodes
    .map((node) => ({ node, gpus: node.gpus.filter(fits) }))
    .filter(({ gpus }) => !filtered || gpus.length);

  return (
    <Page
      title="GPU Explorer"
      tools={
        <>
          <Select
            label="Model"
            value={model ?? ""}
            onChange={setModel}
            options={[
              ["", "All"],
              ...[...new Set([...models, ...(model ? [model] : [])])].map((x) => [x, x] as const),
            ]}
          />
          <Select
            label="Health"
            value={health ?? ""}
            onChange={setHealth}
            options={[["", "All"], ...HEALTH.map((x) => [x, words(x)] as const)]}
          />
          <Select
            label="Use"
            value={use ?? ""}
            onChange={setUse}
            options={[
              ["", "All"],
              ["free", "Free"],
              ["used", "In use"],
            ]}
          />
        </>
      }
    >
      {query.isPending && <Loading what="GPUs" />}
      {query.isError && !query.data && (
        <Failure what="GPUs" error={query.error} retry={() => void query.refetch()} />
      )}
      {query.data && query.isError && <Outdated since={query.dataUpdatedAt} now={now} />}
      {query.data && nodes.length === 0 && (
        <Notice title="No node is connected yet">
          <p>
            Start the agent on a computer with a GPU: <code className="font-mono text-sm">task agent</code>.
            Without one, <code className="font-mono text-sm">task sim</code> adds simulated nodes.
          </p>
        </Notice>
      )}
      {nodes.length > 0 && (
        <>
          <Summary totals={totalsOf(nodes)} />
          {!query.data?.complete && (
            <p className="text-warn">Only the first {nodes.length} nodes are shown.</p>
          )}
          {shown.length === 0 && (
            <Notice title="No GPU matches the filter" action={<Button onClick={clear}>Show all</Button>} />
          )}
          <ul className="border-line bg-panel rounded-md border empty:hidden">
            {shown.map(({ node, gpus }) => (
              <Rack
                key={node.id}
                node={node}
                gpus={gpus}
                since={Math.max(0, now - query.dataUpdatedAt) / 1000}
              />
            ))}
          </ul>
        </>
      )}
    </Page>
  );
}

function Summary({ totals }: { totals: Totals }) {
  const figures = [
    ["Capacity", totals.gpus.toLocaleString("en"), `GPUs, ${totals.healthy.toLocaleString("en")} healthy`],
    ["Allocated", totals.allocated.toLocaleString("en"), "reserved for jobs"],
    [
      "Utilized",
      totals.measured ? percent(totals.busy) : MISSING,
      totals.measured ? `mean of ${count(totals.measured, "GPU")} that report` : "no GPU reports it",
    ],
  ] as const;
  return (
    <dl className="border-line flex flex-wrap gap-x-10 gap-y-3 border-y py-3">
      {figures.map(([name, value, note]) => (
        <div key={name}>
          <dt className="text-soft text-sm">{name}</dt>
          <dd className="flex items-baseline gap-2">
            <span className="text-xl font-semibold tracking-tight">{value}</span>
            <span className="text-soft text-sm">{note}</span>
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** One computer with its GPUs in the order of their slots. */
function Rack({ node, gpus, since }: { node: Node; gpus: Gpu[]; since: number }) {
  const age = node.heartbeat_age_seconds === undefined ? undefined : node.heartbeat_age_seconds + since;
  const old = node.state === "LOST" || age === undefined || age > OLD;
  const models = [...new Set(gpus.map((gpu) => gpu.model))];
  return (
    <li className="border-line grid gap-x-4 gap-y-2 px-3 py-2.5 [contain-intrinsic-size:auto_5.5rem] [content-visibility:auto] not-last:border-b md:grid-cols-[13rem_1fr]">
      <div className="grid content-start justify-items-start gap-0.5">
        <div className="flex max-w-full flex-wrap items-center gap-x-3">
          <h2 className="min-w-0 font-semibold break-words">{node.hostname}</h2>
          <StateLabel state={node.state} />
        </div>
        {models.map((model) => (
          <p key={model} className="text-soft text-sm">
            {model}
          </p>
        ))}
        {node.simulated && <Simulated />}
        {node.cordoned && <p className="text-sm">Takes no new jobs</p>}
        {old && (
          <p className="text-sm font-medium">
            {age === undefined ? "Has never reported" : `Last values, ${duration(age)} old`}
          </p>
        )}
      </div>
      {gpus.length === 0 ? (
        <p className="text-soft">No GPU</p>
      ) : (
        <ul className="grid grid-cols-[repeat(auto-fill,minmax(13.5rem,1fr))] gap-y-3">
          {gpus.map((gpu) => (
            <Slot key={gpu.id} gpu={gpu} old={old} model={models.length > 1} />
          ))}
        </ul>
      )}
    </li>
  );
}

function Slot({ gpu, old, model }: { gpu: Gpu; old: boolean; model: boolean }) {
  const memory = gpu.memory_used_bytes;
  return (
    <li
      className={`border-line grid content-start gap-1 border-l px-3 ${old ? "text-soft [&_[data-bar]]:bg-edge" : ""}`}
    >
      <div className="flex items-center gap-2 text-sm">
        <h3 className="font-semibold">GPU {gpu.index}</h3>
        <span>{gpu.allocated ? "In use" : "Free"}</span>
        {gpu.simulated && <Simulated short />}
        <span className={`ml-auto ${gpu.temperature_c === undefined ? "text-soft text-xs" : ""}`}>
          {gpu.temperature_c === undefined ? "No temperature" : `${Math.round(gpu.temperature_c)} °C`}
        </span>
      </div>
      {model && <p className="text-soft text-xs">{gpu.model}</p>}
      <Meter label="Load" value={gpu.utilization_pct} text={percent(gpu.utilization_pct)} />
      <Meter
        label="Memory"
        value={memory === undefined ? undefined : (100 * memory) / (gpu.memory_total_bytes || 1)}
        text={bytesOf(memory, gpu.memory_total_bytes)}
      />
      {gpu.health !== "HEALTHY" && (
        <span className="text-sm">
          <StateLabel state={gpu.health} />
        </span>
      )}
    </li>
  );
}
