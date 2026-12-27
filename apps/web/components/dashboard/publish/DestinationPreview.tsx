"use client";

import { CROP_ASPECT } from "./CropFrame";
import CroppedMedia from "./CroppedMedia";
import { PLATFORM_META, type CropState, type MediaState, type PostMethod, type PublishTarget } from "./types";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { Dict } from "@/lib/i18n/en";

type PreviewDict = Dict["publish"]["preview"];

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

/*
 * One preview per destination AND format, laid out the way that network
 * actually shows it. Every variant renders from the same inputs (media +
 * caption + description) so what the tenant reads here is what their
 * audience will see. Crop is visual only — the real pixels get cut at
 * publish time.
 *
 * Overlay note (AGENTS.md): story caption scrims and status tints are
 * solid rgba fills, never gradients.
 */

const PREVIEW_W = 240; // standard preview width — large enough to read

/** The ratio a container shows, "orig" falling back to the network's own. */
function aspectFor(crop: CropState, fallback: number): number {
  return crop.key === "orig" ? fallback : CROP_ASPECT[crop.key];
}

/*
 * CroppedMedia lives in ./CroppedMedia so the format pill thumbnails and
 * the modal preview render the exact same crop as this preview.
 */

function captionOverflow(caption: string, platform: keyof typeof PLATFORM_META): number {
  return Math.max(caption.length - PLATFORM_META[platform].captionMax, 0);
}

/* ── Instagram: feed card for posts ───────────────────────────────── */

function InstagramFeedPreview({
  target,
  media,
  caption,
  crop,
}: {
  target: PublishTarget;
  media: MediaState;
  caption: string;
  crop: CropState;
}) {
  const author = target.handle ? `@${target.handle}` : target.name;
  const { t, locale } = useI18n();
  const pv = t.publish.preview;
  const fmt = (n: number) => new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
  const aspect = aspectFor(crop, 1);
  const overflow = captionOverflow(caption, "instagram");
  return (
    <div className="mx-auto overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white shadow-sm" style={{ width: PREVIEW_W }}>
      <div className="flex items-center gap-2.5 px-3.5 py-2.5">
        <span className="flex h-7 w-7 items-center justify-center rounded-full border-2 border-[#e0405f] bg-[#f0eaff] text-[11px] font-bold text-[#3a2a5e]">
          {author.charAt(author.startsWith("@") ? 1 : 0).toUpperCase()}
        </span>
        <span className="text-[13px] font-bold text-[#111]">{author}</span>
        <span className="ml-auto text-[12px] text-[#888]">···</span>
      </div>
      <div className="relative w-full overflow-hidden bg-black" style={{ aspectRatio: String(aspect), height: Math.round(PREVIEW_W / aspect) }}>
        <CroppedMedia media={media} cropKey={crop.key} zoom={crop.zoom} offset={{ x: crop.x, y: crop.y }} boxW={PREVIEW_W} aspect={aspect} />
      </div>
      <div className="px-3.5 py-2.5">
        <p className="flex items-center gap-3.5 text-[14px] text-[#111]">
          <span aria-hidden>&#9825;</span>
          <span aria-hidden>&#128172;</span>
          <span aria-hidden>&#10148;</span>
        </p>
        <p className="mt-2 text-[12px] leading-snug text-[#111]">
          <span className="mr-1.5 font-bold">{author}</span>
          {caption || pv.igBody}
        </p>
        {overflow > 0 && (
          <p className="mt-1.5 text-[10px] font-semibold text-amber-600">
            {fill(pv.igOverflow, { n: fmt(overflow) })}
          </p>
        )}
      </div>
    </div>
  );
}

/* ── Facebook: feed card for posts ──────────────────────────────── */

