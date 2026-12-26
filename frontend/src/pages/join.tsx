import { useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { useLocation, useNavigate } from "react-router";
import { api, dataOf } from "../api/client";
import { session } from "../api/session";
import { Button, Field } from "../ui/controls";
import { Problems } from "../ui/dialog";
import { useMe } from "../ui/me";
import { Notice, Page } from "../ui/page";
import { Entrance, textOf } from "./login";

/** The end of an invitation link: /join#token */
export function Join() {
  const me = useMe();
  const client = useQueryClient();
  const navigate = useNavigate();
  const token = useLocation().hash.slice(1);
  const [error, setError] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false);
  const accept = async () => {
    setBusy(true);
    setError(null);
    try {
      const joined = await dataOf(api.POST("/invitations/accept", { body: { token } }));
      await session.enter({ id: joined.org_id, byHeader: false });
      await client.invalidateQueries();
      await navigate("/", { replace: true }); // the used link does not stay in the history
    } catch (problem) {
      setError(problem instanceof Error ? problem : new Error("unknown"));
      setBusy(false);
    }
  };
  return (
    <Page title="Invitation">
      {token ? (
        <Notice
          title="You are invited to an organization"
          action={
            <Button kind="primary" busy={busy} onClick={() => void accept()}>
              {busy ? "Joining…" : "Accept the invitation"}
            </Button>
          }
        >
          You join as {me.user.email}. If the invitation went to another address, log out and use that
          account.
        </Notice>
      ) : (
        <Notice title="This link is not complete">Copy the whole link, or ask for a new invitation.</Notice>
      )}
      {error && <Problems error={error} />}
    </Page>
  );
}

/** Somebody with an invitation may not have an account yet. */
export function Register({ toLogin }: { toLogin: () => void }) {
  const [error, setError] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false);
  const send = async (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await session.register(
        textOf(form, "name").trim(),
        textOf(form, "email").trim(),
        textOf(form, "password"),
      );
    } catch (problem) {
      setError(problem instanceof Error ? problem : new Error("unknown"));
      setBusy(false);
    }
  };
  return (
    <Entrance title="Create an account">
      <p className="text-soft">Use the email address that was invited.</p>
      <form onSubmit={(event) => void send(event)} className="grid gap-4">
        <Field label="Your name" name="name" autoComplete="name" required maxLength={80} />
        <Field
          label="Email address"
          name="email"
          type="email"
          autoComplete="username"
          required
          maxLength={254}
        />
        <Field
          label="Password"
          name="password"
          type="password"
          autoComplete="new-password"
          required
          minLength={12}
          maxLength={128}
          hint="At least 12 characters. Three or four unrelated words are easy to remember."
        />
        {error && <Problems error={error} />}
        <div className="flex flex-wrap gap-3">
          <Button type="submit" kind="primary" busy={busy}>
            {busy ? "Creating…" : "Create account"}
          </Button>
          <Button onClick={toLogin}>I have an account</Button>
        </div>
      </form>
    </Entrance>
  );
}
