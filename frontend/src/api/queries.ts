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

const LIVE = 10_000; // until live updates come over a WebSocket (G1-T16)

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
      allPages((cursor) =>
        dataOf(
          api.GET("/organizations", { signal, params: { query: { limit: 200, ...(cursor && { cursor }) } } }),
        ),
      ),
    staleTime: 60_000,
  });

export const nodesQuery = () =>
  queryOptions({
    queryKey: [inside(), "nodes"],
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        dataOf(api.GET("/nodes", { signal, params: { query: { limit: 200, ...(cursor && { cursor }) } } })),
      ),
    refetchInterval: LIVE,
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
    refetchInterval: LIVE,
  });
