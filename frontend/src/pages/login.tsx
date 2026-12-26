import { useState, type SubmitEvent, type ReactNode } from "react";
import { ApiError } from "../api/problem";
import { session } from "../api/session";
import { Alert, Button, Field } from "../ui/controls";
import { useTitle } from "../ui/page";

export function Entrance({ title, children }: { title: string; children: ReactNode }) {
  useTitle(title);
  return (
    <main className="grid min-h-dvh content-start justify-items-center px-4 pt-[16vh] pb-8">
      <div className="grid w-full max-w-sm gap-6">
        <p className="font-semibold tracking-[0.14em]">NEXUS</p>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {children}
      </div>
    </main>
  );
}

export const textOf = (form: FormData, name: string) => {
  const value = form.get(name);
  return typeof value === "string" ? value : "";
};

function messageOf(error: unknown): string {
  if (!(error instanceof ApiError)) return "Something in the console failed. Load the page again.";
  if (error.code === "INVALID_CREDENTIALS")
    return "The email address or the password is wrong. After five wrong passwords in a row, the account is locked for a while.";
  return error.detail ? `${error.message}. ${error.detail}.` : `${error.message}.`;
}

export function Login() {
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setProblem("");
    try {
      await session.login(textOf(form, "email").trim(), textOf(form, "password"));
    } catch (error) {
      setProblem(messageOf(error));
      setBusy(false);
    }
  };
  return (
    <Entrance title="Log in">
      <form onSubmit={(event) => void send(event)} className="grid gap-4">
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
          autoComplete="current-password"
          required
          maxLength={128}
        />
        {problem && <Alert>{problem}</Alert>}
        <Button type="submit" kind="primary" busy={busy}>
          {busy ? "Logging in…" : "Log in"}
        </Button>
      </form>
    </Entrance>
  );
}
