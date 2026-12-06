import type {
  CardPaymentConfig,
  FinancialAccount,
  NextDue,
  PaymentDue,
} from "../api";
import { formatUnsigned } from "./money";
import { dayMonthLabel, isoDate, weekdayDayMonth } from "./labels";

export const LEAD_PRESETS = [7, 5, 3, 2, 1] as const;
export const DEFAULT_LEAD_DAYS = [5, 1] as const;
export const AUTO_COLOURS = [
  "blue",
  "purple",
  "magenta",
  "orange",
  "green",
  "yellow",
] as const;
export const NETWORKS = [
  "Visa",
  "Mastercard",
  "Amex",
  "UnionPay",
  "Other",
] as const;

export type AutoColour = (typeof AUTO_COLOURS)[number];
export type CardColour = AutoColour | "auto" | "graphite";
export type PaymentStatus = PaymentDue["status"];

export const SOURCE_LABELS = {
  "from statement": "from statement",
  edited: "edited",
  "estimated from rule": "estimated from rule",
} as const;

export function parseIsoDay(iso: string): Date {
  const [year, month, day] = iso.split("-").map(Number);
  return new Date(year ?? 1970, (month ?? 1) - 1, day ?? 1);
}

export function daysBetween(fromIso: string, toIso: string): number {
  const from = parseIsoDay(fromIso);
  const to = parseIsoDay(toIso);
  return Math.round((to.getTime() - from.getTime()) / 86_400_000);
}

export function autoColourForSlug(slug: string): AutoColour {
  let hash = 0;
  for (let index = 0; index < slug.length; index += 1) {
    hash = (hash * 33 + slug.charCodeAt(index)) >>> 0;
  }
  const colour = AUTO_COLOURS[hash % AUTO_COLOURS.length];
  return colour ?? "blue";
}

export function resolveCardColour(
  account: FinancialAccount,
): Exclude<CardColour, "auto"> {
  if (!account.active) {
    return "graphite";
  }
  const chosen = account.card_payment?.colour;
  if (chosen === "graphite") {
    return "graphite";
  }
  if (
    chosen === "blue" ||
    chosen === "purple" ||
    chosen === "magenta" ||
    chosen === "orange" ||
    chosen === "green" ||
    chosen === "yellow"
  ) {
    return chosen;
  }
  return autoColourForSlug(account.slug);
}

export function colourToken(colour: Exclude<CardColour, "auto">): string {
  if (colour === "graphite") {
    return "var(--bz-chart-2)";
  }
  return `var(--bz-hue-${colour})`;
}

export function maskLast4(last4: string | null | undefined): string | null {
  if (last4 === null || last4 === undefined || last4 === "") {
    return null;
  }
  const digits = last4.replace(/\D/g, "");
  if (digits.length < 4) {
    return digits === "" ? null : digits;
  }
  return digits.slice(-4);
}

export function last4Label(last4: string | null | undefined): string | null {
  const digits = maskLast4(last4);
  return digits === null ? null : `•••• ${digits}`;
}

export function isCreditCard(account: FinancialAccount): boolean {
  return account.kind === "credit_card";
}

export function hasDueRule(account: FinancialAccount): boolean {
  const rule = account.card_payment;
  return rule !== undefined && rule !== null && rule.due_rule_kind !== null;
}

export function sourceLabel(source: string): string {
  if (source in SOURCE_LABELS) {
    return SOURCE_LABELS[source as keyof typeof SOURCE_LABELS];
  }
  return source;
}

export function statusLabel(due: PaymentDue, today: Date): string {
  if (due.status === "paid") {
    const paidDay =
      due.paid_at === null ? due.due_date : due.paid_at.slice(0, 10);
    if (paidDay === due.due_date) {
      return `Paid ${dayMonthLabel(paidDay)}`;
    }
    return `Paid ${dayMonthLabel(paidDay)} · for ${dayMonthLabel(due.due_date)}`;
  }
  if (due.status === "due_today") {
    return "Due today";
  }
  if (due.status === "overdue") {
    const days = Math.max(1, daysBetween(due.due_date, isoDate(today)));
    return `Overdue ${days} ${days === 1 ? "day" : "days"} · was ${weekdayDayMonth(due.due_date)}`;
  }
  const days = daysBetween(isoDate(today), due.due_date);
  if (days === 1) {
    return "in 1 day";
  }
  return `in ${days} days`;
}

