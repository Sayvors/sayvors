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
