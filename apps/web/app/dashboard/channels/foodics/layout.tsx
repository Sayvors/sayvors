import PlanGate from "@/components/billing/PlanGate";

export default function FoodicsLayout({ children }: { children: React.ReactNode }) {
  return <PlanGate surface="/dashboard/channels/foodics">{children}</PlanGate>;
}
