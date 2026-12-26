import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

/** The time, for ages on the screen. */
export function useNow(every = 5_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), every);
    return () => clearInterval(timer);
  }, [every]);
  return now;
}

/** A filter lives in the address, so a view can be shared. A value that is not known counts as none. */
export function useFilter<T extends string>(name: string, known?: readonly T[]) {
  const [params, setParams] = useSearchParams();
  const found = params.get(name) as T | null;
  const value = found && (!known || known.includes(found)) ? found : undefined;
  const change = (next: string) =>
    setParams(
      (old) => {
        const changed = new URLSearchParams(old);
        if (next) changed.set(name, next);
        else changed.delete(name);
        return changed;
      },
      { replace: true },
    );
  return [value, change] as const;
}

/** All at once: of several changes in one moment, the router keeps only the last. */
export function useClearFilters(): () => void {
  const [, setParams] = useSearchParams();
  return () => setParams({}, { replace: true });
}
