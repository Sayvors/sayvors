import { redirect } from "next/navigation";

// AI Visibility is hidden from the product UI. The route is kept (so any
// deep link or bookmark lands somewhere sensible) but redirects to the
// dashboard instead of rendering the page.
export default function Page() {
  redirect("/dashboard");
}
