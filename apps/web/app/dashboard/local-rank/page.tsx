"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import {
  fetchRankRuns,
  runRankGrid,
  type RankCompetitor,
  type RankPoint,
  type RankRun,
} from "@/lib/api-local-rank";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * The rank grid: a heatmap of where one location ranks on Maps from points
 * around itself. Green = top 3, amber = 4-10, coral = 11+, grey = not found
 * or failed. Every run is a paid sample (bounded by the month cap shown in
 * the controls), and the history keeps each run so the trend is visible.
 */

const COPY = {
  en: {
    eyebrow: "LOCAL VISIBILITY",
    title: "Rank grid",
    sub: "Where this location ranks on Google Maps around itself - not one number, a map of where you are visible.",
    location: "Location",
    keyword: "Keyword",
    keywordPh: "e.g. coffee shop, dentist near me",
    grid: "Grid",
    run: "Run grid",
    running: "Sampling…",
    searches: "{used} / {limit} searches this month",
    noLimit: "{used} searches this month",
    radius: "One search every ~{km} km around the location, {n} points.",
    avgRank: "Avg rank",
    top3: "Top 3",
    found: "Found",
    none: "–",
    official: "Official Places data",
    estimate: "Free Maps estimate",
    mixed: "Mixed sources",
    legendTop3: "Top 3",
    legendMid: "4-10",
    legendLow: "11+",
    legendMissing: "Not found",
    legendFailed: "Failed",
    centerCell: "Your location",
    competitors: "Competitor overlay",
    competitorNone: "Off",
    competitorHint:
      "Tracked external competitors from Benchmark. Select one to see their rank beside yours in each grid cell.",
    competitorNoData:
      "No tracked competitors yet. Refresh competitor peers in Benchmark to enable the overlay.",
    competitorMissing: "not top 20",
    history: "History",
    emptyTitle: "No grid yet",
    emptyBody: "Run your first grid to see where this location ranks around its neighbourhood.",
    pickKeyword: "Enter the keyword customers would search.",
    loadFail: "Could not load rank grids.",
    retry: "Retry",
    runFail: "The grid run failed.",
    noChannels: "No Google locations connected yet.",
    connect: "Connect Google first",
    infoEyebrow: "GOOD TO KNOW",
    infoTitle: "How to read this grid",
    infoIntro:
      "Each cell is one Google Maps search point around this branch for the keyword you ran. It answers: if a customer searches from there, where do you appear?",
    infoOrientation:
      "Top row = north, bottom row = south, left column = west, right column = east. The ringed center square is your branch. A number inside a square is your rank at that spot (e.g. 4 = 4th place there), not a column number.",
    compassNorth: "N",
    compassSouth: "S",
    compassWest: "W",
    compassEast: "E",
    areaTitle: "What 3×3, 5×5 and 7×7 mean",
    areaNote:
      "All three grids cover the same 6 km × 6 km square around the branch (3 km in each direction). A bigger grid adds more search points inside that same area for finer detail — it does not cover a larger radius.",
    points: "Search points",
    spacing: "Distance between points",
    cost: "Searches per run",
    bestFor: "Best for",
    kmUnit: "km",
    grid3Use: "Quick check",
    grid5Use: "Balanced default",
    grid7Use: "Detailed view",
    infoHowTitle: "How Sayvors searches each point",
    infoHowSteps: [
      "The grid is centered on the branch's map coordinates, then search points are spread around it.",
      "At each point we search the customer keyword (e.g. “website development”) with Google Places Text Search, biased to a circle around that point, and fetch the top 20 results.",
      "If Google Places is unavailable, we fall back to the free Google Maps endpoint and label the run Free Maps estimate. If both fail, the cell shows ✕.",
      "Your rank is the position of your branch's Place ID in that top-20 list. If it is not in the top 20, the cell is shown as not found (–).",
    ],
    infoMetricsTitle: "What the numbers mean",
    infoMetrics: [
      {
        label: "Avg rank",
        text: "Average position on the grid points where you were found (lower is better).",
      },
      {
        label: "Top 3",
        text: "Share of all grid points where you ranked 1–3.",
      },
      {
        label: "Found",
        text: "Share of all grid points where you appeared in the top 20.",
      },
    ],
    infoExample:
      "Example: in 5×5, the square directly right of center is 1.5 km east of the branch; the bottom-right corner is 3 km south and 3 km east. A 4 there means you rank #4 for customers searching from that corner.",
    infoCostNote:
      "Each point is one Google Places search. 3×3 uses 9, 5×5 uses 25, and 7×7 uses 49 from the monthly limit shown above.",
  },
  ar: {
    eyebrow: "الظهور المحلي",
    title: "شبكة الترتيب",
    sub: "أين يظهر هذا الموقع في بحث Google Maps حوله — ليس رقماً واحداً بل خريطة لما تراه منه.",
    location: "الموقع",
    keyword: "كلمة البحث",
    keywordPh: "مثال: مقهى، عيادة أسنان قريبة",
    grid: "الشبكة",
    run: "تشغيل الشبكة",
    running: "جارٍ أخذ العينات…",
    searches: "{used} / {limit} عملية بحث هذا الشهر",
    noLimit: "{used} عملية بحث هذا الشهر",
    radius: "بحث كل ~{km} كم حول الموقع، {n} نقطة.",
    avgRank: "متوسط الترتيب",
    top3: "أول 3",
    found: "ظهر",
    none: "–",
    official: "بيانات Places الرسمية",
    estimate: "تقدير Maps المجاني",
    mixed: "مصادر مختلطة",
    legendTop3: "أول 3",
    legendMid: "4-10",
    legendLow: "+11",
    legendMissing: "غير موجود",
    legendFailed: "فشل",
    centerCell: "موقعك",
    competitors: "طبقة المنافسين",
    competitorNone: "إيقاف",
    competitorHint:
      "المنافسون الخارجيون المحفوظون من المقارنة. اختر منافساً لرؤية ترتيبه بجانب ترتيبك في كل خلية.",
    competitorNoData:
      "لا يوجد منافسون محفوظون بعد. حدّث المنافسين من المقارنة لتفعيل الطبقة.",
    competitorMissing: "خارج أفضل 20",
    history: "السجل",
    emptyTitle: "لا توجد شبكة بعد",
    emptyBody: "شغّل أول شبكة لترى أين يظهر هذا الموقع حول منطقته.",
    pickKeyword: "اكتب الكلمة التي يب��ث بها العملاء.",
    loadFail: "تعذّر تحميل شبكات الترتيب.",
    retry: "إعادة المحاولة",
    runFail: "فشل تشغيل الشبكة.",
    noChannels: "لا توجد مواقع Google متصلة بعد.",
    connect: "اربط Google أولاً",
    infoEyebrow: "معلومات مفيدة",
    infoTitle: "كيف تقرأ هذه الشبكة",
    infoIntro:
      "كل خلية تمثل نقطة بحث واحدة في Google Maps حول هذا الفرع بالكلمة التي شغّلتها. الجواب: إذا بحث عميل من هناك، أين تظهر أنت؟",
    infoOrientation:
      "الصف العلوي = شمال، والصف السفلي = جنوب، والعمود الأيسر = غرب، والعمود الأيمن = شرق. الخلية المحدّدة بإطار في الوسط هي فرعك. الرقم داخل الخلية هو ترتيبك في ذلك الموقع (مثلاً 4 = المركز الرابع هناك)، وليس رقم العمود.",
    compassNorth: "شمال",
    compassSouth: "جنوب",
    compassWest: "غرب",
    compassEast: "شرق",
    areaTitle: "ماذا تعني 3×3 و5×5 و7×7",
    areaNote:
      "جميع الشبكات تغطي نفس المربع 6 كم × 6 كم حول الفرع (3 كم في كل اتجاه). الشبكة الأكبر تضيف نقاط بحث أكثر داخل نفس المساحة لترى تفاصيل أدق — ولا توسّع النطاق.",
    points: "نقاط البحث",
    spacing: "المسافة بين النقاط",
    cost: "عمليات البحث في التشغيل",
    bestFor: "الأفضل لـ",
    kmUnit: "كم",
    grid3Use: "فحص سريع",
    grid5Use: "فحص متوازن (الافتراضي)",
    grid7Use: "عرض تفصيلي",
    infoHowTitle: "كيف نبحث في كل نقطة",
    infoHowSteps: [
      "نضع مركز الشبكة على إحداثيات الفرع، ثم نوزّع نقاط البحث حوله.",
      "في كل نقطة نبحث بكلمة العميل (مثل «Website development») عبر Google Places Text Search مع تفضيل دائرة حول تلك النقطة، ونجلب أفضل 20 نتيجة.",
      "إذا لم يتوفر Google Places نستخدم نقطة نهاية Google Maps المجانية كبديل، ويظهر الشريط «تقدير Maps المجاني». إذا فشل الاثنان تظهر الخلية ✕.",
      "ترتيبك هو موضع Place ID الخاص بفرعك في قائمة النتائج العشرين؛ وإن لم يظهر ضمنها تظهر الخلية «غير موجود» (–).",
    ],
    infoMetricsTitle: "ماذا تعني الأرقام",
    infoMetrics: [
      {
        label: "متوسط الترتيب",
        text: "متوسط مواضعك في نقاط الشبكة التي ظهرت فيها فقط (الأقل أفضل).",
      },
      {
        label: "أول 3",
        text: "نسبة جميع نقاط الشبكة التي ظهرت فيها ضمن أول 3 نتائج.",
      },
      {
        label: "ظهر",
        text: "نسبة جميع نقاط الشبكة التي ظهرت فيها ضمن أفضل 20 نتيجة.",
      },
    ],
    infoExample:
      "مثال: في شبكة 5×5، الخلية التي على يمين المركز مباشرةً تبعد 1.5 كم شرق الفرع، والخلية في الزاوية السفلية اليمنى تبعد 3 كم جنوباً و3 كم شرقاً. وجود الرقم 4 هناك يعني أنك في المركز الرابع للعملاء الذين يبحثون من تلك الزاوية.",
    infoCostNote:
      "كل نقطة تساوي عملية بحث واحدة في Google Places: 3×3 = 9، و5×5 = 25، و7×7 = 49 من الحد الشهري بالأعلى.",
  },
} as const;

