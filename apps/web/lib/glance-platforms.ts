/** Messaging platforms that produce inbox threads and captured leads. */

export const MESSAGING_PLATFORMS = ["whatsapp", "instagram", "facebook", "x"] as const;

export function connectedMessagingPlatforms(
  channels: { platform?: string | null }[],
): string[] {
  return MESSAGING_PLATFORMS.filter((platform) =>
    channels.some((channel) => (channel.platform ?? "") === platform),
  );
}
