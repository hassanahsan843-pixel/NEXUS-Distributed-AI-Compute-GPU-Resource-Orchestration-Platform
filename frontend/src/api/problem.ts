import type { components } from "./schema";

export type Problem = components["schemas"]["Problem"];

/** An answer of the API that is not a success. Titles and details are written for people. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly detail: string | undefined;
  readonly traceId: string | undefined;
  readonly fields: Problem["errors"];

  constructor(status: number, problem: Partial<Problem>) {
    super(problem.title ?? "The server gave an unexpected answer");
    this.name = "ApiError";
    this.status = status;
    this.code = problem.code ?? "UNKNOWN";
    this.detail = problem.detail;
    this.traceId = problem.trace_id;
    this.fields = problem.errors;
  }

  field(name: string): string | undefined {
    return this.fields?.find((x) => x.field === name)?.message;
  }
}

/** What went wrong, for people. */
export function explain(error: Error): string {
  if (!(error instanceof ApiError)) return "Something in the console failed. Load the page again.";
  return error.detail ? `${error.message}. ${error.detail.replace(/\.$/, "")}.` : `${error.message}.`;
}

/** A proxy in between can answer with a page instead of a problem. */
export async function errorOf(response: Response): Promise<ApiError> {
  const isProblem = response.headers.get("content-type")?.includes("application/problem+json");
  const body: unknown = isProblem ? await response.json().catch(() => null) : null;
  return new ApiError(response.status, body ?? {});
}