const GRID_GUIDE = [
  { size: "3×3", points: 9, spacing: "3", useKey: "grid3Use" },
  { size: "5×5", points: 25, spacing: "1.5", useKey: "grid5Use" },
  { size: "7×7", points: 49, spacing: "1", useKey: "grid7Use" },
] as const;

type Copy = (typeof COPY)["en"];

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

const CELL_TONE: Record<string, string> = {
  top3: "bg-[#3D1D6E] text-white",
  mid: "bg-[#B0338A] text-white",
  low: "bg-[#FF4F6E] text-[#14101F]",
  missing: "bg-ink/[0.06] text-ink/65 dark:bg-fog/[0.08] dark:text-fog/65",
};

function toneFor(point: RankPoint): keyof typeof CELL_TONE {
  if (point.error) return "missing";
  if (point.rank === null) return "missing";
  if (point.rank <= 3) return "top3";
  if (point.rank <= 10) return "mid";
  return "low";
}

function RankGridGuide({ copy }: { copy: Copy }) {
  return (
    <section
      aria-labelledby="rank-grid-info-title"
      className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-4 sm:p-5"
    >
      <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
        {copy.infoEyebrow}
      </p>
      <h2
        id="rank-grid-info-title"
        className="mt-1 text-[15px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[16px]"
      >
        {copy.infoTitle}
      </h2>
      <p className="mt-1 max-w-3xl text-[12px] leading-relaxed text-[var(--ui-ink-2)]">
        {copy.infoIntro}
      </p>
      <p className="mt-2 max-w-3xl rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
        {copy.infoOrientation}
      </p>

      <h3 className="mt-4 text-[12.5px] font-bold text-[var(--ui-text)]">
        {copy.areaTitle}
      </h3>
      <div className="mt-2 grid gap-2.5 sm:grid-cols-3">
        {GRID_GUIDE.map((item) => (
          <div
            key={item.size}
            className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3"
          >
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-[15px] font-bold text-[var(--ui-text)]">
                {item.size}
              </span>
              <span className="text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
                {item.useKey === "grid3Use"
                  ? copy.grid3Use
                  : item.useKey === "grid5Use"
                    ? copy.grid5Use
                    : copy.grid7Use}
              </span>
            </div>
            <dl className="mt-2 space-y-1 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[var(--ui-ink-2)]">{copy.points}</dt>
                <dd className="font-bold tabular-nums text-[var(--ui-text)]">
                  {item.points}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[var(--ui-ink-2)]">{copy.spacing}</dt>
                <dd className="font-bold tabular-nums text-[var(--ui-text)]">
                  {item.spacing} {copy.kmUnit}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[var(--ui-ink-2)]">{copy.cost}</dt>
                <dd className="font-bold tabular-nums text-[var(--ui-text)]">
                  {item.points}
                </dd>
              </div>
            </dl>
          </div>
        ))}
      </div>
      <p className="mt-2 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
        {copy.areaNote}
      </p>

      <div className="mt-4 grid gap-3 lg:grid-cols-2">
        <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
          <h3 className="text-[12.5px] font-bold text-[var(--ui-text)]">
            {copy.infoHowTitle}
          </h3>
          <ol className="mt-2 space-y-2">
            {copy.infoHowSteps.map((step, index) => (
              <li key={step} className="flex gap-2 text-[11.5px] leading-relaxed">
                <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-deep-violet text-[10.5px] font-bold text-white">
                  {index + 1}
                </span>
                <span className="text-[var(--ui-ink-2)]">{step}</span>
              </li>
            ))}
          </ol>
        </div>

        <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
          <h3 className="text-[12.5px] font-bold text-[var(--ui-text)]">
            {copy.infoMetricsTitle}
          </h3>
          <dl className="mt-2 space-y-2 text-[11.5px] leading-relaxed">
            {copy.infoMetrics.map((item) => (
              <div key={item.label}>
                <dt className="font-bold text-[var(--ui-text)]">{item.label}</dt>
                <dd className="mt-0.5 text-[var(--ui-ink-2)]">{item.text}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>

      <div className="mt-3 grid gap-2.5 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)] sm:grid-cols-2">
        <p>{copy.infoExample}</p>
        <p>{copy.infoCostNote}</p>
      </div>
    </section>
  );
}

function Heatmap({
  run,
  copy,
  competitor,
}: {
  run: RankRun;
  copy: Copy;
  competitor?: RankCompetitor | null;
}) {
  const centerIndex = Math.floor(run.grid_size / 2);
  return (
    <div className="mx-auto max-w-[460px]">
      <div
        aria-hidden="true"
        className="mb-1 flex justify-center text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--ui-ink-2)]"
      >
        {copy.compassNorth}
      </div>
      <div className="flex items-center gap-1.5">
        <span
          aria-hidden="true"
          className="shrink-0 text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]"
        >
          {copy.compassWest}
        </span>
      <div
        className="grid min-w-0 flex-1 gap-1"
        style={{ gridTemplateColumns: `repeat(${run.grid_size}, minmax(0, 1fr))` }}
        role="img"
        aria-label={`${copy.title}: ${run.keyword}`}
      >
        {run.points.map((point) => {
          const tone = toneFor(point);
          const isCenter =
            point.row === centerIndex && point.col === centerIndex;
          const competitorRank = competitor
            ? point.competitor_ranks?.[competitor.place_id]
            : undefined;
          const baseTitle = point.error
            ? `${copy.legendFailed}: ${point.error}`
            : point.rank
              ? `#${point.rank}`
              : copy.legendMissing;
          const title = competitor
            ? `${baseTitle} · ${competitor.name}: ${
                competitorRank ? `#${competitorRank}` : copy.competitorMissing
              }`
            : baseTitle;
          return (
            <div
              key={`${point.row}-${point.col}`}
              title={title}
              className={`relative flex aspect-square items-center justify-center rounded-[8px] text-[12px] font-bold tabular-nums transition ${CELL_TONE[tone]} ${
                isCenter ? "ring-2 ring-deep-violet ring-offset-1 dark:ring-offset-ink" : ""
              }`}
            >
              {point.error ? "✕" : point.rank ?? "–"}
              {competitor && (
                <span
                  aria-hidden="true"
                  className="absolute end-0.5 top-0.5 rounded-[3px] bg-ink/75 px-1 text-[8.5px] font-bold leading-[1.35] text-white"
                >
                  {competitorRank ? `#${competitorRank}` : "–"}
                </span>
              )}
            </div>
          );
        })}
      </div>
        <span
          aria-hidden="true"
          className="shrink-0 text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]"
        >
          {copy.compassEast}
        </span>
      </div>
      <div
        aria-hidden="true"
        className="mt-1 flex justify-center text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--ui-ink-2)]"
      >
        {copy.compassSouth}
      </div>
      <div className="mt-3 flex flex-wrap items-center justify-center gap-2 text-[10.5px] font-semibold text-ink/65 dark:text-fog/65">
        {[
          { tone: "top3", label: copy.legendTop3 },
          { tone: "mid", label: copy.legendMid },
          { tone: "low", label: copy.legendLow },
          { tone: "missing", label: copy.legendMissing },
        ].map((item) => (
          <span key={item.tone} className="inline-flex items-center gap-1.5">
            <span aria-hidden className={`h-2.5 w-2.5 rounded-[3px] ${CELL_TONE[item.tone].split(" ")[0]}`} />
            {item.label}
          </span>
        ))}
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden className="h-2.5 w-2.5 rounded-[3px] ring-2 ring-deep-violet" />
          {copy.centerCell}
        </span>
      </div>
    </div>
  );
}

