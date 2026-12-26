import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, dataOf } from "../api/client";
import { nodesQuery, poolsQuery, type Node, type Schemas } from "../api/queries";
import { bytes, count, duration, rounded } from "../format";
import { Button, Field, Pick, Select } from "../ui/controls";
import { FormDialog, Once } from "../ui/dialog";
import { useClearFilters, useFilter, useNow } from "../ui/hooks";
import { useMe } from "../ui/me";
import { Failure, Loading, Notice, Outdated, Page } from "../ui/page";
import { NODE_STATES, Simulated, StateLabel } from "../ui/state";
import { Table } from "../ui/table";
import { textOf } from "./login";

const KINDS = ["real", "simulated"] as const;

/** "4 × A100, 1 × T4" */
export function hardwareOf(node: Node): string {
  const models = new Map<string, number>();
  for (const gpu of node.gpus) models.set(gpu.model, (models.get(gpu.model) ?? 0) + 1);
  return [...models].map(([model, number]) => `${number} × ${model}`).join(", ") || "No GPU";
}

export const ill = (node: Node) => node.gpus.filter((gpu) => gpu.health !== "HEALTHY").length;

/** The age goes on between two answers of the server. */
export function ageOf(node: Node, since: number): string {
  if (node.heartbeat_age_seconds === undefined) return "Never";
  return `${duration(node.heartbeat_age_seconds + Math.max(0, since) / 1000)} ago`;
}

export function Nodes() {
  const me = useMe();
  const query = useQuery(nodesQuery());
  const pools = useQuery(poolsQuery());
  const now = useNow();
  const clear = useClearFilters();
  const [state, setState] = useFilter("state", NODE_STATES);
  const [kind, setKind] = useFilter("kind", KINDS);
  const [joining, setJoining] = useState(false);
  const nodes = query.data?.items ?? [];
  const shown = nodes.filter(
    (node) => (!state || node.state === state) && (!kind || node.simulated === (kind === "simulated")),
  );
  return (
    <Page
      title="Nodes"
      summary={nodes.length > 0 && count(nodes.length, "node")}
      tools={
        <>
          <Select
            label="State"
            value={state ?? ""}
            onChange={setState}
            options={[["", "All"], ...NODE_STATES.map((x) => [x, stateText(x)] as const)]}
          />
          <Select
            label="Hardware"
            value={kind ?? ""}
            onChange={setKind}
            options={[
              ["", "All"],
              ["real", "Real"],
              ["simulated", "Simulated"],
            ]}
          />
          {me.permissions.includes("node:manage") && (
            <Button kind="primary" onClick={() => setJoining(true)}>
              Connect a node
            </Button>
          )}
        </>
      }
    >
      {query.isPending && <Loading what="nodes" />}
      {query.isError && !query.data && (
        <Failure what="nodes" error={query.error} retry={() => void query.refetch()} />
      )}
      {query.data && query.isError && <Outdated since={query.dataUpdatedAt} now={now} />}
      {query.data && !query.data.complete && (
        <p className="text-warn">Only the first {nodes.length} nodes are shown.</p>
      )}
      {query.data && nodes.length === 0 && (
        <Notice title="No node is connected yet">
          An administrator of the platform connects computers with the agent.
        </Notice>
      )}
      {nodes.length > 0 && shown.length === 0 && (
        <Notice title="No node matches the filter" action={<Button onClick={clear}>Show all</Button>} />
      )}
      {shown.length > 0 && (
        <Table
          label="Nodes"
          wide="min-w-[60rem]"
          columns={[
            "Node",
            "State",
            "Last heartbeat",
            "GPUs",
            "Pool",
            { text: "CPU cores", end: true },
            { text: "Memory", end: true },
          ]}
        >
          {shown.map((node) => (
            <tr key={node.id}>
              <th scope="row">
                <Link to={`/nodes/${node.id}`} className="hover:underline">
                  {node.hostname}
                </Link>{" "}
                {node.simulated && (
                  <span className="ml-1">
                    <Simulated />
                  </span>
                )}
              </th>
              <td>
                <StateLabel state={node.state} />
                {node.cordoned && <span className="block text-sm">Takes no new jobs</span>}
              </td>
              <td className="whitespace-nowrap">{ageOf(node, now - query.dataUpdatedAt)}</td>
              <td>
                {hardwareOf(node)}
                {ill(node) > 0 && (
                  <span className="text-warn block text-sm font-medium">{ill(node)} not healthy</span>
                )}
              </td>
              <td>{pools.data?.items.find((x) => x.id === node.pool_id)?.name ?? ""}</td>
              <td className="text-right">{rounded(node.cpu_millis.total / 1000)}</td>
              <td className="text-right whitespace-nowrap">{bytes(node.memory_bytes.total)}</td>
            </tr>
          ))}
        </Table>
      )}
      {joining && <Join pools={pools.data?.items ?? []} onClose={() => setJoining(false)} />}
    </Page>
  );
}

const stateText = (state: Node["state"]) => state.charAt(0) + state.slice(1).toLowerCase();

/** A token that lets one agent register, once and within an hour. */
function Join({ pools, onClose }: { pools: Schemas["NodePool"][]; onClose: () => void }) {
  const client = useQueryClient();
  const [pool, setPool] = useState(pools[0]?.id ?? "");
  const [token, setToken] = useState<string | null>(null);
  const send = async (form: FormData) => {
    let pool_id = pool;
    if (!pool_id) {
      const provider = textOf(form, "provider") as Schemas["NodePoolCreate"]["provider"];
      const made = await dataOf(api.POST("/node-pools", { body: { name: textOf(form, "name"), provider } }));
      pool_id = made.id;
      setPool(pool_id); // if the token fails now, a repetition does not create the pool again
      await client.invalidateQueries({ queryKey: poolsQuery().queryKey });
    }
    const path = { pool_id };
    setToken((await dataOf(api.POST("/node-pools/{pool_id}/bootstrap-tokens", { params: { path } }))).token);
  };
  if (token)
    return (
      <Once title="Token for one node" value={token} onClose={onClose}>
        <p>
          Give it to the agent on the new computer as{" "}
          <code className="font-mono text-sm">NEXUS_AGENT_BOOTSTRAP_TOKEN</code>. It registers one node and is
          valid for one hour.
        </p>
      </Once>
    );
  return (
    <FormDialog title="Connect a node" action="Create token" send={send} onClose={onClose} stay>
      <Pick
        label="Node pool"
        value={pool}
        onChange={(event) => setPool(event.target.value)}
        options={[...pools.map((x) => [x.id, x.name] as const), ["", "New pool…"]]}
      />
      {!pool && (
        <>
          <Field label="Name of the pool" name="name" required minLength={2} maxLength={80} />
          <Pick
            label="Kind of nodes"
            name="provider"
            options={[
              ["MANUAL", "Real computers"],
              ["SIMULATED", "Simulated nodes"],
            ]}
          />
        </>
      )}
    </FormDialog>
  );
}
