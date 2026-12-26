import PlanGate from "@/components/billing/PlanGate";

export default function XLayout({ children }: { children: React.ReactNode }) {
  return <PlanGate surface="/dashboard/channels/x">{children}</PlanGate>;
}
