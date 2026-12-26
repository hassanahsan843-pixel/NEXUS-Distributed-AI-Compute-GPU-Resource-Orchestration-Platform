import { useId, useLayoutEffect, useRef, useState, type ReactNode, type SubmitEvent } from "react";
import { ApiError, explain } from "../api/problem";
import { Alert, Button } from "./controls";

/** The browser's own dialog: it holds the focus, closes with Escape and gives the focus back. */
export function Dialog({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  // Not useEffect: it ends after the dialog left the page, and then the browser gives no focus back.
  useLayoutEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => {
      dialog?.close();
      // The button that opened it can be gone, for example with a removed row.
      if (document.activeElement === document.body) document.querySelector("main")?.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      className="bg-panel text-ink border-line m-auto w-[min(30rem,calc(100vw-2rem))] rounded-md border p-5 backdrop:bg-[#0009]"
    >
      <div className="grid gap-4">
        <h2 id={id} className="text-lg font-semibold">
          {title}
        </h2>
        {children}
      </div>
    </dialog>
  );
}

/** All that the server objects to, each with its field. */
export function Problems({ error }: { error: Error }) {
  const fields = error instanceof ApiError ? error.fields : undefined;
  return (
    <Alert>
      <p>{explain(error)}</p>
      {fields && fields.length > 0 && (
        <ul className="mt-1 list-inside list-disc">
          {fields.map((x) => (
            <li key={`${x.field} ${x.message}`}>
              <span className="font-medium">{x.field}:</span> {x.message}
            </li>
          ))}
        </ul>
      )}
    </Alert>
  );
}

/** Asks for something and sends it. It closes after success, and stays with the reason after a refusal. */
export function FormDialog({
  title,
  action,
  send,
  onClose,
  stay = false,
  children,
}: {
  title: string;
  action: string;
  send: (form: FormData) => Promise<unknown>;
  onClose: () => void;
  stay?: boolean; // the caller shows something else afterwards
  children: ReactNode;
}) {
  const [error, setError] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await send(new FormData(event.currentTarget));
      if (!stay) onClose();
    } catch (problem) {
      setError(problem instanceof Error ? problem : new Error("unknown"));
      setBusy(false);
    }
  };
  return (
    <Dialog title={title} onClose={onClose}>
      <form onSubmit={(event) => void submit(event)} className="grid gap-4">
        {children}
        {error && <Problems error={error} />}
        <div className="flex justify-end gap-3">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" kind="primary" busy={busy}>
            {action}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** Something the server tells only once. */
export function Once({
  title,
  value,
  children,
  onClose,
}: {
  title: string;
  value: string;
  children: ReactNode;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState("");
  const copy = () => {
    navigator.clipboard
      .writeText(value)
      .then(() => setCopied("Copied"))
      .catch(() => setCopied("Copying is not allowed here. Select the text and copy it."));
  };
  return (
    <Dialog title={title} onClose={onClose}>
      <div className="grid gap-2">{children}</div>
      <p className="font-medium">It is shown only now. Nobody can look it up later.</p>
      <code className="bg-sunken rounded-sm p-3 font-mono text-sm break-all select-all">{value}</code>
      <div className="flex items-center justify-end gap-3">
        <span role="status" className="text-soft mr-auto text-sm">
          {copied}
        </span>
        <Button onClick={copy}>Copy</Button>
        <Button kind="primary" onClick={onClose}>
          Done
        </Button>
      </div>
    </Dialog>
  );
}
