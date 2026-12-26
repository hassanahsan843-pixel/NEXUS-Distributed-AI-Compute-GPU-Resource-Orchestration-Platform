import createClient from "openapi-fetch";
import type { paths } from "./schema";
import { ApiError, errorOf } from "./problem";
import { session } from "./session";

/** Adds the login to a request. If the token has ended, it gets a new one and asks once more. */
export async function withLogin(request: Request): Promise<Response> {
  const again = request.clone();
  const first = await send(request);
  if (first.status !== 401) return first;
  return (await session.renew()) ? send(again) : first;
}

async function send(request: Request): Promise<Response> {
  const token = await session.token();
  if (!token) throw new ApiError(401, { title: "The session has ended", code: "NOT_AUTHENTICATED" });
  request.headers.set("Authorization", `Bearer ${token}`);
  const choice = session.choice;
  if (choice?.byHeader) request.headers.set("X-Org-Id", choice.id);
  try {
    return await fetch(request);
  } catch (error) {
    if (request.signal.aborted) throw error;
    throw new ApiError(0, { title: "The server cannot be reached", code: "UNREACHABLE" });
  }
}

export const api = createClient<paths>({ baseUrl: `${window.location.origin}/api/v1`, fetch: withLogin });

/** The data of an answer, or an ApiError. */
export async function dataOf<T>(
  call: Promise<{ data?: T; response: Response; error?: unknown }>,
): Promise<T> {
  const { data, response, error } = await call;
  if (response.ok) return data as T;
  // The body was read already.
  if (error && typeof error === "object") throw new ApiError(response.status, error);
  throw await errorOf(response.bodyUsed ? new Response(null, { status: response.status }) : response);
}

type Page<T> = { items: T[]; next_cursor?: string | null };
const MOST_PAGES = 10;

/** All pages of a list. A page has at most 200 entries, so `complete` is false beyond 2,000. */
export async function allPages<T>(
  load: (cursor: string | null | undefined) => Promise<Page<T>>,
): Promise<{ items: T[]; complete: boolean }> {
  const items: T[] = [];
  let cursor: string | null | undefined;
  for (let page = 0; page < MOST_PAGES; page++) {
    const found = await load(cursor);
    items.push(...found.items);
    cursor = found.next_cursor;
    if (!cursor) return { items, complete: true };
  }
  return { items, complete: false };
}
