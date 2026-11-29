/**
 * Verification request helpers.
 *
 * The API only accepts the five merchant methods. TRUSTED_PARTNER is reserved
 * for Google-vetted partners and video has no API method, so both are filtered
 * out before they can become selectable cards.
 */

export type VerificationOptionLike = {
  verificationMethod?: string | null;
  phoneNumber?: string | null;
  emailData?: { user?: string | null; domain?: string | null } | null;
  addressData?: { expectedDeliveryDaysRegion?: number | null } | null;
};

export const SUPPORTED_VERIFICATION_METHODS = new Set([
  "ADDRESS",
  "EMAIL",
  "PHONE_CALL",
  "SMS",
  "AUTO",
]);

export function verificationLanguage(locale: string): "ar" | "en" {
  return locale.toLowerCase().startsWith("ar") ? "ar" : "en";
}

export function supportedVerificationOptions<T extends VerificationOptionLike>(
  options: T[],
): T[] {
  return options.filter((option) =>
    SUPPORTED_VERIFICATION_METHODS.has(
      String(option.verificationMethod ?? "").toUpperCase(),
    ),
  );
}

export function nextVerificationMethod(
  current: string | null,
  options: VerificationOptionLike[],
): string | null {
  const available = options.filter((option) => option.verificationMethod);
  if (available.length === 0) return null;
  if (
    current &&
    available.some((option) => option.verificationMethod === current)
  ) {
    return current;
  }
  return available[0].verificationMethod ?? null;
}

export function defaultVerificationEmail(
  option?: VerificationOptionLike | null,
): string {
  const user = option?.emailData?.user?.trim() ?? "";
  const domain = option?.emailData?.domain?.trim() ?? "";
  return user && domain ? `${user}@${domain}` : "";
}

export function verificationContactReady(
  method: string | null,
  input: {
    phoneNumber: string;
    emailAddress: string;
    mailerContact: string;
    option?: VerificationOptionLike | null;
  },
): boolean {
  if (!method) return false;
  if (method === "AUTO") return true;
  if (method === "ADDRESS") return input.mailerContact.trim().length > 0;
  if (method === "SMS" || method === "PHONE_CALL") {
    return Boolean(input.phoneNumber.trim() || input.option?.phoneNumber);
  }
  if (method === "EMAIL") {
    return Boolean(
      input.emailAddress.trim() || defaultVerificationEmail(input.option),
    );
  }
  return false;
}

export function buildVerificationRequest(
  method: string,
  input: {
    locale: string;
    phoneNumber: string;
    emailAddress: string;
    mailerContact: string;
    option?: VerificationOptionLike | null;
  },
): Record<string, string> {
  if (!SUPPORTED_VERIFICATION_METHODS.has(method)) {
    throw new Error("Unsupported verification method.");
  }
  const body: Record<string, string> = {
    method,
    language_code: verificationLanguage(input.locale),
  };
  if (method === "SMS" || method === "PHONE_CALL") {
    body.phone_number =
      input.phoneNumber.trim() || input.option?.phoneNumber || "";
  }
  if (method === "EMAIL") {
    body.email_address =
      input.emailAddress.trim() || defaultVerificationEmail(input.option);
  }
  if (method === "ADDRESS") {
    body.mailer_contact = input.mailerContact.trim();
  }
  return body;
}
