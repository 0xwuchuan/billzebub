import { describe, expect, it } from "vitest";

import type { FinancialAccount, PaymentDue } from "../api";
import {
  AUTO_COLOURS,
  autoColourForSlug,
  formatDueAmount,
  hasDueRule,
  last4Label,
  maskLast4,
  previewNextDue,
  resolveCardColour,
  sourceLabel,
  statusLabel,
  stripEmptyReason,
  tileStatusLabel,
  truncatePushTitle,
  upcomingStripItems,
  isPaidThisCycle,
  paymentsInWindow,
} from "./cardDue";

const today = new Date(2026, 11, 6);

function account(
  id: string,
  slug: string,
  extras: Partial<FinancialAccount> = {},
): FinancialAccount {
  return {
    id,
    slug,
    display_name: slug,
    institution: "citi",
    kind: "credit_card",
    default_currency: "SGD",
    statement_adapter_key: "citi-credit-6",
    active: true,
    password_configured: true,
    inbox_ready: true,
    aliases: [],
    last4: "4242",
    card_payment: {
      network: "Visa",
      colour: "auto",
      statement_close_day: 16,
      due_rule_kind: "fixed_day",
      due_day_of_month: 6,
      due_days_after_close: null,
      reminders_enabled: true,
      remind_on_due_day: true,
      remind_when_overdue: true,
      reminder_lead_days: [5, 1],
      next_due: [],
    },
    ...extras,
  };
}

function due(
  id: string,
  accountId: string,
  date: string,
  status: PaymentDue["status"],
  extras: Partial<PaymentDue> = {},
): PaymentDue {
  return {
    id,
    financial_account_id: accountId,
    due_date: date,
    statement_balance: "1234.56",
    minimum_due: "50.00",
    currency: "SGD",
    paid_at: status === "paid" ? `${date}T04:00:00+08:00` : null,
    paid_amount: status === "paid" ? "1234.56" : null,
    status,
    source: {
      due_date: "from statement",
      statement_balance: "from statement",
      minimum_due: "from statement",
    },
    ...extras,
  };
}

