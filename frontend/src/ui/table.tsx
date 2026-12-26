import type { ReactNode } from "react";

type Column = string | { text: string; end?: boolean; hidden?: boolean };

/** Rows are plain <tr>. The table can be wider than the window; with the focus it scrolls by keyboard. */
export function Table({
  label,
  columns,
  wide = "min-w-[46rem]",
  children,
}: {
  label: string;
  columns: readonly Column[];
  wide?: string;
  children: ReactNode;
}) {
  return (
    <div
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      className="border-line bg-panel overflow-x-auto rounded-md border"
      role="region"
      aria-label={label}
    >
      <table className={`w-full border-collapse text-left ${wide}`}>
        <thead className="text-soft text-sm">
          <tr className="[&>*]:border-line [&>*]:border-b [&>*]:px-3 [&>*]:py-2 [&>*]:font-medium">
            {columns.map((column) => {
              const { text, end, hidden } =
                typeof column === "string" ? { text: column, end: false, hidden: false } : column;
              return (
                <th key={text} scope="col" className={end ? "text-right" : undefined}>
                  {hidden ? <span className="sr-only">{text}</span> : text}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody className="[&_button]:h-6 [&_button]:px-2 [&_button]:text-sm [&>tr:not(:last-child)>*]:border-line [&_td]:px-3 [&_td]:py-1.5 [&_td]:align-top [&_th]:px-3 [&_th]:py-1.5 [&_th]:align-top [&_th]:font-medium [&>tr:not(:last-child)>*]:border-b">
          {children}
        </tbody>
      </table>
    </div>
  );
}

/** Names and values of one thing. */
export function Facts({ items }: { items: readonly (readonly [name: string, value: ReactNode])[] }) {
  return (
    <dl className="border-line bg-panel grid gap-x-8 gap-y-3 rounded-md border px-4 py-3 sm:grid-cols-2 xl:grid-cols-4">
      {items.map(([name, value]) => (
        <div key={name} className="min-w-0">
          <dt className="text-soft text-sm">{name}</dt>
          <dd className="break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Section({
  title,
  note,
  action,
  children,
}: {
  title: string;
  note?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="grid content-start gap-2">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="font-semibold">{title}</h2>
          {note && <p className="text-soft max-w-prose text-sm">{note}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
