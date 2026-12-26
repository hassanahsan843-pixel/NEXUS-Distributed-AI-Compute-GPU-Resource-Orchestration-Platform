import { percent, count, MISSING } from "../format";

export type Totals = { gpus: number; healthy: number; allocated: number; measured: number; busy: number };

/** Capacity, allocated and utilized are always three separate values. */
export function Figures({ totals, healthy = "healthy" }: { totals: Totals; healthy?: string }) {
  const figures = [
    ["Capacity", totals.gpus.toLocaleString("en"), `GPUs, ${totals.healthy.toLocaleString("en")} ${healthy}`],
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
