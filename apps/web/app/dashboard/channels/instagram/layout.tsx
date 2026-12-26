import PlanGate from "@/components/billing/PlanGate";

export default function InstagramLayout({ children }: { children: React.ReactNode }) {
  return <PlanGate surface="/dashboard/channels/instagram">{children}</PlanGate>;
}
