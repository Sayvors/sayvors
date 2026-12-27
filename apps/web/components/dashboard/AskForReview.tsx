"use client";

import { useEffect, useMemo, useState } from "react";
import Image from "next/image";
import { apiFetch } from "@/lib/api-rag";
import {
  markReviewRequestFailed,
  recordReviewRequest,
} from "@/lib/api-analytics";
import { sendInboxMessage } from "@/lib/api-inbox";
import { copyToClipboard } from "@/lib/clipboard";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { useFeatureEnabled } from "@/lib/use-feature";
import { useI18n } from "@/lib/i18n/I18nProvider";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

type ReviewChannel = "whatsapp" | "contacts" | "email";
type PlatformTab = "all" | "whatsapp" | "instagram" | "facebook";

interface PlatformContact {
  id: string;
  platform: string;
  name: string;
  number: string;
  handleKey: string;
  channelId: string;
  avatarUrl: string | null;
}

interface BusinessProfile {
  id: string;
  name: string;
  reviewUrl: string;
  reviewLink: string | null;
}

interface ContactGroup {
  id: string;
  name: string;
  contactIds: string[];
}

// Real contacts come from the inbox: every customer with a conversation on
// WhatsApp, Instagram or Messenger shows up here.
const CONTACT_PLATFORMS = ["whatsapp", "instagram", "facebook"];

const REVIEW_MESSAGE = "Hi! We hope you enjoyed your experience with us. Would you mind leaving us a quick review? It really helps our business grow. Thank you!";

const PLATFORM_META: Record<string, { label: string; color: string; bg: string }> = {
  whatsapp: { label: "WhatsApp", color: "text-emerald-600", bg: "bg-emerald/10" },
  instagram: { label: "Instagram", color: "text-pink-600", bg: "bg-pink/10" },
  facebook: { label: "Messenger", color: "text-blue-600", bg: "bg-blue/10" },
};

