/** Tour scripts: one short getting-started path, plus a tour per page. */

export interface TourStep {
  /** Page the anchor lives on. */
  route: string;
  /** `[data-tour=…]` selector; null renders a centered popover. */
  selector: string | null;
  title: string;
  body: string;
}

const PAGE_GUIDE_STEP = (route: string): TourStep => ({
  route,
  selector: '[data-tour="page-guide"]',
  title: "Need more help?",
  body: "The page guide gives you a one-line reminder, the full guide, and a direct line to Ask Sayvors — without leaving this page.",
});

function pageTour(
  route: string,
  title: string,
  intro: string,
  actionSelector: string,
  actionTitle: string,
  actionBody: string,
): TourStep[] {
  return [
    { route, selector: "main h1", title, body: intro },
    { route, selector: actionSelector, title: actionTitle, body: actionBody },
    PAGE_GUIDE_STEP(route),
  ];
}

export const GETTING_STARTED_TOUR: TourStep[] = [
  {
    route: "/dashboard",
    selector: '[data-tour="nav-connect"]',
    title: "Connect — link your business",
    body: "This is Connect, where Sayvors links to your Google Business Profile. Everything starts here.",
  },
  {
    route: "/dashboard/channels",
    selector: '[data-tour="connect-location"]',
    title: "Connect your Google location",
    body: "Link the listing so Sayvors can read and reply to its reviews. Use the Google account that owns or manages the location.",
  },
  {
    route: "/dashboard/locations",
    selector: '[data-tour="add-location"]',
    title: "Locations — your business hub",
    body: "Profile, hours, services, phone, website and verification live here. Switch locations above to manage each one.",
  },
  {
    route: "/dashboard/verification",
    selector: "main h1",
    title: "Verification — Google decides",
    body: "Google offers the eligible method: Instant, SMS, email, phone or postcard. If only Instant appears, that is Google's only method; if it fails, refresh or continue in Google Business Profile. Video is only inside Business Profile.",
  },
  {
    route: "/dashboard/reviews",
    selector: '[data-tour="reviews-header"]',
    title: "Reviews — read & respond",
    body: "Every review lands here. AI drafts replies for you — read, edit, or approve and publish to Google.",
  },
  {
    route: "/dashboard",
    selector: '[data-tour="attention"]',
    title: "Needs attention",
    body: "The dashboard pins exactly what needs you: replies waiting for approval and anything that failed. When this says All clear, you're done.",
  },
];

