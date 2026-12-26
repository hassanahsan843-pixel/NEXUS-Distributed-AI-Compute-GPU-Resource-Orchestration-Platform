import { useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { api, dataOf } from "../api/client";
import { ApiError } from "../api/problem";
import { meQuery } from "../api/queries";
import { session } from "../api/session";
import { Alert, Button, Field } from "../ui/controls";
import { Entrance, textOf } from "./login";

const LEAST = 12;

/** An account with a temporary password can do nothing else first. */
export function NewPassword({ email }: { email: string }) {
  const client = useQueryClient();
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [different, setDifferent] = useState(false);
  const [busy, setBusy] = useState(false);
  const field = (name: string) => (error instanceof ApiError ? error.field(name) : undefined);
  const known = field("current_password") ?? field("new_password");

  const send = async (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const wanted = textOf(form, "new");
    setError(null);
    setDifferent(wanted !== textOf(form, "again"));
    if (wanted !== textOf(form, "again")) return;
    setBusy(true);
    try {
      const body = { current_password: textOf(form, "current"), new_password: wanted };
      await dataOf(api.POST("/me/password", { body }));
      await client.invalidateQueries({ queryKey: meQuery().queryKey });
    } catch (problem) {
      setError(problem instanceof Error ? problem : new Error("unknown"));
    }
    setBusy(false);
  };
  return (
    <Entrance title="Choose your own password">
      <p className="text-soft">
        You logged in as {email} with a temporary password. After this change it stops working.
      </p>
      <form onSubmit={(event) => void send(event)} className="grid gap-4">
        <input type="hidden" name="username" autoComplete="username" value={email} />
        <Field
          label="Temporary password"
          name="current"
          type="password"
          autoComplete="current-password"
          required
          maxLength={128}
          error={field("current_password")}
        />
        <Field
          label="New password"
          name="new"
          type="password"
          autoComplete="new-password"
          required
          minLength={LEAST}
          maxLength={128}
          hint={`At least ${LEAST} characters. Three or four unrelated words are easy to remember.`}
          error={field("new_password")}
        />
        <Field
          label="New password again"
          name="again"
          type="password"
          autoComplete="new-password"
          required
          maxLength={128}
          error={different ? "This is not the same as the new password" : undefined}
        />
        {error && !known && (
          <Alert>
            {error instanceof ApiError
              ? `${error.message}. ${error.detail ?? ""}`
              : "Something in the console failed. Load the page again."}
          </Alert>
        )}
        <div className="flex gap-3">
          <Button type="submit" kind="primary" busy={busy}>
            {busy ? "Changing…" : "Change password"}
          </Button>
          <Button onClick={() => void session.logout().catch((x: unknown) => setError(x as Error))}>
            Log out
          </Button>
        </div>
      </form>
    </Entrance>
  );
}
