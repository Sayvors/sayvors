"use client";

import { apiFetch } from "./api-rag";

export interface Ticket {
  id: string;
  tenant_id: string;
  channel_id: string | null;
  /** Backend sources: review|comment|mention|dm|survey|manual; `issue` marks a
   *  virtual row synthesized from AI-extracted review issues. */
  source: "review" | "comment" | "mention" | "dm" | "survey" | "manual" | "issue";
  source_ref: string;
  subject: string;
  body: string;
  severity: "critical" | "high" | "medium" | "low";
  status: "open" | "acknowledged" | "resolved" | "dismissed";
  sla_minutes: number;
  sla_due_at: string | null;
  overdue: boolean;
  first_response_at: string | null;
  resolved_at: string | null;
  assigned_to: string | null;
  resolution_note: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface TicketStats {
  open: number;
  overdue: number;
  resolved_today: number;
  by_severity: Record<string, number>;
  avg_first_response_minutes: number | null;
}

export interface TicketList {
  items: Ticket[];
  total: number;
}

export interface TicketFilters {
  status?: string;
  severity?: string;
  channel_id?: string;
  limit?: number;
  offset?: number;
}

export async function fetchTickets(filters: TicketFilters = {}): Promise<TicketList> {
  const params = new URLSearchParams();
  if (filters.status) params.set("status", filters.status);
  if (filters.severity) params.set("severity", filters.severity);
  if (filters.channel_id) params.set("channel_id", filters.channel_id);
  params.set("limit", String(filters.limit ?? 50));
  params.set("offset", String(filters.offset ?? 0));
  return apiFetch(`/api/v1/tickets?${params.toString()}`) as Promise<TicketList>;
}

export async function fetchTicketStats(): Promise<TicketStats> {
  return apiFetch("/api/v1/tickets/stats") as Promise<TicketStats>;
}

export interface TicketPatch {
  status?: Ticket["status"];
  assigned_to?: string | null;
  clear_assignee?: boolean;
  resolution_note?: string | null;
}

export async function updateTicket(id: string, patch: TicketPatch): Promise<Ticket> {
  return apiFetch(`/api/v1/tickets/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  }) as Promise<Ticket>;
}