export const PAGE_TOURS: Record<string, TourStep[]> = {
  "/dashboard": pageTour(
    "/dashboard",
    "Dashboard",
    "A live snapshot of reviews, leads, posts and what needs attention.",
    '[data-tour="attention"]',
    "What needs you",
    "This card is the work queue: replies waiting for approval and failed jobs. Clear it first.",
  ),
  "/dashboard/analytics": pageTour(
    "/dashboard/analytics",
    "Analytics",
    "See how reviews, leads and posts are trending over time.",
    "main",
    "Read the trend",
    "Use the date range to compare periods. Spikes and drops point to what to fix or repeat.",
  ),
  "/dashboard/benchmark": pageTour(
    "/dashboard/benchmark",
    "Benchmark",
    "Compare your locations with peers using public review data.",
    "main",
    "Compare and research",
    "Pick competitors, compare ratings and review velocity, then use deep research only when you need the extra detail — it uses AI credit.",
  ),
  "/dashboard/ai-visibility": pageTour(
    "/dashboard/ai-visibility",
    "AI Visibility",
    "Check whether AI search tools mention your business and which sources they cite.",
    "main",
    "Prompts and runs",
    "Start with the prompt library, then run a check. Evidence shows where an AI answer came from.",
  ),
  "/dashboard/channels": pageTour(
    "/dashboard/channels",
    "Channels",
    "Connect Google, WhatsApp, Instagram or Facebook. Each channel has its own permissions.",
    '[data-tour="connect-location"]',
    "Connect your location",
    "Use the Google account that owns or manages the listing. For Meta, the app must be approved for the permissions you request.",
  ),
  "/dashboard/channels/inbox": pageTour(
    "/dashboard/channels/inbox",
    "Inbox",
    "Reply to WhatsApp, Instagram and Facebook messages in one place.",
    "main",
    "Drafts wait for you",
    "AI replies are drafts until approved, unless auto-reply is enabled for that channel. The thread keeps the customer context.",
  ),
  "/dashboard/locations": pageTour(
    "/dashboard/locations",
    "Locations",
    "Manage Google locations, profile fields, groups and verification.",
    '[data-tour="add-location"]',
    "Add or switch locations",
    "Create a new location here, or switch between connected branches. Verified means Google has confirmed the listing.",
  ),
  "/dashboard/locations/new": pageTour(
    "/dashboard/locations/new",
    "Create a location",
    "Sayvors checks for duplicates, validates the category and address, then creates the location.",
    "main",
    "Address and map pin",
    "If the map is unavailable, paste a Google Maps link or coordinates. The step shows exactly where to copy the URL.",
  ),
  "/dashboard/verification": pageTour(
    "/dashboard/verification",
    "Verification",
    "Google decides which verification methods are eligible for each location.",
    "main",
    "Only what Google offers",
    "If only Instant appears, that is the only eligible method — Sayvors cannot force SMS or email. If Instant fails, refresh; Google may offer another method or require Business Profile.",
  ),
  "/dashboard/posts-media": pageTour(
    "/dashboard/posts-media",
    "Posts & Media",
    "Draft, schedule and publish Google posts, with media in one library.",
    "main",
    "Compose and schedule",
    "Posts publish in the location's local timezone. Schedule ahead so the publisher can pick them up.",
  ),
  "/dashboard/customers": pageTour(
    "/dashboard/customers",
    "Customers",
    "Everyone who messaged or reviewed you, with lead status.",
    "main",
    "Filter and follow up",
    "Use lead status and filters to find who needs a reply, a quote or a follow-up.",
  ),
  "/dashboard/reviews": pageTour(
    "/dashboard/reviews",
    "Reviews",
    "Read reviews, draft AI replies and publish approved responses to Google.",
    '[data-tour="reviews-header"]',
    "Reply workflow",
    "AI drafts are editable. Approve to publish, regenerate for a different tone, or send a complaint to the issue queue.",
  ),
  "/dashboard/databank": pageTour(
    "/dashboard/databank",
    "Databank",
    "Upload business knowledge so AI answers from your facts.",
    "main",
    "Add your sources",
    "Upload documents or connect a table. The more accurate the source, the better the AI answers.",
  ),
  "/dashboard/memory": pageTour(
    "/dashboard/memory",
    "Memory",
    "Review lessons the AI learned from conversations.",
    "main",
    "Approve what sticks",
    "Approve useful lessons and reject bad ones. Memory is scoped to the business it belongs to.",
  ),
  "/dashboard/billing": pageTour(
    "/dashboard/billing",
    "Billing",
    "AI credit, top-ups, plan and usage in one place.",
    "main",
    "Know what is left",
    "Check the balance before a large research run. Plan limits and included credit are shown before you upgrade.",
  ),
  "/dashboard/usage": pageTour(
    "/dashboard/usage",
    "Usage",
    "Token, message and AI usage over time.",
    "main",
    "Metering",
    "Use the range selector to see what is driving spend — messages, research or replies.",
  ),
  "/dashboard/team": pageTour(
    "/dashboard/team",
    "Team",
    "Invite teammates and set their permissions.",
    "main",
    "Access control",
    "Invite by email and choose a role. Roles decide which pages and actions a teammate can use.",
  ),
  "/dashboard/settings": pageTour(
    "/dashboard/settings",
    "Settings",
    "Workspace preferences, language and account settings.",
    "main",
    "Preferences",
    "Change the workspace name, language and notification preferences here.",
  ),
  "/dashboard/profile": pageTour(
    "/dashboard/profile",
    "Profile",
    "Your profile, photo and account security.",
    "main",
    "Account and sessions",
    "Update your details, manage active sessions, and review security settings.",
  ),
  "/dashboard/plans": pageTour(
    "/dashboard/plans",
    "Plans",
    "Compare plans, limits and features.",
    "main",
    "Choose by limits",
    "Check locations, channels, team members and monthly AI research before upgrading.",
  ),
  "/dashboard/outbox": pageTour(
    "/dashboard/outbox",
    "Outbox",
    "Outgoing email and message delivery status.",
    "main",
    "Delivery status",
    "Failed deliveries show their reason here; retry or fix the recipient.",
  ),
  "/dashboard/issues": pageTour(
    "/dashboard/issues",
    "Issues",
    "Open issues and tasks that need a human.",
    "main",
    "Work queue",
    "Triage by severity and owner. Closing an issue removes it from the dashboard's attention card.",
  ),
};

const PAGE_TOUR_PATHS = Object.keys(PAGE_TOURS).sort(
  (a, b) => b.length - a.length,
);

export function pageTourFor(pathname: string): TourStep[] | null {
  if (pathname === "/dashboard/help") return null;
  if (pathname === "/dashboard") return PAGE_TOURS["/dashboard"] ?? null;
  const key = PAGE_TOUR_PATHS.find(
    (path) =>
      path !== "/dashboard" &&
      (pathname === path || pathname.startsWith(`${path}/`)),
  );
  return key ? PAGE_TOURS[key] : null;
}
