import { NextResponse, type NextRequest } from "next/server";

/**
 * Public short review link: /r/<code> -> the business's WhatsApp chat.
 *
 * The code is printed in a Google review reply, so this route is opened by
 * strangers with no session. It asks the API where the code points and only
 * ever redirects to WhatsApp: the API answer is validated here so a bad or
 * compromised response can never turn this into an open redirect.
 *
 * A code that no longer resolves (unknown, or the tenant removed WhatsApp)
 * falls back to the home page rather than a dead 404 in front of a customer.
 */
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// In production the web app talks to the API origin directly; in dev the
// local API target keeps this from looping through the public tunnel.
const API_BASE = (
  process.env.API_PROXY_TARGET ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://127.0.0.1:8000"
).replace(/\/$/, "");

// https, wa.me, a digits-only number, and at most the prefill param.
const WHATSAPP_URL = /^https:\/\/wa\.me\/\d{6,20}(?:\?text=[A-Za-z0-9_%.-]+)?$/;

export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ code: string }> },
) {
  const { code } = await params;
  const home = new URL("/", request.url);

  try {
    const res = await fetch(
      `${API_BASE}/api/v1/public/handoff/${encodeURIComponent(code)}`,
      { cache: "no-store" },
    );
    if (res.ok) {
      const data = (await res.json()) as { url?: unknown };
      if (typeof data.url === "string" && WHATSAPP_URL.test(data.url)) {
        return NextResponse.redirect(data.url, 302);
      }
    }
  } catch {
    // Network/API failure: fall through to the home page. The customer can
    // still find the business; a stack trace helps nobody.
  }
  return NextResponse.redirect(home, 302);
}
