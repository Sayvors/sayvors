import { describe, expect, it } from "vitest";

import {
  buildVerificationRequest,
  defaultVerificationEmail,
  nextVerificationMethod,
  supportedVerificationOptions,
  verificationContactReady,
  verificationLanguage,
} from "./verification-request";

describe("verification request helpers", () => {
  it("drops placeholder and trusted-partner options", () => {
    const options = [
      {},
      { verificationMethod: "TRUSTED_PARTNER" },
      { verificationMethod: "SMS", phoneNumber: "+9665" },
      { verificationMethod: "AUTO" },
    ];

    expect(supportedVerificationOptions(options)).toEqual([
      { verificationMethod: "SMS", phoneNumber: "+9665" },
      { verificationMethod: "AUTO" },
    ]);
  });

  it("maps locale to Google language code", () => {
    expect(verificationLanguage("ar")).toBe("ar");
    expect(verificationLanguage("ar-SA")).toBe("ar");
    expect(verificationLanguage("en")).toBe("en");
  });

  it("uses the Google default email when the input is blank", () => {
    const option = {
      verificationMethod: "EMAIL",
      emailData: { user: "owner", domain: "sayvors.com" },
    };

    expect(defaultVerificationEmail(option)).toBe("owner@sayvors.com");
    expect(
      buildVerificationRequest("EMAIL", {
        locale: "en",
        phoneNumber: "",
        emailAddress: "",
        mailerContact: "",
        option,
      }),
    ).toEqual({
      method: "EMAIL",
      language_code: "en",
      email_address: "owner@sayvors.com",
    });
  });

  it("falls back to Google's phone number and uses Arabic", () => {
    const option = { verificationMethod: "SMS", phoneNumber: "+966500000000" };

    expect(
      buildVerificationRequest("SMS", {
        locale: "ar",
        phoneNumber: "",
        emailAddress: "",
        mailerContact: "",
        option,
      }),
    ).toEqual({
      method: "SMS",
      language_code: "ar",
      phone_number: "+966500000000",
    });
  });

  it("builds postcard and instant requests", () => {
    expect(
      buildVerificationRequest("ADDRESS", {
        locale: "en",
        phoneNumber: "",
        emailAddress: "",
        mailerContact: "Sayvors Owner",
      }),
    ).toEqual({
      method: "ADDRESS",
      language_code: "en",
      mailer_contact: "Sayvors Owner",
    });

    expect(
      buildVerificationRequest("AUTO", {
        locale: "en",
        phoneNumber: "",
        emailAddress: "",
        mailerContact: "",
      }),
    ).toEqual({ method: "AUTO", language_code: "en" });
  });

  it("requires contact data only for the methods that use it", () => {
    expect(
      verificationContactReady("AUTO", {
        phoneNumber: "",
        emailAddress: "",
        mailerContact: "",
      }),
    ).toBe(true);
    expect(
      verificationContactReady("ADDRESS", {
        phoneNumber: "",
        emailAddress: "",
        mailerContact: "",
      }),
    ).toBe(false);
    expect(
      verificationContactReady("SMS", {
        phoneNumber: "",
        emailAddress: "",
        mailerContact: "",
        option: { verificationMethod: "SMS", phoneNumber: "+9665" },
      }),
    ).toBe(true);
    expect(
      verificationContactReady("EMAIL", {
        phoneNumber: "",
        emailAddress: "",
        mailerContact: "",
        option: {
          verificationMethod: "EMAIL",
          emailData: { user: "owner", domain: "sayvors.com" },
        },
      }),
    ).toBe(true);
  });

  it("moves selection to a newly offered method after Instant disappears", () => {
    expect(nextVerificationMethod("AUTO", [])).toBeNull();
    expect(
      nextVerificationMethod("AUTO", [
        { verificationMethod: "SMS" },
        { verificationMethod: "EMAIL" },
      ]),
    ).toBe("SMS");
    expect(
      nextVerificationMethod("EMAIL", [
        { verificationMethod: "SMS" },
        { verificationMethod: "EMAIL" },
      ]),
    ).toBe("EMAIL");
    expect(nextVerificationMethod(null, [])).toBeNull();
  });

  it("rejects partner methods", () => {
    expect(() =>
      buildVerificationRequest("TRUSTED_PARTNER", {
        locale: "en",
        phoneNumber: "",
        emailAddress: "",
        mailerContact: "",
      }),
    ).toThrow("Unsupported verification method.");
  });
});
