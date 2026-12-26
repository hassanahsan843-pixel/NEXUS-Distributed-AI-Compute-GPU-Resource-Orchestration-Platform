import { vi } from "vitest";

type Answer = { status?: number; body?: unknown };
export type Call = { path: string; method: string; body: unknown; headers: Headers };

export const tokenOf = (user: string, number = 1) => `h.${btoa(JSON.stringify({ sub: user, n: number }))}.s`;
export const granted = (user = "ada", number = 1): Answer => ({
  body: { access_token: tokenOf(user, number), token_type: "Bearer", expires_in: 600 },
});
export const refused = (status: number, code: string, more: object = {}): Answer => ({
  status,
  body: { type: "x", title: `Title of ${code}`, status, code, trace_id: "0af7651916cd43dd", ...more },
});

/** Answers in place of the API and remembers what was asked. A list is used up from the front, its end stays. */
export function serve(answers: Record<string, Answer | Answer[] | ((call: Call) => Answer)>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (input: string | Request, init?: RequestInit) => {
    const request = new Request(new URL(input instanceof Request ? input.url : input, location.href), {
      ...(input instanceof Request && {
        method: input.method,
        headers: input.headers,
        ...(input.body && { body: await input.text() }),
      }),
      ...init,
    });
    const url = new URL(request.url);
    const text = await request.text();
    const call = {
      path: url.pathname.replace("/api/v1", "") + url.search,
      method: request.method,
      body: request.headers.get("content-type")?.includes("yaml")
        ? text
        : text
          ? (JSON.parse(text) as unknown)
          : undefined,
      headers: request.headers,
    };
    calls.push(call);
    const found = answers[url.pathname.replace("/api/v1", "")];
    if (!found) throw new TypeError(`no answer for ${call.path}`);
    const answer = typeof found === "function" ? found(call) : Array.isArray(found) ? next(found) : found;
    const { status = 200, body } = answer;
    return new Response(body === undefined ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": status < 400 ? "application/json" : "application/problem+json" },
    });
  });
  return calls;
}

const next = (list: Answer[]): Answer => (list.length > 1 ? list.shift() : list[0]) ?? {};
