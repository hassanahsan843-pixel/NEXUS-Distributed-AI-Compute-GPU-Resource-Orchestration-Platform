import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, CircleCheck, Clock3, Info } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate, useSearchParams } from "react-router";
import type { Document } from "yaml";
import { ApiError } from "../api/problem";
import {
  changedByJob,
  checkQuery,
  jobQuery,
  nodesQuery,
  queuesQuery,
  submitJob,
  teamsQuery,
  type Schemas,
} from "../api/queries";
import { words } from "../format";
import { Area, Button, Check, Field, Pick } from "../ui/controls";
import { Problems } from "../ui/dialog";
import { useFilter } from "../ui/hooks";
import { may, useMe } from "../ui/me";
import { Back, Failure, Loading, Notice, Page } from "../ui/page";
import { TYPES } from "./jobs";
import { fieldsOf, numberOf, read, readList, START, textOfSpec, write, type Path } from "./spec";

type Report = Schemas["ValidationReport"];
const PAUSE = 500; // after the last key, before the server is asked

/** An empty specification, or a copy of an earlier job. */
export function NewJob() {
  const me = useMe();
  const [params] = useSearchParams();
  const from = params.get("from") ?? "";
  const earlier = useQuery({ ...jobQuery(from), enabled: Boolean(from), refetchInterval: false });
  const teams = useQuery(teamsQuery());
  const back = <Back to="/jobs" text="Jobs" />;
  const mine = (teams.data?.items ?? []).filter((team) => may(me, "job:create", team.id));
  const failed = teams.error ?? earlier.error;
  if (failed || !teams.data || (from && !earlier.data))
    return (
      <Page title="Submit a job" back={back}>
        {failed ? <Failure what={from ? "job" : "teams"} error={failed} /> : <Loading what="form" />}
      </Page>
    );
  if (mine.length === 0)
    return (
      <Page title="Submit a job" back={back}>
        <Notice title="You cannot submit jobs here">
          This needs the role ML Engineer or Team Manager in a team, or Organization Admin.
        </Notice>
      </Page>
    );
  const [only] = mine;
  const start = earlier.data
    ? textOfSpec(earlier.data.spec)
    : mine.length === 1 && only
      ? write(START, ["team_id"], only.id)
      : START;
  return <Editor key={from} start={start} teams={mine} copied={Boolean(from)} back={back} />;
}

function useSettled(text: string): string {
  const [settled, setSettled] = useState(text);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(text), PAUSE);
    return () => clearTimeout(timer);
  }, [text]);
  return settled;
}

function Editor({
  start,
  teams,
  copied,
  back,
}: {
  start: string;
  teams: Schemas["Team"][];
  copied: boolean;
  back: ReactNode;
}) {
  const [text, setText] = useState(start);
  const [view, setView] = useFilter("view", ["yaml"]);
  const [touched, setTouched] = useState<ReadonlySet<string>>(new Set());
  const [tried, setTried] = useState(copied);
  const [refusal, setRefusal] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false);
  const key = useRef({ text: "", value: "" });
  const settled = useSettled(text);
  const check = useQuery(checkQuery(settled));
  const client = useQueryClient();
  const navigate = useNavigate();
  const document = fieldsOf(text);

  const submit = async () => {
    setTried(true);
    setRefusal(null);
    setBusy(true);
    // The same text has the same key. So a second try after a lost answer cannot create a second job.
    if (key.current.text !== text) key.current = { text, value: crypto.randomUUID() };
    try {
      const job = await submitJob(text, key.current.value);
      client.setQueryData(jobQuery(job.id).queryKey, job);
      for (const queryKey of changedByJob()) void client.invalidateQueries({ queryKey });
      await navigate(`/jobs/${job.id}`);
    } catch (error) {
      setRefusal(error instanceof Error ? error : new Error("unknown"));
      setBusy(false);
    }
  };
  const change = (path: Path, value: unknown) => {
    const name = path.join(".");
    setText((old) => write(old, path, value));
    setTouched((old) => new Set([...old, name]));
    setRefusal(null);
  };
  /** An empty form is not full of errors: a field shows its problem after it was used, or after a try. */
  const problem = (name: string) =>
    tried || touched.has(name)
      ? check.data?.errors.find((x) => x.field === name || x.field.startsWith(`${name}.`))?.message
      : undefined;

  return (
    <Page title="Submit a job" back={back}>
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <form
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            if (!busy) void submit();
          }}
          className="border-line bg-panel grid gap-5 rounded-md border p-4"
        >
          <div role="group" aria-label="View" className="flex gap-2">
            {(["", "yaml"] as const).map((x) => (
              <Button key={x} aria-pressed={(view ?? "") === x} onClick={() => setView(x)}>
                {x ? "YAML" : "Form"}
              </Button>
            ))}
          </div>
          {view ? (
            <Area
              label="Specification"
              hint="All fields of a job, also those the form does not have."
              rows={26}
              value={text}
              onChange={(event) => {
                setText(event.target.value);
                setRefusal(null);
              }}
            />
          ) : document ? (
            <Form document={document} teams={teams} change={change} problem={problem} />
          ) : (
            <Notice
              title="The form cannot show this text"
              action={<Button onClick={() => setView("yaml")}>Back to the YAML</Button>}
            >
              Something in the YAML is not complete. Correct it there; nothing is lost.
            </Notice>
          )}
          {refusal && <Problems error={refusal} />}
          <div className="flex items-center gap-3">
            <Button type="submit" kind="primary" busy={busy}>
              {busy ? "Submitting…" : "Submit job"}
            </Button>
          </div>
        </form>
        <Verdict report={check.data} error={check.error} old={settled !== text || check.isFetching} />
      </div>
    </Page>
  );
}

