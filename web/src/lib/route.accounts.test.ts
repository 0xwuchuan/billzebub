import { describe, expect, it } from "vitest";

import { hashFor, parseHash, titleFor } from "./route";

describe("accounts routes", () => {
  it("parses Cards, Payments, a payment record, and Notifications", () => {
    expect(parseHash("#/accounts", true)).toMatchObject({
      page: "accounts",
      accountsTab: "",
      paymentDueId: null,
    });
    expect(parseHash("#/accounts/payments", true)).toMatchObject({
      page: "accounts",
      accountsTab: "payments",
      paymentDueId: null,
    });
    expect(
      parseHash("#/accounts/payments/due-premiermiles", true),
    ).toMatchObject({
      page: "accounts",
      accountsTab: "payments",
      paymentDueId: "due-premiermiles",
    });
    expect(parseHash("#/settings/notifications", true)).toMatchObject({
      page: "settings",
      settingsSection: "notifications",
    });
    expect(
      hashFor(parseHash("#/accounts/payments/due-premiermiles", true)),
    ).toBe("#/accounts/payments/due-premiermiles");
    expect(hashFor(parseHash("#/settings/notifications", true))).toBe(
      "#/settings/notifications",
    );
    expect(titleFor("accounts")).toBe("Accounts");
  });
});
