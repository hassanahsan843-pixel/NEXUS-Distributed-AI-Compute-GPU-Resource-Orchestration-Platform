import { expect, test, vi } from "vitest";
import { granted, refused, serve, tokenOf } from "../test-server";
import { ApiError } from "./problem";
import { Session } from "./session";

test("several requests at once share one renewal", async () => {
  const calls = serve({ "/auth/refresh": granted() });
  const session = new Session();
  const tokens = await Promise.all([session.token(), session.token(), session.token()]);
  expect(tokens).toEqual(Array(3).fill(tokenOf("ada")));
  expect(calls).toHaveLength(1);
  expect(session.status).toBe("in");
});

test("a token is replaced shortly before it ends, not earlier", async () => {
  vi.useFakeTimers();
  const calls = serve({ "/auth/refresh": [granted("ada", 1), granted("ada", 2)] });
  const session = new Session();
  await session.token();
  vi.advanceTimersByTime(560_000);
  expect(await session.token()).toBe(tokenOf("ada", 1));
  vi.advanceTimersByTime(15_000);
  expect(await session.token()).toBe(tokenOf("ada", 2));
  expect(calls).toHaveLength(2);
});

test("a renewal that is still on its way is waited for", async () => {
  const calls = serve({
    "/auth/refresh": [refused(409, "REQUEST_IN_PROGRESS"), refused(409, "REQUEST_IN_PROGRESS"), granted()],
  });
  const session = new Session();
  expect(await session.renew()).toBe(true);
  expect(calls).toHaveLength(3);
});

test("an ended session leads to the login and forgets the token", async () => {
  serve({ "/auth/refresh": [granted(), refused(401, "NOT_AUTHENTICATED")] });
  const session = new Session();
  const seen: string[] = [];
  session.subscribe(() => seen.push(session.status));
  await session.renew();
  expect(await session.renew()).toBe(false);
  expect(await session.token()).toBeNull();
  expect([...new Set(seen)]).toEqual(["in", "out"]);
});

test("a server that does not answer ends no session", async () => {
  serve({ "/auth/refresh": [granted(), refused(503, "NOT_READY")] });
  const session = new Session();
  await session.renew();
  await expect(session.renew()).rejects.toThrow(ApiError);
  expect(session.status).toBe("in");
});

test("a server that cannot be reached at the start is not a logout", async () => {
  serve({});
  const session = new Session();
  await expect(session.renew()).rejects.toMatchObject({ code: "UNREACHABLE" });
  expect(session.status).toBe("unreachable");
});

test("nothing of one person stays when another tab logs in as somebody else", async () => {
  serve({ "/auth/refresh": [granted("ada"), granted("ben")] });
  const reload = vi.fn();
  const session = new Session(reload);
  await session.renew();
  session.choice = { id: "org-of-ada", byHeader: false };
  await session.renew();
  expect(reload).toHaveBeenCalledOnce();
  expect(session.choice).toBeNull();
  expect(await session.token()).toBe(tokenOf("ada"));
});

test("a tab keeps its organization when the token is renewed", async () => {
  const calls = serve({ "/auth/refresh": granted() });
  const session = new Session();
  await session.enter({ id: "a", byHeader: false });
  await session.renew();
  await session.enter({ id: "b", byHeader: true }); // a Super Admin: not a member there
  expect(calls.map((x) => x.body)).toEqual([{ org_id: "a" }, { org_id: "a" }, undefined]);
});

test("an organization that the user has left is given up", async () => {
  const calls = serve({ "/auth/refresh": [refused(422, "VALIDATION_FAILED"), granted()] });
  const session = new Session();
  await session.enter({ id: "a", byHeader: false });
  expect(calls.map((x) => x.body)).toEqual([{ org_id: "a" }, undefined]);
  expect([session.status, session.choice]).toEqual(["in", null]);
});

test("a logout that fails is not shown as one", async () => {
  serve({ "/auth/refresh": granted(), "/auth/logout": [refused(503, "NOT_READY"), { status: 204 }] });
  const session = new Session();
  await session.renew();
  await expect(session.logout()).rejects.toThrow(ApiError);
  expect(session.status).toBe("in");
  await session.logout();
  expect(session.status).toBe("out");
});

test("a logout reaches the other tabs", async () => {
  serve({ "/auth/refresh": granted(), "/auth/logout": { status: 204 } });
  const [one, two] = [new Session(), new Session()];
  await one.renew();
  await two.renew();
  await one.logout();
  await vi.waitFor(() => expect(two.status).toBe("out"));
});
