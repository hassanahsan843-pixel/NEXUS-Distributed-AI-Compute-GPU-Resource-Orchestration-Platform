import type {
  ButtonHTMLAttributes,
  InputHTMLAttributes,
  ReactNode,
  SelectHTMLAttributes,
  TextareaHTMLAttributes,
} from "react";
import { useId } from "react";
import { Link } from "react-router";

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { kind?: "primary" | "plain"; busy?: boolean };

const SHAPE =
  "inline-flex h-8 items-center justify-center gap-2 rounded-sm px-3 font-medium whitespace-nowrap aria-disabled:opacity-60";
const LOOK = {
  primary: "bg-accent text-on-accent hover:bg-accent-strong",
  plain:
    "border border-edge bg-panel text-ink hover:bg-sunken aria-pressed:bg-sunken aria-pressed:border-ink",
};

export function ButtonLink({
  to,
  kind = "plain",
  children,
}: {
  to: string;
  kind?: "primary" | "plain";
  children: ReactNode;
}) {
  return (
    <Link to={to} className={`${SHAPE} ${LOOK[kind]}`}>
      {children}
    </Link>
  );
}

/** While it is busy it keeps its size and its focus, and does nothing. */
export function Button({ kind = "plain", busy = false, children, onClick, ...rest }: ButtonProps) {
  return (
    <button
      type="button"
      {...rest}
      aria-disabled={busy || undefined}
      onClick={(event) => (busy ? event.preventDefault() : onClick?.(event))}
      className={`${SHAPE} ${LOOK[kind]}`}
    >
      {children}
    </button>
  );
}

type FieldProps = Omit<InputHTMLAttributes<HTMLInputElement>, "id"> & {
  label: string;
  hint?: string;
  error?: string | undefined;
};

export function Field({ label, hint, error, ...input }: FieldProps) {
  const id = useId();
  const described = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ");
  return (
    <div className="grid content-start gap-1">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      <input
        {...input}
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={described || undefined}
        className="border-edge bg-panel aria-invalid:border-bad h-9 rounded-sm border px-2.5"
      />
      {hint && (
        <p id={`${id}-hint`} className="text-soft text-sm">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="text-bad text-sm">
          {error}
        </p>
      )}
    </div>
  );
}

type AreaProps = Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "id"> & {
  label: string;
  hint?: string;
  error?: string | undefined;
  hideLabel?: boolean;
};

/** Text of several lines, as a program sees it. */
export function Area({ label, hint, error, hideLabel = false, ...input }: AreaProps) {
  const id = useId();
  const described = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ");
  return (
    <div className="grid content-start gap-1">
      <label htmlFor={id} className={hideLabel ? "sr-only" : "font-medium"}>
        {label}
      </label>
      <textarea
        spellCheck={false}
        autoCapitalize="off"
        {...input}
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={described || undefined}
        className="border-edge bg-panel aria-invalid:border-bad rounded-sm border px-2.5 py-2 font-mono text-sm"
      />
      {hint && (
        <p id={`${id}-hint`} className="text-soft text-sm">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="text-bad text-sm">
          {error}
        </p>
      )}
    </div>
  );
}

type PickProps = Omit<SelectHTMLAttributes<HTMLSelectElement>, "id"> & {
  label: string;
  options: readonly (readonly [value: string, text: string])[];
  hint?: string;
  error?: string | undefined;
};

/** A choice in a form, with the label above it. Filters use Select. */
export function Pick({ label, options, hint, error, ...input }: PickProps) {
  const id = useId();
  const described = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ");
  return (
    <div className="grid content-start gap-1">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      <select
        {...input}
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={described || undefined}
        className="border-edge bg-panel aria-invalid:border-bad h-9 min-w-0 rounded-sm border px-2"
      >
        {options.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
      {hint && (
        <p id={`${id}-hint`} className="text-soft text-sm">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="text-bad text-sm">
          {error}
        </p>
      )}
    </div>
  );
}

export function Check({
  label,
  ...input
}: Omit<InputHTMLAttributes<HTMLInputElement>, "type"> & { label: string }) {
  return (
    <label className="flex items-start gap-2">
      <input {...input} type="checkbox" className="accent-accent mt-1" />
      {label}
    </label>
  );
}

type SelectProps = {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly (readonly [value: string, text: string])[];
  hideLabel?: boolean;
};

export function Select({ label, value, onChange, options, hideLabel = false }: SelectProps) {
  const id = useId();
  return (
    <div className="flex min-w-0 items-center gap-2">
      <label htmlFor={id} className={hideLabel ? "sr-only" : "text-soft text-sm"}>
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="border-edge bg-panel h-8 min-w-0 flex-auto rounded-sm border px-2 text-ellipsis"
      >
        {options.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
    </div>
  );
}

export function Alert({ children }: { children: ReactNode }) {
  return (
    <div role="alert" className="border-bad bg-panel rounded-sm border border-l-4 px-3 py-2">
      {children}
    </div>
  );
}
