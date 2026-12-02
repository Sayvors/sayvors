import { redirect } from "next/navigation";

export default function GrowthPage() {
  redirect("/dashboard/analytics?tab=growth");
}