import { beforeEach, expect, test } from "vitest";
import { granted, refused, serve, tokenOf } from "../test-server";
import { allPages, api, dataOf } from "./client";
import { session } from "./session";

beforeEach(async () => {
  serve({ "/auth/refresh": granted("ada", 1) });
  await session.renew();
});

test("a request with an old token is repeated once with a new one, and its body", async () => {
  const calls = serve({
    "/me/password": [refused(401, "TOKEN_EXPIRED"), { status: 204 }],
    "/auth/refresh": granted("ada", 2),
  });
  const body = { current_password: "a", new_password: "b" };
  await dataOf(api.POST("/me/password", { body }));
  const sent = calls.filter((x) => x.path === "/me/password");
  expect(sent.map((x) => x.body)).toEqual([body, body]);
  expect(sent.map((x) => x.headers.get("authorization"))).toEqual([
    `Bearer ${tokenOf("ada", 1)}`,
    `Bearer ${tokenOf("ada", 2)}`,
  ]);
});

test("a refusal is not repeated for ever", async () => {
  const calls = serve({ "/me": refused(401, "NOT_AUTHENTICATED"), "/auth/refresh": granted("ada", 2) });
  await expect(dataOf(api.GET("/me"))).rejects.toMatchObject({ status: 401 });
  expect(calls).toHaveLength(3);
});

test("only a chosen foreign organization goes into the header", async () => {
  const calls = serve({ "/me": { body: {} } });
  await api.GET("/me");
  session.choice = { id: "own", byHeader: false };
  await api.GET("/me");
  session.choice = { id: "foreign", byHeader: true };
  await api.GET("/me");
  expect(calls.map((x) => x.headers.get("x-org-id"))).toEqual([null, null, "foreign"]);
});

test("an error keeps what the server said", async () => {
  const errors = [{ field: "new_password", code: "X", message: "Too short" }];
  serve({ "/me": refused(422, "VALIDATION_FAILED", { detail: "Why", errors }) });
  const error: unknown = await dataOf(api.GET("/me")).catch((x: unknown) => x);
  expect(error).toMatchObject({ code: "VALIDATION_FAILED", detail: "Why", traceId: "0af7651916cd43dd" });
  expect((error as { field: (x: string) => string }).field("new_password")).toBe("Too short");
});

test("lists are read to their end, but not without a limit", async () => {
  const seen: unknown[] = [];
  const two = await allPages((cursor) => {
    seen.push(cursor);
    return Promise.resolve(cursor ? { items: [2], next_cursor: null } : { items: [1], next_cursor: "c" });
  });
  expect([two, seen]).toEqual([{ items: [1, 2], complete: true }, [undefined, "c"]]);
  const endless = await allPages(() => Promise.resolve({ items: [0], next_cursor: "c" }));
  expect([endless.items.length, endless.complete]).toEqual([10, false]);
});
