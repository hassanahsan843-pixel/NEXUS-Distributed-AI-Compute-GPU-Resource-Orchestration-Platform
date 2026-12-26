import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { granted, refused, serve, type Call } from "../test-server";
import { Live } from "./live";
import { session } from "./session";

class Socket {
  static all: Socket[] = [];
  sent: unknown[] = [];
  closed = false;
  onopen?: () => void;
  onmessage?: (event: { data: string }) => void;
  onclose?: () => void;
  address: URL;
  constructor(address: URL) {
    this.address = address;
    Socket.all.push(this);
  }
  send(text: string) {
    this.sent.push(JSON.parse(text));
  }
  close() {
    this.closed = true;
    this.onclose?.();
  }
  say(message: object) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
  agree() {
    this.onopen?.();
    this.say({ type: "subscribed", topics: ["jobs", "cluster"] });
  }
}
const last = () => {
  const found = Socket.all.at(-1);
  if (!found) throw new Error("no connection");
  return found;
};
const after = (ms: number) => vi.advanceTimersByTimeAsync(ms);

let calls: Call[];
let live: Live;
let asked: string[];
let client: QueryClient;
const watch = (...key: string[]) =>
  new QueryObserver(client, {
    queryKey: ["org", ...key],
    queryFn: () => {
      asked.push(key.join(" "));
      return Promise.resolve(1);
    },
  }).subscribe(() => undefined);

const answers = (ticket: Parameters<typeof serve>[0][string]) => ({
  "/auth/refresh": granted(),
  "/ws-tickets": ticket,
});

beforeEach(async () => {
  Socket.all = [];
  asked = [];
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(1);
  calls = serve(answers({ status: 201, body: { ticket: "a+b" } }));
  vi.stubGlobal("WebSocket", Socket);
  await session.renew();
  client = new QueryClient();
  live = new Live(client);
  for (const key of [["jobs", "x"], ["job", "7"], ["job", "8"], ["nodes"], ["cluster"], ["teams"]])
    watch(...key);
  live.start();
  await after(0);
  asked = [];
});
afterEach(() => {
  live.stop();
  client.clear();
  vi.unstubAllGlobals();
});

test("the ticket goes into the address, and after the answer everything on the screen is asked again", async () => {
  expect(last().address.href).toBe("ws://localhost:41000/api/v1/ws?ticket=a%2Bb");
  last().onopen?.();
  expect(last().sent).toEqual([{ op: "subscribe", topics: ["jobs", "cluster"] }]);
  await after(500);
  expect(asked).toEqual([]);
  last().say({ type: "subscribed", topics: ["jobs", "cluster"] });
  await after(500);
  expect(asked.sort()).toEqual(["cluster", "job 7", "job 8", "jobs x", "nodes"]);
});

test("a hint refreshes what it is about, and many hints refresh it once in a while", async () => {
  last().agree();
  await after(3_000);
  asked = [];
  for (let version = 0; version < 50; version++)
    last().say({ type: "changed", topic: "jobs", entity: "job", id: "7", version });
  await after(300);
  expect(asked.sort()).toEqual(["cluster", "job 7", "jobs x"]);
  asked = [];
  last().say({ type: "changed", topic: "cluster", entity: "gpu" });
  await after(1_000);
  expect(asked).toEqual([]);
  await after(1_500);
  expect(asked.sort()).toEqual(["cluster", "nodes"]);
});

test("a hint during a refresh is not lost", async () => {
  last().agree();
  await after(3_000);
  let answer = () => {};
  let times = 0;
  new QueryObserver(client, {
    queryKey: ["org", "queues"],
    queryFn: () => {
      times++;
      return new Promise((resolve) => (answer = () => resolve(1)));
    },
  }).subscribe(() => undefined);
  answer();
  await after(0);
  last().say({ type: "changed", topic: "jobs", entity: "job", id: "1" });
  await after(300);
  expect(times).toBe(2);
  last().say({ type: "changed", topic: "jobs", entity: "job", id: "1" });
  await after(5_000);
  expect(times).toBe(2); // the slow answer is waited for
  answer();
  await after(3_000);
  expect(times).toBe(3);
});

