import type { FinancialAccount, PaymentDue, PushDevice } from "../api";
import { defaultCardPayment, type CardColour } from "../lib/cardDue";

export const FIXTURE_TODAY = "2026-12-06";

function payment(
  colour: CardColour | "auto",
  extras: Partial<NonNullable<FinancialAccount["card_payment"]>> = {},
): NonNullable<FinancialAccount["card_payment"]> {
  return {
    ...defaultCardPayment(),
    colour,
    ...extras,
  };
}

export function fixtureAccount(
  partial: Partial<FinancialAccount> &
    Pick<FinancialAccount, "id" | "slug" | "display_name">,
): FinancialAccount {
  return {
    institution: "citi",
    kind: "credit_card",
    default_currency: "SGD",
    statement_adapter_key: "citi-credit-6",
    active: true,
    password_configured: true,
    inbox_ready: true,
    aliases: [],
    last4: "4242",
    card_payment: payment("auto"),
    ...partial,
  };
}

export function fixtureDue(
  partial: Partial<PaymentDue> &
    Pick<PaymentDue, "id" | "financial_account_id" | "due_date" | "status">,
): PaymentDue {
  return {
    statement_balance: "1234.56",
    minimum_due: "50.00",
    currency: "SGD",
    paid_at:
      partial.status === "paid" ? `${partial.due_date}T10:00:00+08:00` : null,
    paid_amount: partial.status === "paid" ? "1234.56" : null,
    source: {
      due_date: "from statement",
      statement_balance: "from statement",
      minimum_due: "from statement",
    },
    ...partial,
  };
}

export const MIXED_ACCOUNTS: FinancialAccount[] = [
  fixtureAccount({
    id: "acct-premiermiles",
    slug: "citi-premiermiles",
    display_name: "Citi PremierMiles",
    institution: "citi",
    last4: "4242",
    aliases: [
      {
        id: "alias-1",
        alias_kind: "apple_wallet_card",
        display_label: "PremierMiles",
      },
    ],
    card_payment: payment("blue", {
      network: "Visa",
      statement_close_day: 16,
      due_rule_kind: "fixed_day",
      due_day_of_month: 6,
      next_due: [
        { date: "2026-12-06", source: "from statement" },
        { date: "2027-01-06", source: "estimated from rule" },
      ],
    }),
  }),
  fixtureAccount({
    id: "acct-rewards",
    slug: "citi-rewards",
    display_name: "Citi Rewards",
    institution: "citi",
    last4: "1111",
    card_payment: payment("purple", {
      network: "Mastercard",
      statement_close_day: 20,
      due_rule_kind: "fixed_day",
      due_day_of_month: 3,
      next_due: [{ date: "2026-12-03", source: "edited" }],
    }),
  }),
  fixtureAccount({
    id: "acct-wwmc",
    slug: "dbs-womans-world",
    display_name: "DBS Woman's World",
    institution: "dbs",
    statement_adapter_key: "dbs-credit-2",
    last4: "2222",
    card_payment: payment("magenta", {
      network: "Visa",
      statement_close_day: 16,
      due_rule_kind: "days_after_close",
      due_days_after_close: 25,
      due_day_of_month: null,
      next_due: [{ date: "2026-12-11", source: "estimated from rule" }],
    }),
  }),
  fixtureAccount({
    id: "acct-ppv",
    slug: "uob-ppv",
    display_name: "UOB PPV",
    institution: "uob",
    statement_adapter_key: "uob-credit-3",
    last4: "3333",
    card_payment: payment("orange", {
      network: "Amex",
      statement_close_day: 8,
      due_rule_kind: "fixed_day",
      due_day_of_month: 1,
      next_due: [{ date: "2026-12-01", source: "from statement" }],
    }),
  }),
  fixtureAccount({
    id: "acct-one",
    slug: "uob-one",
    display_name: "UOB One",
    institution: "uob",
    statement_adapter_key: "uob-credit-3",
    last4: "4444",
    card_payment: payment("green", {
      network: "UnionPay",
      due_rule_kind: null,
      next_due: [],
    }),
  }),
  fixtureAccount({
    id: "acct-closed",
    slug: "citi-closed",
    display_name: "Citi Clear",
    institution: "citi",
    active: false,
    last4: "5555",
    card_payment: payment("graphite", {
      network: "Visa",
      reminders_enabled: false,
    }),
  }),
  fixtureAccount({
    id: "acct-paylah",
    slug: "dbs-paylah",
    display_name: "DBS PayLah",
    institution: "dbs",
    kind: "paylah",
    statement_adapter_key: null,
    last4: null,
    card_payment: null,
  }),
];

export const WORST_ACCOUNTS: FinancialAccount[] = [
  ...MIXED_ACCOUNTS,
  fixtureAccount({
    id: "acct-long",
    slug: "long-name-card",
    display_name:
      "The Extraordinary International Platinum Privileges and Rewards Visa Infinite Card of Singapore",
    last4: "9999",
    card_payment: payment("yellow", {
      network: "Visa",
      statement_close_day: 28,
      due_rule_kind: "fixed_day",
      due_day_of_month: 15,
    }),
  }),
  fixtureAccount({
    id: "acct-cjk",
    slug: "cjk-card",
    display_name: "花旗银行优先里程信用卡",
    last4: null,
    card_payment: payment("blue", {
      network: "Visa",
      statement_close_day: 10,
      due_rule_kind: "fixed_day",
      due_day_of_month: 20,
    }),
  }),
];

