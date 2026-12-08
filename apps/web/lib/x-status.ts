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
}

export interface XStatus {
  enabled: boolean;
  accounts: XAccount[];
}

export const xStatusQueryKey = ["x", "status"] as const;

export function fetchXStatus(): Promise<XStatus> {
  return apiFetch("/api/v1/channels/x/status") as Promise<XStatus>;
}
