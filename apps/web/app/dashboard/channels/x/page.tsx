import XHub from "@/components/channels/x/XHub";

/**
 * The X hub is management only, mirroring the WhatsApp hub: DMs live in the
 * shared inbox and Posts in the publish screen. This page owns the account,
 * settings and the public-mentions queue.
 */
export default function XChannelPage() {
  return <XHub />;
}
