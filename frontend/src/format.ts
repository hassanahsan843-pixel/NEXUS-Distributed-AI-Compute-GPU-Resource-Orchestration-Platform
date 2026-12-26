/** Values for people. A missing value is never shown as zero. */
export const MISSING = "Not available";

const UNITS = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];

function unitOf(value: number): [factor: number, unit: string] {
  const step = value < 1 ? 0 : Math.min(Math.floor(Math.log2(value) / 10), UNITS.length - 1);
  return [1024 ** step, UNITS[step] ?? ""];
}

export function bytes(value: number | undefined): string {
  if (value === undefined) return MISSING;
  const [factor, unit] = unitOf(value);
  return `${rounded(value / factor)} ${unit}`;
}

/** Two sizes in the unit of the second one: 3.2 / 24 GiB. */
export function bytesOf(used: number | undefined, total: number): string {
  if (used === undefined) return MISSING;
  const [factor, unit] = unitOf(total);
  return `${rounded(used / factor)} / ${rounded(total / factor)} ${unit}`;
}

export function rounded(value: number): string {
  return value >= 100 || Number.isInteger(value) ? value.toFixed(0) : value.toFixed(1).replace(/\.0$/, "");
}

/** Never rounds up to 100 or down to 0. */
export function percent(value: number | undefined): string {
  if (value === undefined) return MISSING;
  const whole = value > 0 && value < 1 ? 1 : value > 99 && value < 100 ? 99 : Math.round(value);
  return `${whole}%`;
}

const STEPS = [
  [86_400, "d"],
  [3_600, "h"],
  [60, "min"],
] as const;

export function duration(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  for (const [size, unit] of STEPS) if (whole >= size) return `${Math.floor(whole / size)} ${unit}`;
  return `${whole} s`;
}

export const ago = (time: string, now: number) => `${duration((now - Date.parse(time)) / 1000)} ago`;

/** DISTRIBUTED_TRAINING -> Distributed training */
export function words(name: string): string {
  const text = name.replaceAll("_", " ").toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export const count = (value: number, one: string, many = `${one}s`) =>
  `${value.toLocaleString("en")} ${value === 1 ? one : many}`;