export function tileStatusLabel(due: PaymentDue | null): string {
  if (due === null) {
    return "Set due rule";
  }
  if (due.status === "paid") {
    return "Paid";
  }
  if (due.status === "due_today") {
    return "Due today";
  }
  if (due.status === "overdue") {
    return "Overdue";
  }
  return "Upcoming";
}

export function formatDueAmount(
  amount: string | null,
  currency = "SGD",
): string {
  if (amount === null || amount === "") {
    return "—";
  }
  return formatUnsigned({ amount, currency });
}

export function dueAmountLine(due: PaymentDue | null): string {
  if (due === null) {
    return "—";
  }
  return formatDueAmount(due.statement_balance, due.currency);
}

export function dayInMonth(monthIndex: number, day: number): Date {
  const year = Math.floor(monthIndex / 12);
  const month = monthIndex % 12;
  const last = new Date(year, month + 1, 0).getDate();
  return new Date(year, month, Math.min(day, last));
}

export function previewNextDue(
  rule: Pick<
    CardPaymentConfig,
    | "due_rule_kind"
    | "due_day_of_month"
    | "due_days_after_close"
    | "statement_close_day"
  >,
  today: Date,
): NextDue[] {
  if (rule.due_rule_kind === null) {
    return [];
  }
  if (rule.due_rule_kind === "fixed_day" && rule.due_day_of_month === null) {
    return [];
  }
  if (
    rule.due_rule_kind === "days_after_close" &&
    (rule.statement_close_day === null || rule.due_days_after_close === null)
  ) {
    return [];
  }
  const monthIndex = today.getFullYear() * 12 + today.getMonth();
  const lookback = Math.floor((rule.due_days_after_close ?? 0) / 28) + 2;
  const result: NextDue[] = [];
  for (let index = monthIndex - lookback; index < monthIndex + 4; index += 1) {
    const close = dayInMonth(
      index,
      rule.statement_close_day ?? rule.due_day_of_month ?? 1,
    );
    let due: Date;
    if (rule.due_rule_kind === "days_after_close") {
      due = new Date(close);
      due.setDate(due.getDate() + (rule.due_days_after_close ?? 0));
    } else {
      due = dayInMonth(index, rule.due_day_of_month ?? 1);
      if (rule.statement_close_day !== null && due <= close) {
        due = dayInMonth(index + 1, rule.due_day_of_month ?? 1);
      }
    }
    if (
      due >= new Date(today.getFullYear(), today.getMonth(), today.getDate())
    ) {
      result.push({ date: isoDate(due), source: "estimated from rule" });
    }
    if (result.length === 2) {
      break;
    }
  }
  return result;
}

export function latestDueForAccount(
  dues: PaymentDue[],
  accountId: string,
  today: Date,
): PaymentDue | null {
  const todayKey = isoDate(today);
  const matches = dues.filter((due) => due.financial_account_id === accountId);
  if (matches.length === 0) {
    return null;
  }
  const unpaid = matches.filter((due) => due.status !== "paid");
  const pool = unpaid.length > 0 ? unpaid : matches;
  pool.sort((left, right) => {
    const leftRank = urgencyRank(left, todayKey);
    const rightRank = urgencyRank(right, todayKey);
    if (leftRank !== rightRank) {
      return leftRank - rightRank;
    }
    return left.due_date.localeCompare(right.due_date);
  });
  return pool[0] ?? null;
}

function urgencyRank(due: PaymentDue, todayKey: string): number {
  if (due.status === "overdue") {
    return 0;
  }
  if (due.status === "due_today" || due.due_date === todayKey) {
    return 1;
  }
  if (due.status === "upcoming") {
    return 2;
  }
  return 3;
}

export function monthStart(today: Date): string {
  return `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-01`;
}

