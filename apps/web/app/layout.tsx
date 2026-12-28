import type { Metadata } from "next";
import { IBM_Plex_Sans_Arabic, Inter, Sora } from "next/font/google";
import "./globals.css";
import { AuthProvider } from "@/lib/auth-context";
import QueryProvider from "@/components/QueryProvider";
import JobProgressProvider from "@/components/jobs/JobProgressProvider";
import WebVitalsReporter from "@/components/WebVitalsReporter";

// Body copy, tables and forms use Inter. Sora is reserved for page titles and
// key figures (it sets ~10% wider, so it does not belong in dense body text).
const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  display: "swap",
  // We set font-family ourselves in globals.css and list an Arabic font next
  // to Inter, so Next's metric-matched auto fallback is dead CSS that only
  // adds weight. The real fallback (Plex Arabic) is declared below.
  adjustFontFallback: false,
});

const sora = Sora({
  variable: "--font-sora",
  subsets: ["latin"],
  display: "swap",
  adjustFontFallback: false,
});

// Neither Inter nor Sora ships Arabic glyphs, so without this the browser
// silently substitutes a system font and Arabic text renders in a fallback
// face. Listed after the Latin fonts in each stack, so Latin/figures use
// Inter or Sora while Arabic always uses Plex Arabic.
const plexArabic = IBM_Plex_Sans_Arabic({
  variable: "--font-arabic",
  subsets: ["arabic"],
  weight: ["400", "500", "600", "700"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "Sayvors",
  description: "EVERY LINE. ONE VOICE",
  icons: {
    icon: [
      { url: "/favicon.ico", sizes: "any" },
      { url: "/favicon-16x16.png", type: "image/png", sizes: "16x16" },
      { url: "/favicon-32x32.png", type: "image/png", sizes: "32x32" },
      { url: "/icon-192.png", type: "image/png", sizes: "192x192" },
      { url: "/icon-512.png", type: "image/png", sizes: "512x512" },
    ],
    apple: [{ url: "/apple-touch-icon.png", sizes: "180x180", type: "image/png" }],
  },
};

// Nonce-based CSP (see apps/web/middleware.ts) requires every page to be
// dynamically rendered so Next.js can inject the per-request nonce into its
// inline bootstrap scripts at request time. Without this, strict-dynamic
// blocks every inline script and the page renders with dead JS — forms
// never hydrate, login/signup fail silently.
export const dynamic = "force-dynamic";

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      // I18nProvider syncs lang/dir to the chosen locale on the client; the
      // initial values match DEFAULT_LOCALE so first paint is correct for the
      // common case and there is no hydration mismatch.
      lang="en"
      dir="ltr"
      className={`${inter.variable} ${sora.variable} ${plexArabic.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">
        <AuthProvider>
          <QueryProvider>
            <JobProgressProvider>{children}</JobProgressProvider>
          </QueryProvider>
          <WebVitalsReporter />
        </AuthProvider>
      </body>
    </html>
  );
}