test("after a loss it comes back with a new ticket and asks everything again", async () => {
  last().agree();
  await after(3_000);
  asked = [];
  last().close();
  await after(1_100);
  expect(Socket.all).toHaveLength(2);
  expect(calls.filter((x) => x.path === "/ws-tickets")).toHaveLength(2);
  last().agree();
  await after(300);
  expect(asked).toContain("job 7");
  await after(15_000);
  expect(live.paused).toBe(false);
});

test("without a connection the pages are refreshed by the clock, and the person knows it", async () => {
  const heard = vi.fn();
  live.subscribe(heard);
  last().agree();
  await after(3_000);
  serve(answers(refused(503, "NOT_READY")));
  last().close();
  asked = [];
  await after(9_500);
  expect([live.paused, asked]).toEqual([false, []]);
  await after(1_000);
  expect(live.paused).toBe(true);
  expect(asked).toContain("jobs x");
  asked = [];
  await after(10_000);
  expect(asked.filter((x) => x === "jobs x")).toHaveLength(1);

  serve(answers({ status: 201, body: { ticket: "c" } }));
  await after(30_000);
  last().agree();
  expect(live.paused).toBe(false);
  expect(heard).toHaveBeenCalledTimes(2);
  asked = [];
  await after(20_000);
  expect(asked.filter((x) => x === "jobs x")).toHaveLength(1);
});

test("the time between two attempts grows, up to half a minute", async () => {
  const tries = serve(answers(refused(503, "NOT_READY")));
  last().close();
  const times: number[] = [];
  for (let second = 1; second <= 130; second++) {
    await after(1_000);
    if (tries.length > times.length) times.push(second);
  }
  expect(times).toEqual([1, 3, 7, 15, 31, 61, 91, 121]);
  window.dispatchEvent(new Event("online"));
  await after(0);
  expect(tries).toHaveLength(9);
});

test("a connection that says nothing is dead", async () => {
  last().agree();
  await after(40_000);
  last().say({ type: "alive" });
  await after(40_000);
  expect(last().closed).toBe(false);
  await after(5_000);
  expect(last().closed).toBe(true);
  await after(1_000);
  expect(Socket.all).toHaveLength(2);
});

test("a hidden tab waits until somebody looks at it", async () => {
  last().agree();
  await after(3_000);
  asked = [];
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  last().say({ type: "changed", topic: "cluster", entity: "node" });
  await after(5_000);
  expect(asked).toEqual([]);
  hidden.mockReturnValue(false);
  document.dispatchEvent(new Event("visibilitychange"));
  await after(300);
  expect(asked.sort()).toEqual(["cluster", "nodes"]);
});

test("nothing goes on after the end", async () => {
  last().agree();
  live.stop();
  expect(last().closed).toBe(true);
  await after(3_000);
  asked = [];
  await after(120_000);
  expect([asked, Socket.all.length, live.paused]).toEqual([[], 1, false]);
});

test("nor after an end without a connection", async () => {
  serve(answers(refused(503, "NOT_READY")));
  last().close();
  await after(11_000);
  expect(live.paused).toBe(true);
  live.stop();
  await after(3_000);
  asked = [];
  await after(60_000);
  expect([asked, live.paused]).toEqual([[], false]);
});

test("a ticket that was on its way when the organization changed is not used", async () => {
  let ticket = 0;
  serve(answers(() => ({ status: 201, body: { ticket: `t${++ticket}` } })));
  live.stop();
  live.start();
  live.stop();
  live.start();
  await after(1_000);
  expect(Socket.all.map((x) => x.address.search)).toEqual(["?ticket=a%2Bb", "?ticket=t2"]);
  live.stop();
  live.start();
  live.stop();
  await after(1_000);
  expect(Socket.all).toHaveLength(2);
});
