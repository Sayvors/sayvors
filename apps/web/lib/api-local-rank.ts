"use client";

import { apiFetch } from "./api-rag";

export interface RankCompetitor {
  place_id: string;
  name: string;
  category?: string | null;
}

export interface RankPoint {
  row: number;
  col: number;
  lat: number;
  lng: number;
  rank: number | null;
  found: boolean;
  source: string | null;
  competitor_ranks?: Record<string, number>;
  error?: string;
}

export interface RankRun {
  id: string;
  channel_id: string;
  keyword: string;
  grid_size: number;
  radius_m: number;
  center: { lat: number | null; lng: number | null };
  avg_rank: number | null;
  top3_share: number | null;
  found_share: number | null;
  points: RankPoint[];
  competitors?: RankCompetitor[];
  source: string;
  status: string;
  cost_requests: number;
  created_at: string | null;
  month_requests?: number;
  month_limit?: number;
}

export interface RankRunsResponse {
  items: RankRun[];
  month_requests: number;
  month_limit: number;
  grid_sizes: number[];
}

export async function fetchRankRuns(
  channelId: string,
  keyword?: string,
): Promise<RankRunsResponse> {
  const params = new URLSearchParams({ channel_id: channelId });
  if (keyword) params.set("keyword", keyword);
  return apiFetch(`/api/v1/local-rank/runs?${params.toString()}`) as Promise<RankRunsResponse>;
}

export async function runRankGrid(input: {
  channel_id: string;
  keyword: string;
  grid_size: number;
}): Promise<RankRun> {
  return apiFetch("/api/v1/local-rank/runs", {
    method: "POST",
    body: JSON.stringify(input),
  }) as Promise<RankRun>;
}
