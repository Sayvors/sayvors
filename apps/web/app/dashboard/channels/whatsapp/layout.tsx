import PlanGate from "@/components/billing/PlanGate";

export default function WhatsAppLayout({ children }: { children: React.ReactNode }) {
  return <PlanGate surface="/dashboard/channels/whatsapp">{children}</PlanGate>;
}
