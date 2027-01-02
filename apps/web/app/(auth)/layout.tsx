import Image from "next/image";
import Link from "next/link";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-screen bg-fog font-sans text-ink">
      {/* Left brand panel */}
      <aside className="relative hidden w-[42%] overflow-hidden bg-ink lg:flex">
        {/* Gradient orbs — softer */}
        <div className="pointer-events-none absolute inset-0">
          <div className="absolute -left-32 -top-32 h-[500px] w-[500px] rounded-full bg-deep-violet/40 blur-[140px]" />
          <div className="absolute -bottom-40 right-0 h-[450px] w-[450px] rounded-full bg-magenta/25 blur-[120px]" />
          <div className="absolute bottom-1/3 left-1/3 h-[300px] w-[300px] rounded-full bg-coral/15 blur-[100px]" />
        </div>

        <div className="relative z-10 flex flex-1 flex-col p-10 xl:p-12">
          {/* Logo */}
          <Link href="https://sayvors.com" className="mb-12 inline-flex w-fit items-center opacity-90 transition-opacity hover:opacity-100">
            <Image src="/Sayvors_Wordmark_Dark.png" alt="Sayvors" width={160} height={28} className="h-7 w-auto" />
          </Link>

          {/* Real dashboard preview with sample data */}
          <div className="mb-auto flex justify-center">
            <div className="relative w-full max-w-[400px] overflow-hidden rounded-[10px] border border-white/15 bg-white shadow-2xl">
              <Image
                src="/auth-dashboard.png"
                alt="Sayvors dashboard showing sample reviews, rating and posts data"
                width={1160}
                height={1106}
                loading="eager"
                priority
                sizes="(max-width: 1024px) 0px, 42vw"
                className="block h-auto w-full"
              />
            </div>
          </div>

          {/* Hero promise */}
          <div className="mt-8">
            <p className="mb-3 inline-flex items-center gap-1.5 rounded-none border border-white/10 bg-white/[0.05] px-3 py-1 text-[10px] font-bold uppercase tracking-[0.14em] text-white/60">
              <span className="h-1.5 w-1.5 rounded-full bg-coral" aria-hidden />
              For multi-branch brands
            </p>
            <h1
              className="text-[2rem] font-bold leading-[1.15] tracking-tight text-white"
              style={{ color: "#ffffff" }}
            >
              Every branch.
              <br />
              One voice.
            </h1>
            <p className="mt-3 max-w-sm text-[14px] leading-relaxed text-white/60">
              Sayvors controls, protects and grows every branch&rsquo;s presence on Google Maps and Google reviews.
            </p>
          </div>
        </div>
      </aside>

      {/* Right form area */}
      <main className="relative flex flex-1 items-center justify-center px-6 py-16 sm:py-10">
        {/* Top bar: mobile shows logo + Home apart; desktop shows Home only
            (the brand panel already carries the logo on the left). */}
        <div className="absolute inset-x-6 top-6 z-10 flex items-center justify-between gap-4">
          <div className="flex min-w-0 items-center lg:hidden">
            <Image src="/Sayvors_Wordmark_Light.png" alt="Sayvors" width={160} height={28} className="h-7 w-auto" />
          </div>
          <Link
            href="https://sayvors.com"
            className="inline-flex shrink-0 items-center gap-1.5 text-[13px] font-medium text-ink/65 transition-colors duration-200 hover:text-ink/60 lg:mr-auto"
          >
            <svg viewBox="0 0 16 16" fill="currentColor" className="h-3.5 w-3.5" aria-hidden>
              <path fillRule="evenodd" d="M12 8a.75.75 0 01-.75.75H5.56l2.22 2.22a.75.75 0 11-1.06 1.06l-3.5-3.5a.75.75 0 010-1.06l3.5-3.5a.75.75 0 011.06 1.06L5.56 7.25h5.69A.75.75 0 0112 8z" clipRule="evenodd" />
            </svg>
            Home
          </Link>
        </div>

        <div className="w-full max-w-[380px]">
          {children}
        </div>
      </main>
    </div>
  );
}