type FormProps = {
  document: Document;
  teams: Schemas["Team"][];
  change: (path: Path, value: unknown) => void;
  problem: (name: string) => string | undefined;
};

function Form({ document, teams, change, problem }: FormProps) {
  const queues = useQuery(queuesQuery());
  const nodes = useQuery(nodesQuery());
  /** The inputs keep what was typed ("0." on the way to "0.5"); the text gets the value. */
  const typed = (label: string, name: string, more: { hint?: string; number?: boolean } = {}) => {
    const path = name.split(".");
    const { number, ...rest } = more;
    return (
      <Field
        label={label}
        defaultValue={read(document, path)}
        onChange={(event) =>
          change(path, number ? numberOf(event.target.value) : event.target.value.trim() || undefined)
        }
        error={problem(name)}
        {...(number && { inputMode: "decimal" as const })}
        {...rest}
      />
    );
  };
  const chosen = (
    label: string,
    name: string,
    options: readonly (readonly [string, string])[],
    more: { hint?: string; usual?: string } = {},
  ) => {
    const path = name.split(".");
    const found = read(document, path);
    const value = found === more.usual ? "" : found; // a copied job names also what is usual
    const known = options.some(([key]) => key === value);
    return (
      <Pick
        label={label}
        value={value}
        onChange={(event) => change(path, event.target.value || undefined)}
        options={known ? options : [...options, [value, value]]}
        error={problem(name)}
        {...(more.hint && { hint: more.hint })}
      />
    );
  };
  const team = read(document, ["team_id"]) || (teams.length === 1 ? teams[0]?.id : undefined);
  const models = [
    ...new Set((nodes.data?.items ?? []).flatMap((node) => node.gpus.map((gpu) => gpu.model))),
  ].sort();
  const wanted = readList(document, ["resources", "gpu_type"]);
  return (
    <>
      <Group title="Job">
        <Field
          label="Name"
          maxLength={120}
          defaultValue={read(document, ["name"])}
          onChange={(event) => change(["name"], event.target.value)}
          error={problem("name")}
        />
        {chosen(
          "Type",
          "type",
          TYPES.map((x) => [x, words(x)] as const),
        )}
        {chosen("Team", "team_id", [
          ...(teams.length > 1 || !read(document, ["team_id"])
            ? [["", teams.length > 1 ? "Choose a team" : (teams[0]?.name ?? "")] as const]
            : []),
          ...teams.map((x) => [x.id, x.name] as const),
        ])}
        {chosen(
          "Queue",
          "queue",
          [
            ["", "Default queue of the team"],
            ...(queues.data?.items ?? [])
              .filter((x) => x.name !== "default" && (!x.team_id || x.team_id === team))
              .map((x) => [x.name, x.name] as const),
          ],
          { usual: "default" },
        )}
        {chosen(
          "Priority",
          "scheduling.priority",
          [["", "Normal"], ...(["LOW", "HIGH", "CRITICAL"] as const).map((x) => [x, words(x)] as const)],
          { usual: "NORMAL" },
        )}
      </Group>
      <Group title="Program">
        {typed("Image", "execution.image", {
          hint: "With its version, for example registry.example/vision/train:1.4",
        })}
        {chosen(
          "Framework",
          "execution.framework",
          [
            ["pytorch", "PyTorch"],
            ["", "None"],
          ],
          { usual: "none" },
        )}
        <div className="sm:col-span-2">
          <Area
            label="Command"
            rows={4}
            defaultValue={readList(document, ["execution", "command"]).join("\n")}
            onChange={(event) => {
              const lines = event.target.value.split("\n").filter((x) => x.trim());
              change(["execution", "command"], lines);
            }}
            hint="One part on each line: the program first, then its arguments. No shell reads it, so quotes are not needed."
            error={problem("execution.command")}
          />
        </div>
        {typed("Time limit in seconds", "execution.timeout_seconds", {
          number: true,
          hint: "The job is stopped after it. Empty: 86400, one day",
        })}
      </Group>
      <Group title="Resources of each node">
        {typed("CPU cores", "resources.cpu", { number: true })}
        {typed("Memory", "resources.memory", { hint: "With Mi, Gi or Ti, for example 32Gi" })}
        {typed("GPUs", "resources.gpu", { number: true })}
        {typed("Least memory of a GPU", "resources.gpu_memory", { hint: "For example 16Gi. Empty: any" })}
        <Pick
          label="GPU model"
          value={wanted.join("\n")}
          onChange={(event) => {
            const { value } = event.target;
            change(["resources", "gpu_type"], value ? value.split("\n") : undefined);
          }}
          options={[
            ["", "Any"],
            ...[...new Set([...models, wanted.join("\n")])]
              .filter(Boolean)
              .map((x) => [x, x.split("\n").join(" or ")] as const),
          ]}
          error={problem("resources.gpu_type")}
        />
      </Group>
      <Group title="Distribution and recovery">
        {typed("Nodes", "distributed.nodes", { number: true, hint: "Empty: 1" })}
        {chosen(
          "Strategy",
          "distributed.strategy",
          [
            ["", "Single process"],
            ["DDP", "DDP"],
            ["FSDP", "FSDP"],
            ["MODEL_PARALLEL", "Model parallel"],
            ["PIPELINE", "Pipeline"],
          ],
          { usual: "SINGLE", hint: "DDP and FSDP start one process for each GPU" },
        )}
        {typed("Repetitions after a failure", "recovery.retries", { number: true, hint: "Empty: none" })}
        <div className="self-center">
          <Check
            label="The program writes checkpoints"
            checked={read(document, ["recovery", "checkpointing"]) === "true"}
            onChange={(event) => change(["recovery", "checkpointing"], event.target.checked || undefined)}
          />
        </div>
      </Group>
    </>
  );
}

