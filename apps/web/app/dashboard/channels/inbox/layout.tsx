import PlanGate from "@/components/billing/PlanGate";

export default function InboxLayout({ children }: { children: React.ReactNode }) {
  return <PlanGate surface="/dashboard/channels/inbox">{children}</PlanGate>;
}
