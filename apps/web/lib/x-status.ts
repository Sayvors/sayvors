import { apiFetch } from "./api-rag";

export interface XAccount {
  id: string;
  display_name: string | null;
  avatar_url: string | null;
  status: string;
  platform_user_id: string;
  username?: string | null;
  description?: string;
  followers?: number | null;
  profile_image_url?: string | null;
  created_at?: string | null;
  follower_history?: { date: string; followers: number }[];
}

export interface XUsageAction {
  key: string;
  label: string;
  unit_cost_usd: number;
  limited: boolean;
  used: number;
  limit: number | null;
  remaining: number | null;
  cost_usd: number;
  plan_limit: number | null;
  default_limit: number | null;
  has_override: boolean;
  override_limit: number | null;
  bonus: number;
}

export interface XUsageSummary {
  tenant_id: string;
  month: string;
  plan_slug: string | null;
  plan_name: string | null;
  total_cost_usd: number;
  actions: XUsageAction[];
  daily?: { date: string; units: number; cost_usd: number }[];
}

export interface XPostItem {
  post_id: string;
  text: string;
  published_at: string | null;
  metrics: {
    impression_count?: number;
    like_count?: number;
    reply_count?: number;
    retweet_count?: number;
    bookmark_count?: number;
    quote_count?: number;
  };
  url: string;
}

export interface XPostAnalytics {
  posts: XPostItem[];
  totals: {
    posts: number;
    impressions: number;
    likes: number;
    replies: number;
    reposts: number;
    bookmarks: number;
  };
}

export const xPostAnalyticsQueryKey = ["x", "post-analytics"] as const;

export function fetchXPostAnalytics(): Promise<XPostAnalytics> {
  return apiFetch("/api/v1/channels/x/posts?limit=5") as Promise<XPostAnalytics>;
}

export interface XAutomation {
  channel_id: string;
  enabled: boolean;
  auto_like: boolean;
  auto_reply: boolean;
  dry_run: boolean;
  min_confidence: number;
  daily_action_cap: number;
  hourly_action_cap: number;
}

export interface XStatus {
  enabled: boolean;
  accounts: XAccount[];
  usage?: XUsageSummary | null;
}

export const xStatusQueryKey = ["x", "status"] as const;

export function fetchXStatus(): Promise<XStatus> {
  return apiFetch("/api/v1/channels/x/status") as Promise<XStatus>;
}