function FacebookFeedPreview({
  target,
  media,
  caption,
  description,
  crop,
}: {
  target: PublishTarget;
  media: MediaState;
  caption: string;
  description: string;
  crop: CropState;
}) {
  const { t, locale } = useI18n();
  const pv = t.publish.preview;
  const fmt = (n: number) => new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
  const aspect = aspectFor(crop, 1.91);
  return (
    <div className="mx-auto overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white shadow-sm" style={{ width: PREVIEW_W }}>
      <div className="flex items-center gap-2.5 px-3.5 pt-3 pb-2">
        <span className="flex h-9 w-9 items-center justify-center rounded-full bg-[#e7f3ff] text-[14px] font-bold text-[#0a66c2]">
          {(target.name || "P").charAt(0).toUpperCase()}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-bold text-[#111]">{target.name}</span>
          <span className="block text-[11px] text-[#65676b]">Just now · &#127760;</span>
        </span>
      </div>
      {(caption || description) && (
        <p className="px-3.5 pb-2 text-[12px] leading-snug text-[#111]">
          {caption || description || pv.fbBody}
        </p>
      )}
      <div className="relative w-full overflow-hidden bg-black" style={{ aspectRatio: String(aspect), height: Math.round(PREVIEW_W / aspect) }}>
        <CroppedMedia media={media} cropKey={crop.key} zoom={crop.zoom} offset={{ x: crop.x, y: crop.y }} boxW={PREVIEW_W} aspect={aspect} />
      </div>
      <div className="flex items-center justify-between border-t border-[#e4e6eb] px-3.5 py-2 text-[11px] font-semibold text-[#65676b]">
        <span>&#128077; &#10084;&#65039; &#128293;</span>
        <span>Share &rsaquo;</span>
      </div>
    </div>
  );
}

/* ── WhatsApp: status viewer ─────────────────────────────────────── */

function WhatsAppStatusPreview({
  target,
  media,
  caption,
  crop,
}: {
  target: PublishTarget;
  media: MediaState;
  caption: string;
  crop: CropState;
}) {
  const { t } = useI18n();
  const pv = t.publish.preview;
  const name = target.name || pv.waName;
  const aspect = aspectFor(crop, 9 / 16);
  return (
    <div className="mx-auto overflow-hidden rounded-[8px] bg-[#eae6df] shadow-sm" style={{ width: PREVIEW_W - 20 }}>
      <div className="flex items-center gap-2.5 bg-white px-3 py-2.5">
        <span className="flex h-9 w-9 items-center justify-center rounded-full border-2 border-[#25d366] bg-[#efeae2] text-[12px] font-bold text-[#075e54]">
          {name.charAt(0).toUpperCase()}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-semibold text-[#111b21]">{name}</span>
          <span className="block text-[11px] text-[#667781]">My status · public update</span>
        </span>
      </div>
      <div className="p-2" style={{ backgroundColor: "#efeae2" }}>
        <div className="relative mx-auto overflow-hidden rounded-[8px] bg-black" style={{ aspectRatio: String(aspect), width: PREVIEW_W - 40, height: Math.round((PREVIEW_W - 40) / aspect) }}>
          <CroppedMedia media={media} cropKey={crop.key} zoom={crop.zoom} offset={{ x: crop.x, y: crop.y }} boxW={PREVIEW_W - 40} aspect={aspect} />
          {media.type && (
            <>
              <div aria-hidden className="pointer-events-none absolute left-2 right-2 top-2 flex gap-1">
                <span className="h-[2px] flex-1 rounded-full bg-white" />
                <span className="h-[2px] flex-1 rounded-full bg-white/40" />
              </div>
              <span
                aria-hidden
                className="pointer-events-none absolute right-2 top-4 flex h-6 w-6 items-center justify-center rounded-full bg-[rgba(0,0,0,0.45)] text-[11px] text-white"
              >
                &#128065;
              </span>
              <p className="absolute bottom-0 left-0 right-0 bg-[rgba(0,0,0,0.55)] px-2.5 py-2 text-[11px] leading-snug text-white">
                {caption || pv.waBody}
              </p>
            </>
          )}
          {!media.type && (
            <p className="absolute inset-0 flex items-center justify-center px-3 text-center text-[11px] font-semibold text-white/60">
              {pv.waEmpty}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

/* ── Shared vertical chrome: IG/FB stories and reels ──────────────── */

function StoryChrome({
  viewerLabel,
  initialSource,
  media,
  caption,
  crop,
  kind,
}: {
  viewerLabel: string;
  initialSource: string;
  media: MediaState;
  caption: string;
  crop: CropState;
  kind: "story" | "reel";
}) {
  const { t } = useI18n();
  const methods = t.publish.methods;
  const pv = t.publish.preview;
  const aspect = aspectFor(crop, 9 / 16);
  const boxW = 200;
  const boxH = aspect > 0 ? Math.round(boxW / aspect) : boxW;
  return (
    <div className="mx-auto overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-black shadow-sm relative" style={{ width: boxW, height: boxH }}>
      <CroppedMedia media={media} cropKey={crop.key} zoom={crop.zoom} offset={{ x: crop.x, y: crop.y }} boxW={boxW} aspect={aspect} />
      {media.type && (
        <>
          <div aria-hidden className="pointer-events-none absolute left-2.5 right-2.5 top-2.5 flex gap-1">
            <span className="h-[2.5px] flex-1 rounded-full bg-white" />
            <span className="h-[2.5px] flex-1 rounded-full bg-white/40" />
          </div>
          <div className="pointer-events-none absolute left-2.5 right-2.5 top-6 flex items-center gap-2">
            <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-white/60 bg-[rgba(0,0,0,0.45)] text-[10px] font-bold text-white">
              {initialSource.charAt(0).toUpperCase()}
            </span>
            <span className="truncate text-[11px] font-bold text-white">{viewerLabel}</span>
            <span className="ml-auto text-[11px] font-bold text-white/70">&#10005;</span>
          </div>
          <span className="pointer-events-none absolute right-2.5 top-12 rounded-full bg-[rgba(0,0,0,0.5)] px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide text-white/90">
            {kind === "reel" ? methods.reel.label : methods.story.label}
          </span>
          {caption && (
            <p className="absolute bottom-0 left-0 right-0 bg-[rgba(0,0,0,0.55)] px-2.5 py-2 text-[11px] leading-snug text-white">
              {caption}
            </p>
          )}
        </>
      )}
      {!media.type && (
        <p className="absolute inset-0 flex items-center justify-center px-4 text-center text-[11px] font-semibold text-white/60">
          {pv.storyEmpty}
        </p>
      )}
    </div>
  );
}

/* ── Google Business Profile: post card on Search & Maps ──────────── */

function GooglePostPreview({
  target,
  method,
  media,
  caption,
  description,
  crop,
}: {
  target: PublishTarget;
  method: PostMethod;
  media: MediaState;
  caption: string;
  description: string;
  crop: CropState;
}) {
  const { t, locale } = useI18n();
  const pv = t.publish.preview;
  const methods = t.publish.methods;
  const fmt = (n: number) => new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
  const author = target.name || pv.bizName;
  const aspect = aspectFor(crop, 1.91);
  const body = caption || description || pv.gpBody;
  const overflow = captionOverflow(caption, "google_reviews");
  const kindLabel =
    method === "event" ? methods.event.label : method === "offer" ? methods.offer.label : methods.update.label;
  return (
    <div className="mx-auto overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white shadow-sm" style={{ width: PREVIEW_W }}>
      <div className="flex items-center gap-2.5 px-3.5 py-2.5">
        <span className="flex h-8 w-8 items-center justify-center rounded-full border-2 border-[#4285f4] bg-[#eef5ff] text-[11px] font-bold text-[#1a0dab]">
          {author.charAt(0).toUpperCase()}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-bold text-[#111]">{author}</span>
          <span className="block text-[11px] text-[#65676b]">On Google · just now</span>
        </span>
        <span className="shrink-0 rounded-full bg-[#eef5ff] px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide text-[#1a73e8]">
          {kindLabel}
        </span>
      </div>
      {body && (
        <p className="px-3.5 pt-2 pb-1 text-[12px] leading-snug text-[#111]">
          {body}
        </p>
      )}
      <div className="relative w-full overflow-hidden bg-black" style={{ aspectRatio: String(aspect), height: Math.round(PREVIEW_W / aspect) }}>
        <CroppedMedia media={media} cropKey={crop.key} zoom={crop.zoom} offset={{ x: crop.x, y: crop.y }} boxW={PREVIEW_W} aspect={aspect} />
      </div>
      <div className="flex items-center justify-between border-t border-[#e4e6eb] px-3.5 py-2 text-[11px] font-semibold text-[#65676b]">
        <span className="flex items-center gap-1">
          <span aria-hidden>&#128077;</span>
          <span>Google Post</span>
        </span>
        <span>Search &amp; Maps &rsaquo;</span>
      </div>
      {overflow > 0 && (
        <p className="mt-1 px-3.5 text-[10px] font-semibold text-amber-600">
          {fill(pv.gpOverflow, { n: fmt(overflow) })}
        </p>
      )}
    </div>
  );
}

/* ── Generic fallback for the neutral main preview + later networks ─ */

function GenericPreview({
  label,
  media,
  caption,
  description,
  crop,
}: {
  label: string;
  media: MediaState;
  caption: string;
  description: string;
  crop: CropState;
}) {
  const aspect = aspectFor(crop, 4 / 3);
  return (
    <div className="mx-auto overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white shadow-sm" style={{ width: PREVIEW_W }}>
      <div className="flex items-center gap-2.5 px-3.5 py-2.5">
        <span className="flex h-7 w-7 items-center justify-center rounded-full bg-[var(--ui-sunken)] text-[12px] font-bold text-[var(--ui-text)]">
          &#10022;
        </span>
        <span className="text-[13px] font-bold text-[#111]">{label}</span>
      </div>
      <div className="relative w-full overflow-hidden bg-black" style={{ aspectRatio: String(aspect), height: Math.round(PREVIEW_W / aspect) }}>
        <CroppedMedia media={media} cropKey={crop.key} zoom={crop.zoom} offset={{ x: crop.x, y: crop.y }} boxW={PREVIEW_W} aspect={aspect} />
      </div>
      {caption && <p className="px-3.5 py-2.5 text-[12px] leading-snug text-[#111]">{caption}</p>}
      {!caption && description && <p className="px-3.5 py-2.5 text-[12px] leading-snug text-[#111]">{description}</p>}
    </div>
  );
}

/* ── Profile surfaces: the avatar and the cover image ──────────────── */

/*
 * A profile picture is not a post — it replaces the round avatar on a
 * page or business header, and it carries no caption. The preview shows
 * the avatar where the network actually draws it, so the tenant sees the
 * crop in context rather than as a floating rectangle.
 */
function ProfilePicturePreview({
  target,
  media,
  crop,
}: {
  target: PublishTarget;
  media: MediaState;
  crop: CropState;
}) {
  const { t } = useI18n();
  const pv = t.publish.preview;
  const aspect = aspectFor(crop, 1);
  const size = 56;
  return (
    <div className="mx-auto overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white shadow-sm" style={{ width: PREVIEW_W }}>
      <div className="relative h-[74px] bg-[#e9eaee]">
        <div
          className="absolute -bottom-7 left-3 overflow-hidden rounded-full border-[3px] border-white bg-white shadow-sm"
          style={{ width: size, height: size }}
        >
          <CroppedMedia media={media} cropKey={crop.key} zoom={crop.zoom} offset={{ x: crop.x, y: crop.y }} boxW={size} aspect={aspect} />
        </div>
      </div>
      <div className="px-3.5 pb-3.5 pt-10">
        <span className="block truncate text-[13px] font-bold text-[#111]">{target.name}</span>
        <span className="block text-[11px] text-[#65676b]">{pv.profileHint}</span>
      </div>
    </div>
  );
}

/* A banner is the wide cover image that sits behind a page header. The
 * composer labels it "Promotion"; keep the internal method key because the
 * publish API and existing jobs use it. */
function BannerPreview({
  target,
  media,
  crop,
}: {
  target: PublishTarget;
  media: MediaState;
  crop: CropState;
}) {
  const { t } = useI18n();
  const pv = t.publish.preview;
  const aspect = aspectFor(crop, 1.91);
  return (
    <div className="mx-auto overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white shadow-sm" style={{ width: PREVIEW_W }}>
      <div className="relative w-full overflow-hidden bg-[#e9eaee]" style={{ aspectRatio: String(aspect), height: Math.round(PREVIEW_W / aspect) }}>
        <CroppedMedia media={media} cropKey={crop.key} zoom={crop.zoom} offset={{ x: crop.x, y: crop.y }} boxW={PREVIEW_W} aspect={aspect} />
      </div>
      <div className="px-3.5 py-2.5">
        <span className="block truncate text-[13px] font-bold text-[#111]">{target.name}</span>
        <span className="block text-[11px] text-[#65676b]">{pv.bannerHint}</span>
      </div>
    </div>
  );
}

/* Gallery photo — added to the location's photo gallery on Google. */
function GalleryPreview({
  target,
  media,
  crop,
}: {
  target: PublishTarget;
  media: MediaState;
  crop: CropState;
}) {
  const { t } = useI18n();
  const pv = t.publish.preview;
  const aspect = aspectFor(crop, 4 / 3);
  return (
    <div className="mx-auto overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white shadow-sm" style={{ width: PREVIEW_W }}>
      <div className="relative w-full overflow-hidden bg-[#e9eaee]" style={{ aspectRatio: String(aspect), height: Math.round(PREVIEW_W / aspect) }}>
        <CroppedMedia media={media} cropKey={crop.key} zoom={crop.zoom} offset={{ x: crop.x, y: crop.y }} boxW={PREVIEW_W} aspect={aspect} />
      </div>
      <div className="px-3.5 py-2.5">
        <span className="block truncate text-[13px] font-bold text-[#111]">{target.name}</span>
        <span className="block text-[11px] text-[#65676b]">Adds this photo to the location gallery on Google.</span>
      </div>
    </div>
  );
}

/* ── Registry ─────────────────────────────────────────────────────── */

export default function DestinationPreview({
  target,
  method = "post",
  media,
  caption,
  description,
  crop,
}: {
  target: PublishTarget | null;
  method?: PostMethod;
  media: MediaState;
  caption: string;
  description: string;
  crop: CropState;
}) {
  const { t } = useI18n();
  const methods = t.publish.methods;
  const pv = t.publish.preview;
  if (target) {
    // Profile/gallery surfaces resolve before the platform switch.
    if (method === "profile") {
      return <ProfilePicturePreview target={target} media={media} crop={crop} />;
    }
    if (method === "banner") {
      return <BannerPreview target={target} media={media} crop={crop} />;
    }
    if (method === "gallery") {
      return <GalleryPreview target={target} media={media} crop={crop} />;
    }
    switch (target.platform) {
      case "instagram":
        return method === "post" ? (
          <InstagramFeedPreview target={target} media={media} caption={caption} crop={crop} />
        ) : (
          <StoryChrome
            kind={method === "story" ? "story" : "reel"}
            viewerLabel={target.handle ? `@${target.handle}` : target.name}
            initialSource={target.name || "ig"}
            media={media}
            caption={caption}
            crop={crop}
          />
        );
      case "facebook":
        return method === "post" ? (
          <FacebookFeedPreview
            target={target}
            media={media}
            caption={caption}
            description={description}
            crop={crop}
          />
        ) : (
          <StoryChrome
            kind={method === "story" ? "story" : "reel"}
            viewerLabel={target.name}
            initialSource={target.name || "fb"}
            media={media}
            caption={caption}
            crop={crop}
          />
        );
      case "whatsapp":
        return <WhatsAppStatusPreview target={target} media={media} caption={caption} crop={crop} />;
      case "google_reviews":
        return <GooglePostPreview target={target} method={method} media={media} caption={caption} description={description} crop={crop} />;
      case "x":
        return (
          <GenericPreview
            label={`${target.handle ? `@${target.handle}` : target.name} · Post`}
            media={media}
            caption={caption}
            description={description}
            crop={crop}
          />
        );
      default:
        return (
          <GenericPreview
            label={`${target.name} · ${methods[method].label}`}
            media={media}
            caption={caption}
            description={description}
            crop={crop}
          />
        );
    }
  }
  return (
    <GenericPreview
      label={pv.howRead}
      media={media}
      caption={caption}
      description={description}
      crop={crop}
    />
  );
}
