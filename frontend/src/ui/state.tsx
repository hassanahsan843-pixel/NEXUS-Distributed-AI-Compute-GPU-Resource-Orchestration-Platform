import {
  Ban,
  CircleCheck,
  CircleDashed,
  CirclePause,
  CirclePlay,
  CircleX,
  Clock3,
  FlaskConical,
  LifeBuoy,
  type LucideIcon,
  Loader,
  RotateCcw,
  SearchCheck,
  TriangleAlert,
  Unplug,
} from "lucide-react";
import type { Schemas } from "../api/queries";
import { words } from "../format";

export type State = Schemas["JobState"] | Schemas["NodeState"] | Schemas["Gpu"]["health"];
type Look = [icon: LucideIcon, colour: string];

export const NODE_STATES = [
  "READY",
  "REGISTERING",
  "SUSPECT",
  "DRAINING",
  "LOST",
] as const satisfies readonly Schemas["NodeState"][];

const GOOD = "text-good";
const ACTIVE = "text-active";
const WARN = "text-warn";
const BAD = "text-bad";
const IDLE = "text-idle";

/** Every state has an icon and a word. Colour alone never tells it. */
const LOOKS: Record<State, Look> = {
  SUBMITTED: [CircleDashed, IDLE],
  VALIDATING: [SearchCheck, ACTIVE],
  QUEUED: [Clock3, IDLE],
  SCHEDULED: [Clock3, ACTIVE],
  ALLOCATING: [Loader, ACTIVE],
  RUNNING: [CirclePlay, ACTIVE],
  COMPLETED: [CircleCheck, GOOD],
  FAILED: [CircleX, BAD],
  CANCELLED: [Ban, IDLE],
  RETRYING: [RotateCcw, WARN],
  SUSPENDED: [CirclePause, IDLE],
  RECOVERING: [LifeBuoy, WARN],
  REGISTERING: [CircleDashed, ACTIVE],
  READY: [CircleCheck, GOOD],
  SUSPECT: [TriangleAlert, WARN],
  LOST: [Unplug, BAD],
  DRAINING: [CirclePause, WARN],
  REMOVED: [Ban, IDLE],
  HEALTHY: [CircleCheck, GOOD],
  DEGRADED: [TriangleAlert, WARN],
  UNHEALTHY: [CircleX, BAD],
  MISSING: [Unplug, BAD],
};

export function StateLabel({ state }: { state: State }) {
  const [Icon, colour] = LOOKS[state];
  return (
    <span className={`inline-flex items-center gap-1.5 font-medium whitespace-nowrap ${colour}`}>
      <Icon aria-hidden size={15} strokeWidth={2.2} className="flex-none" />
      {words(state)}
    </span>
  );
}

/** FR-UI-10: nothing simulated is shown without this mark. */
export function Simulated({ short = false }: { short?: boolean }) {
  return (
    <span className="border-edge text-soft inline-flex items-center gap-1 rounded-sm border border-dashed px-1 text-xs whitespace-nowrap">
      {!short && <FlaskConical aria-hidden size={11} />}
      {short ? (
        <abbr title="Simulated" className="no-underline">
          Sim
        </abbr>
      ) : (
        "Simulated"
      )}
    </span>
  );
}
