/** A measured share in one line. Without a value there is no bar, only a dashed outline: unknown is not zero. */
export function Meter({ label, value, text }: { label: string; value: number | undefined; text: string }) {
  const known = value !== undefined;
  return (
    <div className="grid grid-cols-[3.25rem_minmax(2rem,1fr)_minmax(5.5rem,auto)] items-center gap-2 text-xs">
      <span className="text-soft">{label}</span>
      <div
        aria-hidden
        className={`h-1.5 overflow-hidden rounded-sm ${known ? "bg-sunken" : "border-edge border border-dashed"}`}
      >
        {known && (
          <div
            data-bar
            className="bg-ink h-full transition-[width] duration-500"
            style={{ width: `${Math.min(100, Math.max(0, value))}%` }}
          />
        )}
      </div>
      <span className={`text-right ${known ? "" : "text-soft"}`}>{text}</span>
    </div>
  );
}
