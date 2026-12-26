import PlanGate from "@/components/billing/PlanGate";

export default function GuardLayout({ children }: { children: React.ReactNode }) {
  return <PlanGate surface="/dashboard/guard">{children}</PlanGate>;
}
