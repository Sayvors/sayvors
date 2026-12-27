import PlanGate from "@/components/billing/PlanGate";

export default function FacebookLayout({ children }: { children: React.ReactNode }) {
  return <PlanGate surface="/dashboard/channels/facebook">{children}</PlanGate>;
}
