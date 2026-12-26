import { QueryClient, keepPreviousData, queryOptions, infiniteQueryOptions } from "@tanstack/react-query";
import type { components, operations } from "./schema";
import { allPages, api, dataOf } from "./client";
import { ApiError } from "./problem";
import { session } from "./session";

export type Schemas = components["schemas"];
export type Me = Schemas["Me"];
export type Node = Schemas["Node"];
export type Gpu = Schemas["Gpu"];
export type Job = Schemas["Job"];
type JobFilter = Pick<NonNullable<operations["listJobs"]["parameters"]["query"]>, "state" | "type">;

const MEASURED = 10_000; // load, memory and heartbeats change all the time, without a hint
const HINTED = 60_000; // a hint comes with every change (live.ts); this is only for a hint that got lost

export const createQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 5_000,
        // Only what can be different next time. A refusal stays a refusal.
        retry: (count, error) =>
          count < 2 && !(error instanceof ApiError && error.status > 0 && error.status < 500),
      },
    },
  });

/** Data of one organization is never shown in another. */
const inside = () => session.choice?.id ?? "none";
const page = (cursor: string | null | undefined) => ({ limit: 200, ...(cursor && { cursor }) });

export const meQuery = () =>
  queryOptions({
    queryKey: ["me"],
    queryFn: ({ signal }) => dataOf(api.GET("/me", { signal })),
    staleTime: 60_000,
  });

export const organizationsQuery = () =>
  queryOptions({
    queryKey: ["organizations"],
    queryFn: ({ signal }) =>
      allPages((cursor) => dataOf(api.GET("/organizations", { signal, params: { query: page(cursor) } }))),
    staleTime: 60_000,
  });

export const nodesQuery = () =>
  queryOptions({
    queryKey: [inside(), "nodes"],
    queryFn: ({ signal }) =>
      allPages((cursor) => dataOf(api.GET("/nodes", { signal, params: { query: page(cursor) } }))),
    refetchInterval: MEASURED,
  });

export const jobsQuery = (filter: JobFilter) =>
  infiniteQueryOptions({
    queryKey: [inside(), "jobs", filter],
    queryFn: ({ signal, pageParam }) =>
      dataOf(
        api.GET("/jobs", {
          signal,
          params: { query: { ...filter, limit: 50, ...(pageParam && { cursor: pageParam }) } },
        }),
      ),
    initialPageParam: "",
    getNextPageParam: (page) => page.next_cursor,
    placeholderData: keepPreviousData,
    refetchInterval: HINTED,
  });

export const clusterQuery = () =>
  queryOptions({
    queryKey: [inside(), "cluster"],
    queryFn: ({ signal }) => dataOf(api.GET("/metrics/cluster", { signal })),
    refetchInterval: MEASURED,
  });

export const queuesQuery = () =>
  queryOptions({
    queryKey: [inside(), "queues"],
    queryFn: ({ signal }) =>
      allPages((cursor) => dataOf(api.GET("/queues", { signal, params: { query: page(cursor) } }))),
    refetchInterval: HINTED,
  });

export const nodeQuery = (node_id: string) =>
  queryOptions({
    queryKey: [inside(), "nodes", node_id],
    queryFn: ({ signal }) => dataOf(api.GET("/nodes/{node_id}", { signal, params: { path: { node_id } } })),
    refetchInterval: MEASURED,
  });

export const poolsQuery = () =>
  queryOptions({
    queryKey: [inside(), "pools"],
    queryFn: ({ signal }) =>
      allPages((cursor) => dataOf(api.GET("/node-pools", { signal, params: { query: page(cursor) } }))),
    staleTime: 60_000,
  });

const FINAL: readonly Job["state"][] = ["COMPLETED", "FAILED", "CANCELLED"];

export const jobQuery = (job_id: string) =>
  queryOptions({
    queryKey: [inside(), "job", job_id],
    queryFn: ({ signal }) => dataOf(api.GET("/jobs/{job_id}", { signal, params: { path: { job_id } } })),
    // Until the check is done, which takes a moment, the state changes quickly. After the end it never does.
    refetchInterval: ({ state: { data } }) =>
      data && FINAL.includes(data.state)
        ? false
        : data && ["SUBMITTED", "VALIDATING"].includes(data.state)
          ? 1_500
          : HINTED,
  });

/** `version` changes with the state of the job, and then there is something new in its history. */
export const jobEventsQuery = (job_id: string, version: number) =>
  queryOptions({
    queryKey: [inside(), "job", job_id, "events", version],
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        dataOf(
          api.GET("/jobs/{job_id}/events", { signal, params: { path: { job_id }, query: page(cursor) } }),
        ),
      ),
    placeholderData: keepPreviousData,
  });

export const teamsQuery = () =>
  queryOptions({
    queryKey: [inside(), "teams"],
    queryFn: ({ signal }) =>
      allPages((cursor) => dataOf(api.GET("/teams", { signal, params: { query: page(cursor) } }))),
    staleTime: 60_000,
  });

export const membersQuery = () =>
  queryOptions({
    queryKey: [inside(), "members"],
    queryFn: ({ signal }) =>
      allPages((cursor) => dataOf(api.GET("/members", { signal, params: { query: page(cursor) } }))),
    staleTime: 60_000,
  });

export const invitationsQuery = () =>
  queryOptions({
    queryKey: [inside(), "invitations"],
    queryFn: ({ signal }) =>
      allPages((cursor) => dataOf(api.GET("/invitations", { signal, params: { query: page(cursor) } }))),
  });

export const sessionsQuery = () =>
  queryOptions({
    queryKey: ["sessions"],
    queryFn: ({ signal }) =>
      allPages((cursor) => dataOf(api.GET("/me/sessions", { signal, params: { query: page(cursor) } }))),
  });

export const apiKeysQuery = () =>
  queryOptions({
    queryKey: [inside(), "api-keys"],
    queryFn: ({ signal }) =>
      allPages((cursor) => dataOf(api.GET("/api-keys", { signal, params: { query: page(cursor) } }))),
  });

const yaml = (text: string) =>
  ({
    // The text goes as it is, so the server checks exactly what the person sees.
    body: text as unknown as Schemas["JobSpec"],
    bodySerializer: (body: unknown) => body as string,
    headers: { "Content-Type": "application/yaml" },
  }) as const;

export const checkQuery = (text: string) =>
  queryOptions({
    queryKey: [inside(), "check", text],
    queryFn: ({ signal }) => dataOf(api.POST("/jobs/validate", { signal, ...yaml(text) })),
    placeholderData: keepPreviousData,
    gcTime: 60_000,
  });

/** What a new job changes elsewhere, for whoever goes there next. */
export const changedByJob = () => ["jobs", "queues", "cluster"].map((name) => [inside(), name]);

export const submitJob = (text: string, key: string) =>
  dataOf(api.POST("/jobs", { ...yaml(text), params: { header: { "Idempotency-Key": key } } }));