describe("card due helpers", () => {
  it("shows last4 only, never a longer number", () => {
    expect(maskLast4("4242")).toBe("4242");
    expect(maskLast4("4111111111114242")).toBe("4242");
    expect(last4Label("4242")).toBe("•••• 4242");
    expect(last4Label(null)).toBeNull();
  });

  it("formats amounts in SGD", () => {
    expect(formatDueAmount("1234.56", "SGD")).toBe("SGD 1,234.56");
    expect(formatDueAmount(null)).toBe("—");
  });

  it("labels sources with the brief copy", () => {
    expect(sourceLabel("from statement")).toBe("from statement");
    expect(sourceLabel("edited")).toBe("edited");
    expect(sourceLabel("estimated from rule")).toBe("estimated from rule");
  });

  it("labels each payment status", () => {
    expect(statusLabel(due("1", "a", "2026-12-06", "due_today"), today)).toBe(
      "Due today",
    );
    expect(statusLabel(due("2", "a", "2026-12-03", "overdue"), today)).toBe(
      "Overdue 3 days · was Thu 3 Dec",
    );
    expect(statusLabel(due("3", "a", "2026-12-11", "upcoming"), today)).toBe(
      "in 5 days",
    );
    expect(statusLabel(due("4", "a", "2026-12-01", "paid"), today)).toBe(
      "Paid 1 Dec",
    );
    expect(tileStatusLabel(due("1", "a", "2026-12-06", "due_today"))).toBe(
      "Due today",
    );
    expect(tileStatusLabel(null)).toBe("Set due rule");
  });

  it("never auto-picks red or graphite", () => {
    const seen = new Set<string>();
    for (const slug of [
      "citi-premiermiles",
      "citi-rewards",
      "dbs-womans-world",
      "uob-ppv",
      "closed-card",
      "alpha",
      "beta",
      "gamma",
      "delta",
      "epsilon",
      "zeta",
    ]) {
      const colour = autoColourForSlug(slug);
      seen.add(colour);
      expect(AUTO_COLOURS).toContain(colour);
      expect(colour).not.toBe("red");
    }
    expect(seen.size).toBeGreaterThan(1);
    const closed = account("c", "closed-card", { active: false });
    expect(resolveCardColour(closed)).toBe("graphite");
  });

  it("previews the next two due dates and clamps Feb 31", () => {
    const next = previewNextDue(
      {
        due_rule_kind: "fixed_day",
        due_day_of_month: 31,
        due_days_after_close: null,
        statement_close_day: null,
      },
      new Date(2026, 1, 1),
    );
    expect(next[0]?.date).toBe("2026-02-28");
    expect(next[1]?.date).toBe("2026-03-31");
  });

  it("rolls a fixed due on or before close into the next month", () => {
    const next = previewNextDue(
      {
        due_rule_kind: "fixed_day",
        due_day_of_month: 6,
        due_days_after_close: null,
        statement_close_day: 16,
      },
      new Date(2026, 11, 7),
    );
    expect(next[0]?.date).toBe("2027-01-06");
  });

  it("computes days-after-close previews", () => {
    const next = previewNextDue(
      {
        due_rule_kind: "days_after_close",
        due_day_of_month: null,
        due_days_after_close: 20,
        statement_close_day: 16,
      },
      new Date(2026, 11, 6),
    );
    expect(next[0]?.date).toBe("2026-12-06");
    expect(next[1]?.date).toBe("2027-01-05");
  });

  it("classifies overview strip empty states", () => {
    expect(stripEmptyReason([], [], today)).toBe("no-cards");
    expect(
      stripEmptyReason(
        [
          account("a", "no-rule", {
            card_payment: {
              network: null,
              colour: "auto",
              statement_close_day: null,
              due_rule_kind: null,
              due_day_of_month: null,
              due_days_after_close: null,
              reminders_enabled: true,
              remind_on_due_day: true,
              remind_when_overdue: true,
              reminder_lead_days: [5, 1],
              next_due: [],
            },
          }),
        ],
        [],
        today,
      ),
    ).toBe("no-rule");
    expect(hasDueRule(account("a", "with-rule"))).toBe(true);
    const paid = [account("a", "paid-card")];
    const paidDue = [due("p", "a", "2026-12-01", "paid")];
    expect(stripEmptyReason(paid, paidDue, today)).toBe("all-paid");
    expect(upcomingStripItems(paid, paidDue, today)).toEqual([]);
    const later = [due("l", "a", "2026-12-28", "upcoming")];
    expect(stripEmptyReason(paid, later, today)).toBe("none-upcoming");
  });

  it("never treats paid history as upcoming", () => {
    const cards = [account("a", "history")];
    const dues = [
      due("sep", "a", "2026-09-04", "paid"),
      due("now", "a", "2026-12-15", "upcoming"),
    ];
    const items = upcomingStripItems(cards, dues, today);
    expect(items.map((item) => item.id)).toEqual(["now"]);
    expect(isPaidThisCycle(dues[0]!, today)).toBe(false);
    const groups = paymentsInWindow(
      [...dues, due("aug", "a", "2026-08-01", "paid")],
      today,
    );
    expect(groups.attention).toEqual([]);
    expect(groups.upcoming.map((item) => item.id)).toEqual(["now"]);
    expect(groups.paid.map((item) => item.id)).toEqual(["sep"]);
  });

  it("uses an em dash when the amount is missing", () => {
    expect(formatDueAmount(null)).toBe("—");
  });

  it("caps push titles at 20 characters", () => {
    expect(truncatePushTitle("Citi PremierMiles")).toBe("Citi PremierMiles");
    expect(truncatePushTitle("Citi PremierMiles Visa Signature")).toHaveLength(
      20,
    );
    expect(
      truncatePushTitle("Citi PremierMiles Visa Signature").endsWith("…"),
    ).toBe(true);
  });
});