export function isPaidThisCycle(due: PaymentDue, today: Date): boolean {
  if (due.status !== "paid") {
    return false;
  }
  const start = monthStart(today);
  const paidDay =
    due.paid_at === null ? due.due_date : due.paid_at.slice(0, 10);
  return due.due_date >= start && paidDay >= start;
}

export function upcomingStripItems(
  accounts: FinancialAccount[],
  dues: PaymentDue[],
  today: Date,
  windowDays = 14,
): PaymentDue[] {
  const todayKey = isoDate(today);
  const horizon = isoDate(
    new Date(
      today.getFullYear(),
      today.getMonth(),
      today.getDate() + windowDays,
    ),
  );
  const cards = new Set(
    accounts
      .filter((account) => isCreditCard(account) && account.active)
      .map((account) => account.id),
  );
  const unpaid = dues
    .filter((due) => cards.has(due.financial_account_id))
    .filter((due) => {
      if (due.status === "overdue" || due.status === "due_today") {
        return true;
      }
      if (due.status === "paid") {
        return false;
      }
      return due.due_date >= todayKey && due.due_date <= horizon;
    });
  // Paid history is never Upcoming. Paid-this-cycle cells sit beside unpaid items only.
  const paid = dues.filter(
    (due) => cards.has(due.financial_account_id) && isPaidThisCycle(due, today),
  );
  const items = unpaid.length === 0 ? [] : [...unpaid, ...paid];
  return items.sort((left, right) => {
    const leftRank = urgencyRank(left, todayKey);
    const rightRank = urgencyRank(right, todayKey);
    if (leftRank !== rightRank) {
      return leftRank - rightRank;
    }
    return left.due_date.localeCompare(right.due_date);
  });
}

export function nextDateAfterHorizon(
  accounts: FinancialAccount[],
  dues: PaymentDue[],
  today: Date,
  windowDays = 14,
): string | null {
  const todayKey = isoDate(today);
  const horizon = isoDate(
    new Date(
      today.getFullYear(),
      today.getMonth(),
      today.getDate() + windowDays,
    ),
  );
  const cards = accounts.filter(
    (account) => isCreditCard(account) && account.active,
  );
  const ids = new Set(cards.map((account) => account.id));
  const dates: string[] = [];
  for (const due of dues) {
    if (!ids.has(due.financial_account_id)) {
      continue;
    }
    if (due.status === "paid") {
      continue;
    }
    if (due.due_date > horizon) {
      dates.push(due.due_date);
    }
  }
  for (const account of cards) {
    for (const next of account.card_payment?.next_due ?? []) {
      if (next.date > horizon && next.date >= todayKey) {
        dates.push(next.date);
      }
    }
  }
  dates.sort();
  return dates[0] ?? null;
}

export function stripEmptyReason(
  accounts: FinancialAccount[],
  dues: PaymentDue[],
  today: Date,
): "no-cards" | "no-rule" | "all-paid" | "none-upcoming" | null {
  const cards = accounts.filter((account) => isCreditCard(account));
  const activeCards = cards.filter((account) => account.active);
  if (activeCards.length === 0) {
    return "no-cards";
  }
  if (!activeCards.some((account) => hasDueRule(account))) {
    return "no-rule";
  }
  const items = upcomingStripItems(accounts, dues, today);
  if (items.length > 0) {
    return null;
  }
  const ids = new Set(activeCards.map((account) => account.id));
  const unpaid = dues.filter(
    (due) => ids.has(due.financial_account_id) && due.status !== "paid",
  );
  if (unpaid.length === 0) {
    return "all-paid";
  }
  return "none-upcoming";
}

export function cardsMissingDueRule(accounts: FinancialAccount[]): number {
  return accounts.filter(
    (account) =>
      isCreditCard(account) && account.active && !hasDueRule(account),
  ).length;
}