export default function LocalRankPage() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"] as Copy;
  const queryClient = useQueryClient();
  const [channelId, setChannelId] = useState("");
  const [keyword, setKeyword] = useState("");
  const [gridSize, setGridSize] = useState(5);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [competitorId, setCompetitorId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const channelsQuery = useQuery({
    queryKey: ["rank-channels"],
    queryFn: async () => {
      const data = await apiFetch("/api/v1/channels?limit=100");
      return ((data.channels ?? []) as { id: string; display_name: string | null; platform: string }[])
        .filter((c) => c.platform === "google_reviews");
    },
  });
  const channels = channelsQuery.data ?? [];

  useEffect(() => {
    if (!channelId && channels.length > 0) setChannelId(channels[0].id);
  }, [channels, channelId]);

  const runsQuery = useQuery({
    queryKey: ["rank-runs", channelId],
    queryFn: () => fetchRankRuns(channelId),
    enabled: !!channelId,
  });
  const runs = runsQuery.data?.items ?? [];
  const run = runs.find((r) => r.id === selectedRunId) ?? runs[0] ?? null;
  const competitors = run?.competitors ?? [];
  const activeCompetitor =
    competitors.find((c) => c.place_id === competitorId) ?? null;

  useEffect(() => {
    setCompetitorId(null);
  }, [run?.id]);
  useEffect(() => {
    if (competitorId && !competitors.some((c) => c.place_id === competitorId)) {
      setCompetitorId(null);
    }
  }, [competitorId, competitors]);

  const runMutation = useMutation({
    mutationFn: runRankGrid,
    onSuccess: (created) => {
      setError(null);
      setSelectedRunId(created.id);
      void queryClient.invalidateQueries({ queryKey: ["rank-runs", channelId] });
    },
    onError: (e) =>
      setError(
        `${copy.runFail} ${e instanceof Error ? e.message : ""}`.trim(),
      ),
  });

  const start = () => {
    if (!channelId || !keyword.trim()) {
      setError(copy.pickKeyword);
      return;
    }
    setError(null);
    runMutation.mutate({ channel_id: channelId, keyword: keyword.trim(), grid_size: gridSize });
  };

  const monthLimit = runsQuery.data?.month_limit ?? 0;
  const monthUsed = runsQuery.data?.month_requests ?? 0;
  const spacingKm = run ? ((2 * run.radius_m) / Math.max(1, run.grid_size - 1) / 1000).toFixed(1) : null;

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="mx-auto w-full max-w-5xl space-y-4 p-3 sm:p-6">
        <div>
          <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
            {copy.eyebrow}
          </p>
          <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[24px]">
            {copy.title}
          </h1>
          <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:text-[13px]">
            {copy.sub}
          </p>
        </div>

        {channelsQuery.isPending ? null : channels.length === 0 ? (
          <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] p-8 text-center">
            <p className="text-[14px] font-semibold text-[var(--ui-text)]">{copy.noChannels}</p>
            <Link
              href="/dashboard/channels"
              className="mt-3 inline-block rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-semibold text-white"
            >
              {copy.connect}
            </Link>
          </div>
        ) : (
          <>
            {/* Controls: one sample = grid x grid searches, capped per month. */}
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
              <div className="grid gap-2.5 sm:grid-cols-[minmax(0,1.2fr)_minmax(0,1.4fr)_auto_auto] sm:items-end">
                <label className="block">
                  <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                    {copy.location}
                  </span>
                  <select
                    value={channelId}
                    onChange={(e) => {
                      setChannelId(e.target.value);
                      setSelectedRunId(null);
                    }}
                    className="h-9 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-semibold text-[var(--ui-text)] outline-none"
                  >
                    {channels.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.display_name ?? c.id.slice(0, 8)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                    {copy.keyword}
                  </span>
                  <input
                    value={keyword}
                    onChange={(e) => setKeyword(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") start();
                    }}
                    placeholder={copy.keywordPh}
                    maxLength={120}
                    className="h-9 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] text-[var(--ui-text)] outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-line-strong)]"
                  />
                </label>
                <div role="group" aria-label={copy.grid} className="flex h-9 items-center gap-0.5 rounded-[8px] border border-[var(--ui-line)] p-0.5">
                  {(runsQuery.data?.grid_sizes ?? [3, 5, 7]).map((n) => (
                    <button
                      key={n}
                      type="button"
                      onClick={() => setGridSize(n)}
                      aria-pressed={gridSize === n}
                      className={`h-full rounded-[6px] px-2.5 text-[11px] font-bold transition ${
                        gridSize === n
                          ? "bg-deep-violet text-white"
                          : "text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
                      }`}
                    >
                      {n}×{n}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={start}
                  disabled={runMutation.isPending || !channelId}
                  className="h-9 rounded-[8px] bg-deep-violet px-4 text-[12px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-50"
                >
                  {runMutation.isPending ? copy.running : copy.run}
                </button>
              </div>
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ui-ink-2)]">
                <span>
                  {monthLimit > 0
                    ? fill(copy.searches, { used: monthUsed, limit: monthLimit })
                    : fill(copy.noLimit, { used: monthUsed })}
                </span>
                {run && spacingKm && (
                  <span>
                    {fill(copy.radius, {
                      km: spacingKm,
                      n: run.grid_size * run.grid_size,
                    })}
                  </span>
                )}
              </div>
            </div>

            {error && (
              <p role="alert" className="rounded-[8px] bg-red-50 px-3 py-2 text-[12px] text-red-600 ring-1 ring-red-200">
                {error}
              </p>
            )}

            {runsQuery.isPending ? (
              <div className="grid gap-3 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
                <div className="h-80 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" aria-hidden />
                <div className="h-80 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" aria-hidden />
              </div>
            ) : runsQuery.isError ? (
              <div className="rounded-[8px] bg-red-50 px-3 py-2.5 text-[12px] text-red-600 ring-1 ring-red-200">
                {copy.loadFail}{" "}
                <button type="button" onClick={() => void runsQuery.refetch()} className="font-bold underline">
                  {copy.retry}
                </button>
              </div>
            ) : runs.length === 0 ? (
              <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] p-8 text-center">
                <p className="text-[14px] font-semibold text-[var(--ui-text)]">{copy.emptyTitle}</p>
                <p className="mx-auto mt-1 max-w-sm text-[12px] leading-5 text-[var(--ui-ink-2)]">
                  {copy.emptyBody}
                </p>
              </div>
            ) : run ? (
              <div className="grid gap-3 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
                {/* The heatmap is the product: where you are visible. */}
                <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-[14px] font-bold text-[var(--ui-text)]">
                        {run.keyword}
                      </p>
                      <p className="text-[11px] text-[var(--ui-ink-2)]">
                        {run.created_at
                          ? new Date(run.created_at).toLocaleString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
                              dateStyle: "medium",
                              timeStyle: "short",
                            })
                          : ""}
                      </p>
                    </div>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
                        run.source === "places"
                          ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                          : run.source === "boq"
                            ? "bg-amber-50 text-amber-700 ring-1 ring-amber-200"
                            : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
                      }`}
                      title={
                        run.source === "places"
                          ? copy.official
                          : run.source === "boq"
                            ? copy.estimate
                            : copy.mixed
                      }
                    >
                      {run.source === "places" ? copy.official : run.source === "boq" ? copy.estimate : copy.mixed}
                    </span>
                  </div>

                  <dl className="mt-3 grid grid-cols-3 gap-2">
                    {[
                      { label: copy.avgRank, value: run.avg_rank === null ? copy.none : `#${run.avg_rank}` },
                      { label: copy.top3, value: run.top3_share === null ? copy.none : `${Math.round(run.top3_share * 100)}%` },
                      { label: copy.found, value: run.found_share === null ? copy.none : `${Math.round(run.found_share * 100)}%` },
                    ].map((s) => (
                      <div key={s.label} className="rounded-[8px] bg-[var(--ui-sunken)] px-2 py-2 text-center">
                        <dt className="text-[9px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                          {s.label}
                        </dt>
                        <dd className="mt-0.5 text-[16px] font-bold tabular-nums text-[var(--ui-text)]">
                          {s.value}
                        </dd>
                      </div>
                    ))}
                  </dl>

                  <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] p-2.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="me-1 text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                        {copy.competitors}
                      </span>
                      {competitors.length === 0 ? (
                        <span className="text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                          {copy.competitorNoData}
                        </span>
                      ) : (
                        <>
                          <button
                            type="button"
                            onClick={() => setCompetitorId(null)}
                            aria-pressed={activeCompetitor === null}
                            className={`rounded-[6px] border px-2 py-1 text-[10.5px] font-semibold transition ${
                              activeCompetitor === null
                                ? "border-deep-violet bg-deep-violet text-white"
                                : "border-[var(--ui-line)] text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
                            }`}
                          >
                            {copy.competitorNone}
                          </button>
                          {competitors.map((c) => (
                            <button
                              key={c.place_id}
                              type="button"
                              onClick={() => setCompetitorId(c.place_id)}
                              aria-pressed={activeCompetitor?.place_id === c.place_id}
                              className={`max-w-[180px] truncate rounded-[6px] border px-2 py-1 text-[10.5px] font-semibold transition ${
                                activeCompetitor?.place_id === c.place_id
                                  ? "border-deep-violet bg-deep-violet text-white"
                                  : "border-[var(--ui-line)] text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
                              }`}
                            >
                              {c.name}
                            </button>
                          ))}
                        </>
                      )}
                    </div>
                    {competitors.length > 0 && (
                      <p className="mt-1.5 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]">
                        {copy.competitorHint}
                      </p>
                    )}
                  </div>

                  <div className="mt-4">
                    <Heatmap run={run} copy={copy} competitor={activeCompetitor} />
                  </div>
                </section>

                {/* History: every run is kept, so progress is visible. */}
                <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
                  <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--ui-ink-2)]">
                    {copy.history}
                  </p>
                  <ul className="mt-2 divide-y divide-[var(--ui-line)]">
                    {runs.slice(0, 12).map((r) => (
                      <li key={r.id}>
                        <button
                          type="button"
                          onClick={() => setSelectedRunId(r.id)}
                          aria-pressed={run.id === r.id}
                          className={`flex w-full items-center gap-2 py-2 text-start transition ${
                            run.id === r.id ? "opacity-100" : "opacity-70 hover:opacity-100"
                          }`}
                        >
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-[12px] font-semibold text-[var(--ui-text)]">
                              {r.keyword}
                            </span>
                            <span className="block text-[10.5px] text-[var(--ui-ink-2)]">
                              {r.grid_size}×{r.grid_size} ·{" "}
                              {r.created_at
                                ? new Date(r.created_at).toLocaleDateString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US")
                                : ""}
                            </span>
                          </span>
                          <span className="shrink-0 text-end">
                            <span className="block text-[12px] font-bold tabular-nums text-[var(--ui-text)]">
                              {r.avg_rank === null ? copy.none : `#${r.avg_rank}`}
                            </span>
                            <span className="block text-[10px] text-[var(--ui-ink-2)]">
                              {r.top3_share === null ? "" : `${Math.round(r.top3_share * 100)}% ${copy.legendTop3}`}
                            </span>
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              </div>
            ) : null}
          </>
        )}

        <RankGridGuide copy={copy} />
      </div>
    </div>
  );
}