export const MIXED_DUES: PaymentDue[] = [
  fixtureDue({
    id: "due-premiermiles",
    financial_account_id: "acct-premiermiles",
    due_date: "2026-12-06",
    status: "due_today",
    statement_balance: "1234.56",
    minimum_due: "50.00",
  }),
  fixtureDue({
    id: "due-rewards",
    financial_account_id: "acct-rewards",
    due_date: "2026-12-03",
    status: "overdue",
    statement_balance: "890.12",
    minimum_due: "40.00",
    source: {
      due_date: "edited",
      statement_balance: "from statement",
      minimum_due: "from statement",
    },
  }),
  fixtureDue({
    id: "due-wwmc",
    financial_account_id: "acct-wwmc",
    due_date: "2026-12-11",
    status: "upcoming",
    statement_balance: "2100.00",
    minimum_due: "100.00",
    source: {
      due_date: "estimated from rule",
      statement_balance: "estimated from rule",
      minimum_due: "estimated from rule",
    },
  }),
  fixtureDue({
    id: "due-ppv",
    financial_account_id: "acct-ppv",
    due_date: "2026-12-01",
    status: "paid",
    statement_balance: "450.00",
    minimum_due: "25.00",
    paid_amount: "450.00",
  }),
  fixtureDue({
    id: "due-long",
    financial_account_id: "acct-long",
    due_date: "2026-12-15",
    status: "upcoming",
    statement_balance: null,
    minimum_due: null,
    source: {
      due_date: "estimated from rule",
      statement_balance: "estimated from rule",
      minimum_due: "estimated from rule",
    },
  }),
  fixtureDue({
    id: "due-cjk",
    financial_account_id: "acct-cjk",
    due_date: "2026-12-20",
    status: "upcoming",
    statement_balance: "88.00",
    minimum_due: "10.00",
  }),
];

export const FIXTURE_DEVICES: PushDevice[] = [
  {
    id: "dev-this",
    name: "iPhone",
    created_at: "2026-11-02T02:00:00+08:00",
    last_success_at: "2026-12-05T09:00:00+08:00",
    user_agent:
      "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
  },
  {
    id: "dev-gone",
    name: "iPhone",
    created_at: "2026-07-01T09:00:00+08:00",
    last_success_at: "2026-11-01T09:00:00+08:00",
    disabled_at: "2026-12-06T09:00:00+08:00",
    user_agent:
      "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15",
  },
  {
    id: "dev-old",
    name: "iPhone",
    created_at: "2026-08-18T09:11:00+08:00",
    last_success_at: null,
    user_agent:
      "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15",
  },
];

export type CardDueShot =
  | "mixed"
  | "empty-accounts"
  | "no-rule"
  | "all-paid"
  | "none-upcoming"
  | "worst";

export type NotifyShot =
  "not-installed" | "ask" | "granted" | "denied" | "desktop";

export function accountsForShot(shot: CardDueShot): FinancialAccount[] {
  if (shot === "empty-accounts") {
    return [];
  }
  if (shot === "no-rule") {
    return MIXED_ACCOUNTS.filter(
      (account) => account.id === "acct-one" || account.id === "acct-paylah",
    ).map((account) =>
      account.kind === "credit_card"
        ? {
            ...account,
            card_payment: payment("green", {
              network: account.card_payment?.network ?? null,
              due_rule_kind: null,
              next_due: [],
            }),
          }
        : account,
    );
  }
  if (shot === "all-paid") {
    return MIXED_ACCOUNTS.filter(
      (account) => account.active && account.kind === "credit_card",
    ).slice(0, 2);
  }
  if (shot === "none-upcoming") {
    return [MIXED_ACCOUNTS[0]!];
  }
  if (shot === "worst") {
    return WORST_ACCOUNTS;
  }
  return MIXED_ACCOUNTS;
}

export function duesForShot(shot: CardDueShot): PaymentDue[] {
  if (shot === "empty-accounts" || shot === "no-rule") {
    return [];
  }
  if (shot === "all-paid") {
    return [
      fixtureDue({
        id: "due-premiermiles",
        financial_account_id: "acct-premiermiles",
        due_date: "2026-12-01",
        status: "paid",
        statement_balance: "1234.56",
      }),
      fixtureDue({
        id: "due-rewards",
        financial_account_id: "acct-rewards",
        due_date: "2026-12-02",
        status: "paid",
        statement_balance: "890.12",
      }),
    ];
  }
  if (shot === "none-upcoming") {
    return [
      fixtureDue({
        id: "due-later",
        financial_account_id: "acct-premiermiles",
        due_date: "2026-12-28",
        status: "upcoming",
      }),
    ];
  }
  if (shot === "worst") {
    return MIXED_DUES;
  }
  return MIXED_DUES.filter((due) =>
    MIXED_ACCOUNTS.some((account) => account.id === due.financial_account_id),
  );
}

export function readCardDueShot(
  search: string = typeof window === "undefined" ? "" : window.location.search,
): CardDueShot {
  const value = new URLSearchParams(search).get("shot");
  if (
    value === "empty-accounts" ||
    value === "no-rule" ||
    value === "all-paid" ||
    value === "none-upcoming" ||
    value === "worst"
  ) {
    return value;
  }
  if (new URLSearchParams(search).get("data") === "worst") {
    return "worst";
  }
  return "mixed";
}

export function readNotifyShot(
  search: string = typeof window === "undefined" ? "" : window.location.search,
): NotifyShot | null {
  const value = new URLSearchParams(search).get("notify");
  if (
    value === "not-installed" ||
    value === "ask" ||
    value === "granted" ||
    value === "denied" ||
    value === "desktop"
  ) {
    return value;
  }
  return null;
}