export function stripEmptyCopy(
  reason: ReturnType<typeof stripEmptyReason>,
  nextDate: string | null = null,
  cardsWithoutRule = 0,
): { title: string; action: string } | null {
  if (reason === "no-cards") {
    return {
      title: "Add a card to track payment due dates",
      action: "Add card",
    };
  }
  if (reason === "no-rule") {
    const count = Math.max(1, cardsWithoutRule);
    return {
      title: `Set a due date for ${count} ${count === 1 ? "card" : "cards"} to get payment reminders`,
      action: "Set up →",
    };
  }
  const next = nextDate === null ? "" : ` · Next: ${dayMonthLabel(nextDate)}`;
  if (reason === "all-paid") {
    return {
      title: `All card payments paid up${next}`,
      action: "All payments →",
    };
  }
  if (reason === "none-upcoming") {
    return {
      title: `Nothing due in the next 14 days${next}`,
      action: "All payments →",
    };
  }
  return null;
}

export type PaymentGroups = {
  attention: PaymentDue[];
  upcoming: PaymentDue[];
  paid: PaymentDue[];
};

export function threeMonthFloor(today: Date): string {
  const cursor = new Date(today.getFullYear(), today.getMonth() - 3, 1);
  return isoDate(cursor);
}

export function paymentsInWindow(
  dues: PaymentDue[],
  today: Date,
): PaymentGroups {
  const floor = threeMonthFloor(today);
  const byDate = (left: PaymentDue, right: PaymentDue) =>
    left.due_date.localeCompare(right.due_date) ||
    left.id.localeCompare(right.id);
  const attention = dues
    .filter((due) => due.status === "overdue" || due.status === "due_today")
    .sort(byDate);
  const upcoming = dues.filter((due) => due.status === "upcoming").sort(byDate);
  const paid = dues
    .filter((due) => due.status === "paid" && due.due_date >= floor)
    .sort((left, right) => byDate(right, left));
  return { attention, upcoming, paid };
}

export type AccountSection = {
  id: string;
  label: string;
  accounts: FinancialAccount[];
};

export function accountSections(accounts: FinancialAccount[]): {
  open: AccountSection[];
  closed: FinancialAccount[];
} {
  const open = accounts.filter((account) => account.active);
  const closed = accounts.filter((account) => !account.active);
  const groups = new Map<string, FinancialAccount[]>();
  for (const account of open) {
    const key = account.kind === "credit_card" ? "credit_card" : "other";
    const list = groups.get(key) ?? [];
    list.push(account);
    groups.set(key, list);
  }
  const openSections: AccountSection[] = [];
  const cards = groups.get("credit_card");
  if (cards !== undefined) {
    openSections.push({
      id: "credit_card",
      label: "Credit card",
      accounts: cards,
    });
  }
  const other = groups.get("other");
  if (other !== undefined) {
    openSections.push({
      id: "other",
      label: "Other accounts",
      accounts: other,
    });
  }
  return { open: openSections, closed };
}

export function truncatePushTitle(name: string, limit = 20): string {
  if (name.length <= limit) {
    return name;
  }
  return `${name.slice(0, Math.max(0, limit - 1)).trimEnd()}…`;
}

export function reminderSummary(
  config: CardPaymentConfig | null | undefined,
): string {
  if (config === null || config === undefined || !config.reminders_enabled) {
    return "Reminders off";
  }
  const leads = [...config.reminder_lead_days].sort((a, b) => b - a);
  const parts = leads.map((day) => `${day}d`);
  if (config.remind_on_due_day) {
    parts.push("due day");
  }
  if (config.remind_when_overdue) {
    parts.push("overdue");
  }
  if (parts.length === 0) {
    return "Reminders on";
  }
  return parts.join(" · ");
}

export function defaultCardPayment(): CardPaymentConfig {
  return {
    network: null,
    colour: "auto",
    statement_close_day: null,
    due_rule_kind: null,
    due_day_of_month: null,
    due_days_after_close: null,
    reminders_enabled: true,
    remind_on_due_day: true,
    remind_when_overdue: true,
    reminder_lead_days: [...DEFAULT_LEAD_DAYS],
    next_due: [],
  };
}

const PAID_AMOUNT = /^(?:\d+)(?:\.\d{1,2})?$/;

export function parsePaidAmount(value: string): string | null | "invalid" {
  const trimmed = value.trim();
  if (trimmed === "") {
    return null;
  }
  if (!PAID_AMOUNT.test(trimmed)) {
    return "invalid";
  }
  return trimmed;
}
