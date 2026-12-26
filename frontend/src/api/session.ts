import type { components } from "./schema";
import { ApiError, errorOf } from "./problem";

export type Status = "starting" | "in" | "out" | "unreachable";
type Message = "in" | "out";
/** A Super Admin is no member. The organization then goes into a header of each request. */
export type Choice = { id: string; byHeader: boolean };

const BASE = "/api/v1/auth";
const ORG = "nexus.org";
const EARLY = 30_000; // a token that ends this soon is replaced before it is used
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Only one tab at a time. */
const inTurn = async <T>(work: () => Promise<T>): Promise<T> =>
  navigator.locks.request("nexus.session", work);

function userOf(token: string): string {
  const payload = (token.split(".")[1] ?? "").replaceAll("-", "+").replaceAll("_", "/");
  return (JSON.parse(atob(payload)) as { sub: string }).sub;
}

/**
 * The login of this tab. The access token is only here, in memory. The refresh token is in a cookie that
 * scripts cannot read. All tabs share that cookie, and each token in it works once, so only one tab at a
 * time may use it.
 */
export class Session {
  status: Status = "starting";
  #token = "";
  #until = 0;
  #user = "";
  #renewal: Promise<boolean> | null = null;
  #listeners = new Set<() => void>();
  #tabs = new BroadcastChannel("nexus.session");
  #reload: () => void;

  constructor(reload: () => void = () => window.location.reload()) {
    this.#reload = reload;
    this.#tabs.onmessage = (event: MessageEvent<Message>) => {
      if (event.data === "out") this.#set("out");
      else this.renew().catch(() => undefined); // somebody logged in, perhaps under another name
    };
  }

  subscribe = (listener: () => void) => {
    this.#listeners.add(listener);
    return () => {
      this.#listeners.delete(listener);
    };
  };

  /** The organization of this tab, also after a reload. Tabs can show different ones. */
  get choice(): Choice | null {
    const [kind, id] = (sessionStorage.getItem(ORG) ?? "").split(":");
    return id ? { id, byHeader: kind === "header" } : null;
  }

  set choice(value: Choice | null) {
    if (value) sessionStorage.setItem(ORG, `${value.byHeader ? "header" : "member"}:${value.id}`);
    else sessionStorage.removeItem(ORG);
  }

  /** A token that is still valid, or null after the end of the session. */
  async token(): Promise<string | null> {
    if (this.status === "in" && Date.now() < this.#until - EARLY) return this.#token;
    return (await this.renew()) ? this.#token : null;
  }

  async login(email: string, password: string): Promise<void> {
    await inTurn(async () => {
      const response = await post("login", { email, password });
      if (!response.ok) throw await errorOf(response);
      this.choice = null;
      await this.#accept(response);
    });
    this.#tabs.postMessage("in" satisfies Message);
  }

  /** A new account, which is logged in at once. */
  async register(display_name: string, email: string, password: string): Promise<void> {
    const response = await post("register", { display_name, email, password });
    if (!response.ok) throw await errorOf(response);
    await this.login(email, password);
  }

  async logout(): Promise<void> {
    const token = await this.token();
    if (token) {
      const response = await post("logout", undefined, { Authorization: `Bearer ${token}` });
      // Otherwise this tab would look logged out while the session goes on.
      if (!response.ok && response.status !== 401) throw await errorOf(response);
    }
    this.choice = null;
    this.#set("out");
    this.#tabs.postMessage("out" satisfies Message);
  }

  /** Several requests can need a new token at once. They share one renewal. */
  renew(): Promise<boolean> {
    if (this.#renewal) return this.#renewal;
    const renewal = inTurn(() => this.#renew()).finally(() => {
      this.#renewal = null;
    });
    this.#renewal = renewal;
    return renewal;
  }

  /** The access token names the organization of a member, so another one needs a new token. */
  async enter(choice: Choice | null): Promise<void> {
    while (this.#renewal) await this.#renewal.catch(() => false);
    this.choice = choice;
    await this.renew();
  }

  async #renew(): Promise<boolean> {
    try {
      let response = await post("refresh", this.#body());
      // 409: the page was reloaded while a renewal was on its way. Its cookie arrives in a moment.
      for (let tries = 0; response.status === 409 && tries < 4; tries++) {
        await wait(500);
        response = await post("refresh", this.#body());
      }
      if (response.status === 422) {
        this.choice = null; // no longer a member there
        response = await post("refresh");
      }
      if (response.ok) {
        await this.#accept(response);
        return true;
      }
      if (response.status === 401 || response.status === 409) {
        this.#set("out");
        return false;
      }
      throw await errorOf(response);
    } catch (error) {
      if (this.status === "starting") this.#set("unreachable");
      throw error;
    }
  }

  #body(): components["schemas"]["RefreshRequest"] | undefined {
    const choice = this.choice;
    return choice && !choice.byHeader ? { org_id: choice.id } : undefined;
  }

  async #accept(response: Response): Promise<void> {
    const answer = (await response.json()) as components["schemas"]["TokenResponse"];
    const user = userOf(answer.access_token);
    if (this.#user && this.#user !== user) {
      // Another tab logged in under another name. Nothing of the old person may stay on the screen.
      this.choice = null;
      this.#reload();
      return;
    }
    this.#user = user;
    this.#token = answer.access_token;
    this.#until = Date.now() + answer.expires_in * 1000;
    this.#set("in");
  }

  #set(status: Status): void {
    if (status === "out") {
      this.#token = "";
      this.#until = 0;
      this.#user = "";
    }
    this.status = status;
    for (const listener of this.#listeners) listener();
  }
}

/** keepalive: the answer still sets the cookie if the page is closed or reloaded in the meantime. */
async function post(path: string, body?: object, headers: Record<string, string> = {}): Promise<Response> {
  try {
    return await fetch(`${BASE}/${path}`, {
      method: "POST",
      keepalive: true,
      headers: body ? { ...headers, "Content-Type": "application/json" } : headers,
      ...(body && { body: JSON.stringify(body) }),
    });
  } catch {
    throw new ApiError(0, { title: "The server cannot be reached", code: "UNREACHABLE" });
  }
}

export const session = new Session();
