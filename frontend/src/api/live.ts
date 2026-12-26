import type { Query, QueryClient } from "@tanstack/react-query";
import { api, dataOf } from "./client";

const PAUSED = 10_000; // this long without a connection, and then this often, everything is asked again
const SILENT = 45_000; // the server says something every 20 s; a dead connection often gives no other sign
const LONGEST = 30_000; // between two attempts to connect
const SOON = 200; // several hints often come together
const GAP = 2_000; // between two refreshes, however many hints come

/** Their data changes with an event. The second part of a query key is one of these names. */
const EVERYTHING = ["jobs", "job", "queues", "cluster", "nodes"];

type Message =
  | { type: "alive" }
  | { type: "subscribed"; topics: string[] }
  | { type: "refused"; topic: string; code: string }
  | { type: "changed"; topic: string; entity: string; id?: string; version?: number };

/** What to ask again after a hint. A job is named with its ID, because only one can be on the screen. */
const changedBy = (hint: Extract<Message, { type: "changed" }>): string[] =>
  hint.entity === "job" ? ["jobs", "queues", "cluster", `job ${hint.id ?? ""}`] : ["nodes", "cluster"];

/**
 * The live connection of this tab (frontend design, section 4). It brings hints, never data: after a hint the
 * pages ask the API again. What happened without a connection is unknown, so after each start everything on
 * the screen is asked again, and then nothing is missed (FR-UI-09).
 */
export class Live {
  paused = false;
  #client: QueryClient;
  #listeners = new Set<() => void>();
  #socket: WebSocket | undefined;
  #run = 0; // a new number with every start and stop: a ticket of an earlier one is for another organization
  #running = false;
  #attempts = 0;
  #changed = new Set<string>();
  #refreshing = false;
  #retry: ReturnType<typeof setTimeout> | undefined;
  #silence: ReturnType<typeof setTimeout> | undefined;
  #poll: ReturnType<typeof setInterval> | undefined;

  constructor(client: QueryClient) {
    this.#client = client;
  }

  subscribe = (listener: () => void) => {
    this.#listeners.add(listener);
    return () => {
      this.#listeners.delete(listener);
    };
  };

  start(): void {
    this.#running = true;
    this.#run++;
    this.#attempts = 0;
    window.addEventListener("online", this.#now);
    document.addEventListener("visibilitychange", this.#refresh);
    this.#lost();
    void this.#connect();
  }

  stop(): void {
    this.#running = false;
    this.#run++;
    window.removeEventListener("online", this.#now);
    document.removeEventListener("visibilitychange", this.#refresh);
    clearTimeout(this.#retry);
    clearTimeout(this.#silence);
    clearInterval(this.#poll);
    this.#poll = undefined;
    this.#changed.clear();
    const socket = this.#socket;
    this.#socket = undefined;
    socket?.close();
    this.#pause(false);
  }

  async #connect(): Promise<void> {
    clearTimeout(this.#retry);
    this.#attempts++;
    const run = this.#run;
    let ticket: string;
    try {
      ({ ticket } = await dataOf(api.POST("/ws-tickets")));
    } catch {
      if (run === this.#run) this.#again();
      return;
    }
    if (run !== this.#run || this.#socket) return;
    const address = new URL(`/api/v1/ws?ticket=${encodeURIComponent(ticket)}`, window.location.href);
    address.protocol = address.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(address);
    this.#socket = socket;
    this.#listen();
    socket.onopen = () => socket.send(JSON.stringify({ op: "subscribe", topics: ["jobs", "cluster"] }));
    socket.onmessage = (event: MessageEvent<string>) => {
      if (socket === this.#socket) this.#hear(JSON.parse(event.data) as Message);
    };
    socket.onclose = () => {
      if (socket === this.#socket) this.#drop();
    };
  }

  #hear(message: Message): void {
    this.#listen();
    if (message.type === "changed") this.#ask(changedBy(message));
    else if (message.type === "refused") this.#drop();
    else if (message.type === "subscribed") {
      this.#attempts = 0;
      clearInterval(this.#poll);
      this.#poll = undefined;
      this.#pause(false);
      this.#ask(EVERYTHING);
    }
  }

  /** Restarted with every message. */
  #listen(): void {
    clearTimeout(this.#silence);
    this.#silence = setTimeout(() => this.#drop(), SILENT);
  }

  #drop(): void {
    const socket = this.#socket;
    this.#socket = undefined; // first, so that its end is not a second reason
    clearTimeout(this.#silence);
    socket?.close();
    this.#lost();
    this.#again();
  }

  /** Until there is a connection, the pages are refreshed by the clock. */
  #lost(): void {
    this.#poll ??= setInterval(() => {
      this.#pause(true);
      this.#ask(EVERYTHING);
    }, PAUSED);
  }

  /** Not all at the same moment: after a restart of the server, everybody comes back. */
  #again(): void {
    if (!this.#running) return;
    const longest = Math.min(LONGEST, 1_000 * 2 ** (this.#attempts - 1));
    clearTimeout(this.#retry);
    this.#retry = setTimeout(() => void this.#connect(), longest * (0.5 + Math.random() / 2));
  }

  #now = (): void => {
    if (!this.#socket) void this.#connect();
  };

  #ask(names: string[]): void {
    for (const name of names) this.#changed.add(name);
    this.#refresh();
  }

  /** One refresh at a time. A hint that comes during one leads to another, because its data may be older. */
  #refresh = (): void => {
    // Nobody looks at a hidden tab. It refreshes when it is shown.
    if (this.#refreshing || document.hidden || this.#changed.size === 0) return;
    this.#refreshing = true;
    setTimeout(() => {
      const names = this.#changed;
      this.#changed = new Set();
      const predicate = ({ queryKey: [, name, id] }: Query) =>
        names.has(String(name)) || (name === "job" && names.has(`job ${String(id)}`));
      void this.#client
        .invalidateQueries({ predicate })
        .then(() => new Promise((resolve) => setTimeout(resolve, GAP)))
        .then(() => {
          this.#refreshing = false;
          this.#refresh();
        });
    }, SOON);
  };

  #pause(paused: boolean): void {
    if (this.paused === paused) return;
    this.paused = paused;
    for (const listener of this.#listeners) listener();
  }
}
