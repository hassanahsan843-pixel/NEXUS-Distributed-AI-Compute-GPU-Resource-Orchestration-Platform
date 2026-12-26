import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router";
import { nodeQuery, poolsQuery, type Node } from "../api/queries";
import { bytes, bytesOf, MISSING, percent, rounded } from "../format";
import { useNow } from "../ui/hooks";
import { Back, Failure, Loading, Outdated, Page } from "../ui/page";
import { Simulated, StateLabel } from "../ui/state";
import { Facts, Section, Table } from "../ui/table";
import { ageOf } from "./nodes";

export function NodeDetail() {
  const { id = "" } = useParams();
  const query = useQuery(nodeQuery(id));
  const pools = useQuery(poolsQuery());
  const now = useNow();
  const node = query.data;
  if (!node)
    return (
      <Page title="Node" back={<Back to="/nodes" text="Nodes" />}>
        {query.isPending ? (
          <Loading what="node" />
        ) : (
          <Failure what="node" error={query.error} retry={() => void query.refetch()} />
        )}
      </Page>
    );
  const old = node.state === "LOST";
  return (
    <Page
      title={node.hostname}
      back={<Back to="/nodes" text="Nodes" />}
      summary={
        <span className="flex flex-wrap items-center gap-3">
          <StateLabel state={node.state} />
          {node.simulated && <Simulated />}
          {node.cordoned && <span>Takes no new jobs</span>}
          <span>Last heartbeat: {ageOf(node, now - query.dataUpdatedAt)}</span>
        </span>
      }
    >
      {query.isError && <Outdated since={query.dataUpdatedAt} now={now} />}
      {old && (
        <p className="font-medium">
          This node does not answer. The values are the last ones it sent, and may be wrong by now.
        </p>
      )}
      <Facts
        items={[
          ["CPU", <Cores key="cpu" of={node.cpu_millis} />],
          ["Memory", <Memory key="memory" of={node.memory_bytes} />],
          ["Memory available now", bytes(node.memory_bytes.available)],
          ["Free disk", bytes(node.disk_free_bytes)],
          ["Node pool", pools.data?.items.find((x) => x.id === node.pool_id)?.name ?? ""],
          ["Agent", node.agent_version ?? MISSING],
          ["Labels", labelsOf(node)],
        ]}
      />
      <Section title="GPUs">
        {node.gpus.length === 0 ? (
          <p className="text-soft">This node has no GPU.</p>
        ) : (
          <Table
            label="GPUs"
            wide="min-w-[56rem]"
            columns={[
              "GPU",
              "Health",
              "Use",
              { text: "Load", end: true },
              { text: "Memory", end: true },
              { text: "Temperature", end: true },
              { text: "Power", end: true },
              "UUID",
            ]}
          >
            {node.gpus.map((gpu) => (
              <tr key={gpu.id} className={old ? "text-soft" : undefined}>
                <th scope="row">
                  {gpu.index}: {gpu.model}{" "}
                  {gpu.simulated && (
                    <span className="ml-1">
                      <Simulated short />
                    </span>
                  )}
                </th>
                <td>
                  <StateLabel state={gpu.health} />
                </td>
                <td>{gpu.allocated ? "In use" : "Free"}</td>
                <td className="text-right">{percent(gpu.utilization_pct)}</td>
                <td className="text-right whitespace-nowrap">
                  {bytesOf(gpu.memory_used_bytes, gpu.memory_total_bytes)}
                </td>
                <td className="text-right">
                  {gpu.temperature_c === undefined ? MISSING : `${Math.round(gpu.temperature_c)} °C`}
                </td>
                <td className="text-right">
                  {gpu.power_watts === undefined ? MISSING : `${Math.round(gpu.power_watts)} W`}
                </td>
                <td className="max-w-56 font-mono text-xs break-all">{gpu.uuid}</td>
              </tr>
            ))}
          </Table>
        )}
      </Section>
      <Section title="Network">
        {node.network.length === 0 ? (
          <p className="text-soft">The agent reported no network interface.</p>
        ) : (
          <Table
            label="Network"
            wide="min-w-[30rem]"
            columns={["Interface", "Address", { text: "Speed", end: true }, "RDMA"]}
          >
            {node.network.map((x) => (
              <tr key={String(x.name)}>
                <th scope="row">{String(x.name)}</th>
                <td>{typeof x.address === "string" && x.address ? x.address : MISSING}</td>
                <td className="text-right">
                  {typeof x.speed_mbps === "number" ? `${rounded(x.speed_mbps / 1000)} Gbit/s` : MISSING}
                </td>
                <td>{x.rdma ? "Yes" : "No"}</td>
              </tr>
            ))}
          </Table>
        )}
      </Section>
    </Page>
  );
}

const labelsOf = (node: Node) =>
  Object.entries(node.labels)
    .map(([name, value]) => `${name}=${String(value)}`)
    .join(", ") || "None";

const Cores = ({ of }: { of: Node["cpu_millis"] }) => (
  <Parts
    total={`${rounded(of.total / 1000)} cores`}
    usable={rounded(of.allocatable / 1000)}
    reserved={rounded(of.allocated / 1000)}
  />
);
const Memory = ({ of }: { of: Node["memory_bytes"] }) => (
  <Parts total={bytes(of.total)} usable={bytes(of.allocatable)} reserved={bytes(of.allocated)} />
);
const Parts = ({ total, usable, reserved }: { total: string; usable: string; reserved: string }) => (
  <>
    {total}
    <span className="text-soft block text-sm">
      {usable} for jobs, {reserved} reserved
    </span>
  </>
);