const Group = ({ title, children }: { title: string; children: ReactNode }) => (
  <fieldset className="border-line grid gap-x-5 gap-y-3 border-t pt-3 sm:grid-cols-2">
    <legend className="pr-3 font-semibold">{title}</legend>
    {children}
  </fieldset>
);

const FIT = {
  NOW: [CircleCheck, "text-good", "Fits now", "There is a free place for it."],
  LATER: [Clock3, "text-warn", "Fits later", "It has to wait until nodes or GPUs become free or come back."],
  NEVER: [CircleAlert, "text-bad", "Never fits", "No node could run it, even without other jobs."],
} as const;

/** What the server says about the text. */
function Verdict({ report, error, old }: { report?: Report | undefined; error: Error | null; old: boolean }) {
  // Whether it fits is known only for a specification without other mistakes.
  const judged = report && (report.valid || report.errors.some((x) => x.code === "UNSATISFIABLE"));
  const [Icon, colour, title, text] = FIT[report?.fit ?? "NEVER"];
  const unreadable = error instanceof ApiError && error.status === 400;
  return (
    <aside
      aria-label="Check"
      className="border-line bg-panel grid gap-3 rounded-md border p-4 lg:sticky lg:top-5"
    >
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="font-semibold">Check by the server</h2>
        {old && report && <span className="text-soft text-sm">Checking…</span>}
      </div>
      <div role="status" className="grid gap-3">
        {!report && !error && <p className="text-soft">Checking…</p>}
        {error && (
          <p>{unreadable ? `${error.detail ?? error.message}.` : "The check does not work at the moment."}</p>
        )}
        {!error && judged && (
          <div>
            <p className={`flex items-center gap-1.5 font-medium ${colour}`}>
              <Icon aria-hidden size={15} />
              {title}
            </p>
            <p className="text-soft text-sm">{text}</p>
          </div>
        )}
        {!error && report && report.errors.length > 0 && (
          <List title="Still to correct" items={report.errors} icon={<CircleAlert aria-hidden size={15} />} />
        )}
        {!error && report && report.warnings.length > 0 && (
          <List
            title="Allowed, but look again"
            items={report.warnings}
            icon={<Info aria-hidden size={15} />}
          />
        )}
      </div>
    </aside>
  );
}

const List = ({ title, items, icon }: { title: string; items: Report["errors"]; icon: ReactNode }) => (
  <div className="grid gap-1">
    <h3 className="flex items-center gap-1.5 font-medium">
      {icon}
      {title}
    </h3>
    <ul className="grid gap-1 text-sm">
      {items.map((x) => (
        <li key={`${x.field} ${x.message}`} className="break-words">
          <code className="font-mono">{x.field}</code>: {x.message}
        </li>
      ))}
    </ul>
  </div>
);