export default function AskForReview() {
  const { t, locale, dir } = useI18n();
  const a = t.reviews.ask;
  const reviewRequestsAllowed = useFeatureEnabled("review_requests");
  const fmt = (n: number) => new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
  const [businesses, setBusinesses] = useState<BusinessProfile[]>([]);
  const [groups, setGroups] = useState<ContactGroup[]>(() => {
    try {
      const raw = typeof window !== "undefined" ? localStorage.getItem("sayvors.contactGroups") : null;
      return raw ? (JSON.parse(raw) as ContactGroup[]) : [];
    } catch {
      return [];
    }
  });
  const [newGroupName, setNewGroupName] = useState("");
  const [activeChannel, setActiveChannel] = useState<ReviewChannel | null>(null);
  const [phoneNumber, setPhoneNumber] = useState("");
  const [phoneName, setPhoneName] = useState("");
  const [sendBusy, setSendBusy] = useState(false);
  const [sendMsg, setSendMsg] = useState<string | null>(null);
  const [selectedContactIds, setSelectedContactIds] = useState<Set<string>>(new Set());
  const [selectedBusinessIds, setSelectedBusinessIds] = useState<Set<string>>(new Set());
  const [linkCopied, setLinkCopied] = useState(false);
  const [linkError, setLinkError] = useState<string | null>(null);
  const [platformTab, setPlatformTab] = useState<PlatformTab>("all");
  const [contacts, setContacts] = useState<PlatformContact[]>([]);
  const [contactsLoading, setContactsLoading] = useState(true);
  const [contactSearch, setContactSearch] = useState("");
  const [whatsappSearch, setWhatsappSearch] = useState("");
  // Server-side delivery panels (Resend for email, Twilio for SMS).
  const [emailAddress, setEmailAddress] = useState("");
  const [emailName, setEmailName] = useState("");
  const [emailBusy, setEmailBusy] = useState(false);
  const [emailMsg, setEmailMsg] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await apiFetch("/api/v1/channels?limit=100");
        if (cancelled) return;
        const channels = (data.channels ?? []) as {
          id: string;
          platform: string;
          status: string;
          display_name: string | null;
          listing_id?: string | null;
          place_id?: string | null;
          maps_url?: string | null;
          review_link?: string | null;
        }[];
        const businesses = channels
          .filter((c) => c.platform === "google_reviews" && c.status === "active")
          .flatMap((c) => {
            // Prefer the stable Sayvors-hosted review page so the owner can
            // copy a readable public link and track/attribute responses.
            const reviewUrl = c.place_id
              ? `https://search.google.com/local/writereview?placeid=${encodeURIComponent(c.place_id)}`
              : c.maps_url ?? "";
            const reviewLink = c.review_link?.trim() || null;
            if (!reviewLink && !reviewUrl) return [];
            return [{
              id: c.id,
              name: c.display_name ?? a.locationFallback,
              reviewUrl,
              reviewLink,
            }];
          });
        setBusinesses(businesses);
      } catch {
        if (!cancelled) setBusinesses([]);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await apiFetch("/api/v1/inbox/threads?limit=500");
        if (cancelled) return;
        const seen = new Set<string>();
        const list: PlatformContact[] = [];
        for (const t of (data.threads ?? []) as {
          key: string;
          platform: string | null;
          contact_phone: string | null;
          channel_id: string | null;
          display_name: string | null;
          avatar_url: string | null;
        }[]) {
          const platform = t.platform ?? "";
          if (!CONTACT_PLATFORMS.includes(platform)) continue;
          // The catch-all "unknown" thread has no recoverable sender.
          if (!t.key || t.key === "unknown" || seen.has(t.key)) continue;
          seen.add(t.key);
          list.push({
            id: `${platform}:${t.key}`,
            platform,
            name: t.display_name || t.contact_phone || a.unknownContact,
            number: t.contact_phone ?? "",
            handleKey: t.key,
            channelId: t.channel_id ?? "",
            avatarUrl: t.avatar_url ?? null,
          });
        }
        setContacts(list);
      } catch {
        /* backend down — empty list renders */
      } finally {
        if (!cancelled) setContactsLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const searchableContacts = useMemo(() => {
    const q = contactSearch.trim().toLowerCase();
    if (!q) return contacts;
    return contacts.filter(
      (c) => c.name.toLowerCase().includes(q) || c.number.toLowerCase().includes(q)
    );
  }, [contacts, contactSearch]);

  const filteredContacts = useMemo(
    () =>
      platformTab === "all"
        ? searchableContacts
        : searchableContacts.filter((c) => c.platform === platformTab),
    [searchableContacts, platformTab]
  );

  const whatsappContacts = useMemo(
    () => contacts.filter((c) => c.platform === "whatsapp"),
    [contacts]
  );

  const visibleWhatsappContacts = useMemo(() => {
    const q = whatsappSearch.trim().toLowerCase();
    if (!q) return whatsappContacts;
    return whatsappContacts.filter(
      (c) => c.name.toLowerCase().includes(q) || c.number.toLowerCase().includes(q)
    );
  }, [whatsappContacts, whatsappSearch]);

  // Contacts panel groups the full list by platform instead of one flat list.
  const groupedContacts = useMemo(() => {
    if (platformTab !== "all") return null;
    const groups: Record<string, PlatformContact[]> = { whatsapp: [], instagram: [], facebook: [] };
    for (const c of searchableContacts) {
      (groups[c.platform] ??= []).push(c);
    }
    return groups;
  }, [searchableContacts, platformTab]);

  const allContactsSelected = filteredContacts.length > 0 && filteredContacts.every((c) => selectedContactIds.has(c.id));
  const allWhatsAppSelected = visibleWhatsappContacts.length > 0 && visibleWhatsappContacts.every((c) => selectedContactIds.has(c.id));
  const allBusinessesSelected = businesses.length > 0 && businesses.every((b) => selectedBusinessIds.has(b.id));
  const selectedBusiness =
    businesses.find((b) => selectedBusinessIds.has(b.id)) ?? businesses[0] ?? null;

  const copyReviewLink = async () => {
    const link = selectedBusiness?.reviewLink;
    if (!link) return;
    setLinkError(null);
    const ok = await copyToClipboard(link);
    if (ok) {
      setLinkCopied(true);
      window.setTimeout(() => setLinkCopied(false), 1600);
    } else {
      setLinkError(a.copyFailed);
    }
  };

  const toggleAllContacts = (list: PlatformContact[] = filteredContacts) => {
    const every = list.length > 0 && list.every((c) => selectedContactIds.has(c.id));
    if (every) {
      setSelectedContactIds(new Set());
    } else {
      setSelectedContactIds(new Set(list.map((c) => c.id)));
    }
  };

  const toggleAllBusinesses = () => {
    if (allBusinessesSelected) {
      setSelectedBusinessIds(new Set());
    } else {
      setSelectedBusinessIds(new Set(businesses.map((b) => b.id)));
    }
  };

  const toggleContact = (id: string) => {
    setSelectedContactIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const toggleBusiness = (id: string) => {
    setSelectedBusinessIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const contactName = (contact: PlatformContact): string | null => {
    const name = contact.name?.trim();
    if (!name || name === a.unknownContact || name === contact.number) return null;
    return name.slice(0, 120);
  };

  const contactHandle = (contact: PlatformContact): string =>
    (contact.number || contact.handleKey || "").trim();

  const handleWhatsAppSend = async (number?: string, name?: string | null) => {
    const cleaned = (number ?? phoneNumber).replace(/[^\d]/g, "");
    if (!cleaned) return;
    // Open the window synchronously so the browser does not treat the later
    // navigation as a popup. The recorded request carries the tracked review
    // link and the selected contact's name, so feedback attributes back to
    // that person.
    const win = window.open("about:blank", "_blank");
    try {
      const req = await recordReviewRequest({
        channel_id: selectedBusiness?.id ?? null,
        channel: "whatsapp",
        trigger: "manual",
        contact: cleaned,
        contact_name: name?.trim().slice(0, 120) || null,
      });
      const text = req.link ? `${REVIEW_MESSAGE} ${req.link}` : REVIEW_MESSAGE;
      const url = `https://wa.me/${cleaned}?text=${encodeURIComponent(text)}`;
      if (win) {
        win.location.href = url;
        win.opener = null;
      } else {
        window.open(url, "_blank", "noopener,noreferrer");
      }
    } catch {
      if (win) win.close();
      // A failed record must never block the customer-facing action.
      const url = `https://wa.me/${cleaned}?text=${encodeURIComponent(REVIEW_MESSAGE)}`;
      window.open(url, "_blank", "noopener,noreferrer");
    }
  };

  const sendInboxOne = async (
    contact: PlatformContact,
  ): Promise<{ ok: boolean; error?: string | null }> => {
    const handle = contactHandle(contact);
    if (!contact.channelId || !handle) {
      return { ok: false, error: a.inboxSendFailed };
    }
    let requestId: string | null = null;
    try {
      const req = await recordReviewRequest({
        channel_id: selectedBusiness?.id ?? null,
        channel: contact.platform === "instagram" ? "instagram" : "facebook",
        trigger: "manual",
        contact: handle,
        contact_name: contactName(contact),
      });
      requestId = req.id;
      if (!req.link) {
        await markReviewRequestFailed(req.id, a.inboxSendFailed);
        return { ok: false, error: a.inboxSendFailed };
      }
      const sent = await sendInboxMessage({
        channelId: contact.channelId,
        contactPhone: handle,
        contactName: contactName(contact),
        content: `${REVIEW_MESSAGE} ${req.link}`,
      });
      if (!sent.sent) {
        await markReviewRequestFailed(req.id, sent.error || a.inboxSendFailed);
        return { ok: false, error: sent.error || a.inboxSendFailed };
      }
      return { ok: true };
    } catch (error) {
      if (requestId) {
        try {
          await markReviewRequestFailed(
            requestId,
            error instanceof Error ? error.message : a.inboxSendFailed,
          );
        } catch {
          // The send failure remains visible in the UI even if bookkeeping fails.
        }
      }
      return {
        ok: false,
        error: error instanceof Error ? error.message : a.inboxSendFailed,
      };
    }
  };

  const sendInboxBatch = async (list: PlatformContact[]) => {
    if (list.length === 0 || sendBusy) return;
    setSendBusy(true);
    setSendMsg(null);
    let ok = 0;
    let lastError: string | null = null;
    for (const contact of list) {
      const result = await sendInboxOne(contact);
      if (result.ok) ok += 1;
      else lastError = result.error || null;
    }
    if (lastError) {
      setSendMsg(`${a.inboxSendFailed} ${lastError.slice(0, 160)}`);
    } else {
      const platforms = Array.from(
        new Set(
          list.map((contact) => PLATFORM_META[contact.platform]?.label ?? contact.platform),
        ),
      );
      setSendMsg(fill(a.inboxSendOk, { platform: platforms.join(", ") }));
    }
    setSendBusy(false);
  };

  const sendEmailRequest = async () => {
    if (!emailAddress.trim()) return;
    setEmailBusy(true);
    setEmailMsg(null);
    try {
      const res = await recordReviewRequest({
        channel_id: selectedBusiness?.id ?? null,
        channel: "email",
        contact: emailAddress.trim(),
        contact_name: emailName.trim() || null,
        deliver: true,
      });
      if (res.status === "failed") {
        setEmailMsg(res.error ?? a.sendFailed);
      } else {
        setEmailMsg(a.sentOk);
        setEmailAddress("");
        setEmailName("");
      }
    } catch (e) {
      setEmailMsg(e instanceof Error ? e.message.slice(0, 160) : a.sendFailed);
    } finally {
      setEmailBusy(false);
    }
  };

  const handleSendSelected = () => {
    const selected = contacts.filter((c) => selectedContactIds.has(c.id));
    const inbox = selected.filter((c) => c.platform !== "whatsapp");
    for (const c of selected) {
      if (c.platform === "whatsapp") {
        void handleWhatsAppSend(contactHandle(c), contactName(c));
      }
    }
    void sendInboxBatch(inbox);
  };

  const saveGroups = (next: ContactGroup[]) => {
    setGroups(next);
    try {
      localStorage.setItem("sayvors.contactGroups", JSON.stringify(next));
    } catch {}
  };

  const createGroup = () => {
    const name = newGroupName.trim();
    if (!name || selectedContactIds.size === 0) return;
    saveGroups([...groups, { id: crypto.randomUUID(), name, contactIds: [...selectedContactIds] }]);
    setNewGroupName("");
  };

  const deleteGroup = (id: string) => saveGroups(groups.filter((g) => g.id !== id));

  const selectGroup = (g: ContactGroup) => setSelectedContactIds(new Set(g.contactIds));

  const sendGroup = (g: ContactGroup) => {
    const selected = g.contactIds
      .map((id) => contacts.find((c) => c.id === id))
      .filter((c): c is PlatformContact => Boolean(c));
    const inbox = selected.filter((c) => c.platform !== "whatsapp");
    for (const c of selected) {
      if (c.platform === "whatsapp") {
        void handleWhatsAppSend(contactHandle(c), contactName(c));
      }
    }
    void sendInboxBatch(inbox);
  };

  const contactList = (
    list: PlatformContact[],
    accentCls: string,
    showPlatform: boolean
  ) => {
    if (contactsLoading) {
      return <p className="px-3 py-2 text-[11px] text-ink/65">{a.loadingContacts}</p>;
    }
    if (list.length === 0) {
      return (
        <p className="px-3 py-2 text-[11px] text-ink/65">
          {a.emptyContacts}
        </p>
      );
    }
    return (
      <div className="max-h-40 space-y-1.5 overflow-y-auto">
        {list.map((contact) => {
          const meta = PLATFORM_META[contact.platform];
          return (
            <label
              key={contact.id}
              className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg bg-white px-3 py-2 transition hover:bg-ink/[0.02]"
            >
              <input
                type="checkbox"
                checked={selectedContactIds.has(contact.id)}
                onChange={() => toggleContact(contact.id)}
                className="h-3.5 w-3.5 rounded border-ink/20 text-deep-violet-600 accent-deep-violet-600"
              />
              <span className={`flex h-7 w-7 shrink-0 items-center justify-center overflow-hidden rounded-lg ${meta?.bg ?? "bg-ink/[0.06]"} ${meta?.color ?? "text-ink/65"}`}>
                {contact.avatarUrl ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <Image src={contact.avatarUrl} alt="" width={28} height={28} className="h-7 w-7 object-cover" />
                ) : (
                  <span className="text-[10px] font-bold">
                    {contact.name[0]?.toUpperCase() ?? "?"}
                  </span>
                )}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[12px] font-medium text-ink">{contact.name}</span>
                <span className="block truncate text-[10px] text-ink/65">{contact.number}</span>
              </span>
              {showPlatform && (
                <span className={`shrink-0 text-[10px] font-bold ${meta?.color ?? "text-ink/65"}`}>
                  {meta?.label ?? contact.platform}
                </span>
              )}
            </label>
          );
        })}
      </div>
    );
  };

  if (reviewRequestsAllowed === false) {
    return <PlanRequiredCard feature="review_requests" />;
  }

  return (
    <section
      aria-label={a.sectionAria}
      className="rounded-[8px] border-2 border-white bg-white/80 p-5 backdrop-blur-sm"
    >
      <div className="flex items-center gap-2">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] bg-gradient-to-br from-deep-violet to-magenta text-white shadow-sm">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4" aria-hidden>
            <path d="M21 11.5a8.38 8.38 0 01-.9 3.8 8.5 8.5 0 01-7.6 4.7 8.38 8.38 0 01-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 01-.9-3.8 8.5 8.5 0 014.7-7.6 8.38 8.38 0 013.8-.9h.5a8.48 8.48 0 018 8v.5z" />
          </svg>
        </span>
        <div>
          <h2 className="text-[14px] font-bold text-ink">{a.title}</h2>
          <p className="text-[11px] text-ink/65">{a.sub}</p>
        </div>
      </div>

      <div className="mt-4">
        <p className="mb-1.5 text-[10px] font-bold uppercase tracking-wide text-ink/65">
          {a.selectBusiness}
        </p>
        <div className="space-y-1.5">
          {businesses.map((biz) => (
            <label
              key={biz.id}
              className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg bg-white px-3 py-2 transition hover:bg-ink/[0.02]"
            >
              <input
                type="checkbox"
                checked={selectedBusinessIds.has(biz.id)}
                onChange={() => toggleBusiness(biz.id)}
                className="h-3.5 w-3.5 rounded border-ink/20 text-deep-violet-600 accent-deep-violet-600"
              />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[12px] font-medium text-ink">{biz.name}</span>
              </span>
            </label>
          ))}
        </div>
        {selectedBusiness?.reviewLink && (
          <div className="mt-3 rounded-lg border border-ink/[0.06] bg-white px-3 py-2.5">
            <p className="mb-1.5 text-[10px] font-bold uppercase tracking-wide text-ink/65">
              {a.publicLink}
            </p>
            <div className="flex items-center gap-2">
              <input
                readOnly
                value={selectedBusiness.reviewLink}
                aria-label={a.publicLink}
                onFocus={(e) => e.currentTarget.select()}
                className="input-field min-w-0 flex-1 text-[11px]"
              />
              <button
                type="button"
                onClick={() => void copyReviewLink()}
                className="shrink-0 rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 active:scale-[0.98]"
              >
                {linkCopied ? a.copied : a.copyLink}
              </button>
            </div>
            {linkError && <p className="mt-1 text-[10px] text-red-600">{linkError}</p>}
          </div>
        )}
      </div>

      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <button
          onClick={() => setActiveChannel(activeChannel === "whatsapp" ? null : "whatsapp")}
          className={`group flex flex-row items-center gap-3 rounded-[8px] border-2 p-3 ${dir === "rtl" ? "text-start" : "text-left"} outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 sm:flex-col sm:gap-2 sm:p-4 sm:text-center ${
            activeChannel === "whatsapp"
              ? "border-deep-violet/40 bg-deep-violet/[0.06]"
              : "border-ink/[0.06] bg-white hover:border-deep-violet/20 hover:bg-deep-violet/[0.03]"
          }`}
        >
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[8px] bg-emerald/10 text-emerald-600 transition group-hover:scale-105">
            <svg viewBox="0 0 24 24" fill="currentColor" className="h-5 w-5" aria-hidden>
              <path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413z" />
            </svg>
          </span>
          <div>
            <p className="text-[12px] font-bold text-ink">{a.waTitle}</p>
            <p className="text-[10px] text-ink/65">{a.waSub}</p>
          </div>
        </button>

        <button
          onClick={() => setActiveChannel(activeChannel === "contacts" ? null : "contacts")}
          className={`group flex flex-row items-center gap-3 rounded-[8px] border-2 p-3 ${dir === "rtl" ? "text-start" : "text-left"} outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 sm:flex-col sm:gap-2 sm:p-4 sm:text-center ${
            activeChannel === "contacts"
              ? "border-deep-violet/40 bg-deep-violet/[0.06]"
              : "border-ink/[0.06] bg-white hover:border-deep-violet/20 hover:bg-deep-violet/[0.03]"
          }`}
        >
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[8px] bg-sky/10 text-sky-600 transition group-hover:scale-105">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="h-5 w-5" aria-hidden>
              <path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2" />
              <circle cx="9" cy="7" r="4" />
              <path d="M23 21v-2a4 4 0 00-3-3.87" />
              <path d="M16 3.13a4 4 0 010 7.75" />
            </svg>
          </span>
          <div>
            <p className="text-[12px] font-bold text-ink">{a.contactsTitle}</p>
            <p className="text-[10px] text-ink/65">
              {contactsLoading ? a.contactsLoading : fill(a.contactsN, { n: fmt(contacts.length) })}
            </p>
          </div>
        </button>

        <button
          onClick={() => setActiveChannel(activeChannel === "email" ? null : "email")}
          className={`group flex flex-row items-center gap-3 rounded-[8px] border-2 p-3 ${dir === "rtl" ? "text-start" : "text-left"} outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 sm:flex-col sm:gap-2 sm:p-4 sm:text-center ${
            activeChannel === "email"
              ? "border-deep-violet/40 bg-deep-violet/[0.06]"
              : "border-ink/[0.06] bg-white hover:border-deep-violet/20 hover:bg-deep-violet/[0.03]"
          }`}
        >
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[8px] bg-amber/10 text-amber-600 transition group-hover:scale-105">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="h-5 w-5" aria-hidden>
              <path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z" />
              <polyline points="22,6 12,13 2,6" />
            </svg>
          </span>
          <div>
            <p className="text-[12px] font-bold text-ink">{a.emailTitle}</p>
            <p className="text-[10px] text-ink/65">{a.emailSub}</p>
          </div>
        </button>

      </div>

      {activeChannel === "whatsapp" && (
        <div className="mt-4 rounded-[8px] border border-ink/[0.06] bg-ink/[0.02] p-4">
          <p className="text-[12px] font-semibold text-ink">{a.waPanelTitle}</p>
          <p className="mt-1 text-[11px] text-ink/65">
            {a.waPanelBody}
          </p>
          <p className="mt-2 rounded-lg border border-amber-300/60 bg-amber-50 px-2.5 py-2 text-[10px] leading-relaxed text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300">
            {a.waWarn}
          </p>

          <div className="mt-3">
            <div className="mb-1.5 flex items-center justify-between">
              <p className="text-[10px] font-bold uppercase tracking-wide text-ink/65">
                {a.waContacts}
              </p>
              <button
                onClick={() => toggleAllContacts(visibleWhatsappContacts)}
                className="text-[10px] font-bold text-deep-violet outline-none hover:underline focus-visible:ring-2 focus-visible:ring-deep-violet/40"
              >
                {allWhatsAppSelected ? a.deselectAll : a.selectAll}
              </button>
            </div>
            <input
              type="search"
              placeholder={a.waSearchPh}
              value={whatsappSearch}
              onChange={(e) => setWhatsappSearch(e.target.value)}
              className="input-field mb-2 w-full"
            />
            {contactList(visibleWhatsappContacts, "text-emerald-600", false)}
            {selectedContactIds.size > 0 && (
              <button
                onClick={handleSendSelected}
                disabled={sendBusy}
                className="mt-2 w-full rounded-[8px] bg-deep-violet px-3 py-2.5 text-[12px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 active:scale-[0.99] disabled:opacity-50"
              >
                {sendBusy ? a.sending : selectedContactIds.size === 1 ? a.sendSelectedOne : fill(a.sendSelectedN, { n: fmt(selectedContactIds.size) })}
              </button>
            )}
          </div>

          <div className="mt-3 border-t border-ink/[0.06] pt-3">
            <p className="mb-1.5 text-[10px] font-bold uppercase tracking-wide text-ink/65">
              {a.newNumber}
            </p>
            <div className="flex flex-col gap-2 sm:flex-row">
              <input
                type="tel"
                placeholder={a.phonePh}
                value={phoneNumber}
                onChange={(e) => setPhoneNumber(e.target.value)}
                className="input-field flex-1"
              />
              <input
                type="text"
                placeholder={a.namePh}
                value={phoneName}
                onChange={(e) => setPhoneName(e.target.value)}
                maxLength={120}
                className="input-field sm:w-36"
              />
              <button
                onClick={() => void handleWhatsAppSend(undefined, phoneName)}
                disabled={!phoneNumber.trim()}
                className="rounded-lg bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 active:scale-[0.98] disabled:opacity-50"
              >
                {a.send}
              </button>
            </div>
            {sendMsg && <p className="mt-2 text-[11px] text-ink/60">{sendMsg}</p>}
          </div>
        </div>
      )}

      {activeChannel === "contacts" && (
        <div className="mt-4 rounded-[8px] border border-ink/[0.06] bg-ink/[0.02] p-4">
          <p className="text-[12px] font-semibold text-ink">{a.contactsPanelTitle}</p>
          <p className="mt-1 text-[11px] text-ink/65">
            {a.contactsPanelBody}
          </p>

          <input
            type="search"
            placeholder={a.searchPh}
            value={contactSearch}
            onChange={(e) => setContactSearch(e.target.value)}
            className="input-field mt-3"
          />

          <div className="mt-3 flex flex-wrap gap-1.5">
            {(["all", "whatsapp", "instagram", "facebook"] as PlatformTab[]).map((ptab) => (
              <button
                key={ptab}
                onClick={() => setPlatformTab(ptab)}
                className={`rounded-[8px] px-2.5 py-1 text-[11px] font-semibold outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
                  platformTab === ptab
                    ? "bg-white text-deep-violet shadow-sm"
                    : "text-ink/65 hover:text-ink/70"
                }`}
              >
                {ptab === "all" ? a.allTab : PLATFORM_META[ptab]?.label ?? ptab}
              </button>
            ))}
          </div>

          <div className="mt-4 rounded-lg border border-ink/[0.06] bg-white p-3">
            <p className="text-[10px] font-bold uppercase tracking-wide text-ink/65">{a.groupsTitle}</p>
            <div className="mt-2 flex gap-2">
              <input
                type="text"
                placeholder={a.groupPh}
                value={newGroupName}
                onChange={(e) => setNewGroupName(e.target.value)}
                className="input-field flex-1"
              />
              <button
                onClick={createGroup}
                disabled={!newGroupName.trim() || selectedContactIds.size === 0}
                className="rounded-lg bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white disabled:opacity-40"
              >
                {a.saveGroup}
              </button>
            </div>
            <p className="mt-1 text-[10px] text-ink/65">{a.groupHint}</p>
            {groups.length > 0 && (
              <ul className="mt-2 space-y-1.5">
                {groups.map((g) => (
                  <li key={g.id} className="flex items-center justify-between rounded-lg bg-ink/[0.02] px-3 py-2">
                    <span className="text-[12px] font-semibold text-ink">{fill(a.groupLine, { name: g.name, n: fmt(g.contactIds.length) })}</span>
                    <span className="flex gap-2 text-[10px] font-bold">
                      <button onClick={() => selectGroup(g)} className="text-deep-violet hover:underline">{a.load}</button>
                      <button onClick={() => sendGroup(g)} className="text-emerald-600 hover:underline">{a.send}</button>
                      <button onClick={() => deleteGroup(g.id)} className="text-red-500 hover:underline">{a.delete}</button>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="mt-3">
            <div className="mb-1.5 flex items-center justify-between">
              <p className="text-[10px] font-bold uppercase tracking-wide text-ink/65">
                {platformTab === "all" ? a.allContacts : PLATFORM_META[platformTab]?.label}
              </p>
              <button
                onClick={() => toggleAllContacts()}
                className="text-[10px] font-bold text-deep-violet outline-none hover:underline focus-visible:ring-2 focus-visible:ring-deep-violet/40"
              >
                {allContactsSelected ? a.deselectAll : a.selectAll}
              </button>
            </div>
            {platformTab === "all" && groupedContacts ? (
              <div className="space-y-3">
                {(["whatsapp", "instagram", "facebook"] as const).map((p) =>
                  groupedContacts[p].length > 0 ? (
                    <div key={p}>
                      <p className="mb-1 text-[10px] font-bold uppercase tracking-wide text-ink/65">
                        {PLATFORM_META[p]?.label ?? p} · {groupedContacts[p].length}
                      </p>
                      {contactList(groupedContacts[p], "text-deep-violet", false)}
                    </div>
                  ) : null
                )}
              </div>
            ) : (
              contactList(filteredContacts, "text-deep-violet", true)
            )}
            {selectedContactIds.size > 0 && (
              <button
                onClick={handleSendSelected}
                disabled={sendBusy}
                className="mt-2 w-full rounded-[8px] bg-deep-violet px-3 py-2.5 text-[12px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 active:scale-[0.99] disabled:opacity-50"
              >
                {sendBusy ? a.sending : selectedContactIds.size === 1 ? a.sendSelectedOne : fill(a.sendSelectedN, { n: fmt(selectedContactIds.size) })}
              </button>
            )}
            {sendMsg && <p className="mt-2 text-[11px] text-ink/60">{sendMsg}</p>}
          </div>
        </div>
      )}

      {activeChannel === "email" && (
        <div className="mt-4 rounded-[8px] border border-ink/[0.06] bg-ink/[0.02] p-4">
          <p className="text-[12px] font-semibold text-ink">{a.emailPanelTitle}</p>
          <p className="mt-1 text-[11px] text-ink/65">
            {a.emailPanelBody}
          </p>
          <div className="mt-3 flex flex-col gap-2 sm:flex-row">
            <input
              type="email"
              value={emailAddress}
              onChange={(e) => setEmailAddress(e.target.value)}
              placeholder={a.emailPh}
              className="input-field flex-1"
            />
            <input
              value={emailName}
              onChange={(e) => setEmailName(e.target.value)}
              placeholder={a.namePh}
              className="input-field sm:w-40"
            />
            <button
              onClick={() => void sendEmailRequest()}
              disabled={emailBusy || !emailAddress.trim()}
              className="rounded-lg bg-amber px-3 py-1.5 text-[11px] font-bold text-white shadow-sm shadow-amber/25 outline-none transition hover:bg-amber/90 focus-visible:ring-2 focus-visible:ring-amber/40 active:scale-[0.98] disabled:opacity-50"
            >
              {emailBusy ? a.sending : a.send}
            </button>
          </div>
          {emailMsg && <p className="mt-2 text-[11px] text-ink/60">{emailMsg}</p>}
        </div>
      )}

    </section>
  );
}
