import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";

import type {
  CardPaymentConfig,
  FinancialAccount,
  StatementAdapter,
} from "../../api";
import { isBareKey } from "../../lib/bareKey";
import {
  AUTO_COLOURS,
  DEFAULT_LEAD_DAYS,
  LEAD_PRESETS,
  NETWORKS,
  autoColourForSlug,
  daysBetween,
  defaultCardPayment,
  last4Label,
  maskLast4,
  previewNextDue,
  reminderSummary,
  sourceLabel,
  type CardColour,
} from "../../lib/cardDue";
import {
  dayMonthLabel,
  isoDate,
  issuerLabel,
  saveErrorMessage,
  weekdayDayMonth,
} from "../../lib/labels";
import { Button } from "../ui/Button";
import { AccountsOverlay } from "./AccountsOverlay";
import { cardFaceVars } from "../../lib/cardFaceStyle";
import { CardFace } from "./CardFace";

export type CardConfigDraft = {
  display_name: string;
  institution: string;
  last4: string;
  adapter_key: string;
  identifier: string;
  active: boolean;
  network: string;
  colour: string;
  due_rule_kind: CardPaymentConfig["due_rule_kind"];
  due_day_of_month: string;
  statement_close_day: string;
  due_days_after_close: string;
  reminders_enabled: boolean;
  remind_on_due_day: boolean;
  remind_when_overdue: boolean;
  reminder_lead_days: number[];
};

function draftFromAccount(account: FinancialAccount | null): CardConfigDraft {
  if (account === null) {
    return {
      display_name: "",
      institution: "",
      last4: "",
      adapter_key: "",
      identifier: "",
      active: true,
      network: "",
      colour: "auto",
      due_rule_kind: null,
      due_day_of_month: "",
      statement_close_day: "",
      due_days_after_close: "",
      reminders_enabled: true,
      remind_on_due_day: true,
      remind_when_overdue: true,
      reminder_lead_days: [...DEFAULT_LEAD_DAYS],
    };
  }
  const rule = account.card_payment ?? defaultCardPayment();
  return {
    display_name: account.display_name,
    institution: account.institution,
    last4: account.last4 ?? "",
    adapter_key: account.statement_adapter_key ?? "",
    identifier: "",
    active: account.active,
    network: rule.network ?? "",
    colour: rule.colour ?? "auto",
    due_rule_kind: rule.due_rule_kind,
    due_day_of_month:
      rule.due_day_of_month === null ? "" : String(rule.due_day_of_month),
    statement_close_day:
      rule.statement_close_day === null ? "" : String(rule.statement_close_day),
    due_days_after_close:
      rule.due_days_after_close === null
        ? ""
        : String(rule.due_days_after_close),
    reminders_enabled: rule.reminders_enabled,
    remind_on_due_day: rule.remind_on_due_day,
    remind_when_overdue: rule.remind_when_overdue,
    reminder_lead_days:
      rule.reminder_lead_days.length > 0
        ? [...rule.reminder_lead_days]
        : [...DEFAULT_LEAD_DAYS],
  };
}

function parseDay(value: string): number | null {
  if (value.trim() === "") {
    return null;
  }
  const n = Number(value);
  return Number.isInteger(n) ? n : Number.NaN;
}

function validateDraft(
  draft: CardConfigDraft,
  mode: "add" | "edit",
): Record<string, string> {
  const errors: Record<string, string> = {};
  if (draft.display_name.trim() === "") {
    errors.display_name = "Name is required.";
  }
  const digits = draft.last4.replace(/\D/g, "");
  if (draft.last4.trim() !== "" && digits.length !== 4) {
    errors.last4 = "Last 4 must be four digits.";
  }
  if (mode === "add" && draft.adapter_key === "" && draft.institution === "") {
    errors.adapter_key = "Pick an issuer or adapter.";
  }
  const closeDay = parseDay(draft.statement_close_day);
  if (
    closeDay !== null &&
    (Number.isNaN(closeDay) || closeDay < 1 || closeDay > 31)
  ) {
    errors.statement_close_day = "Close day must be between 1 and 31.";
  }
  const dueDay = parseDay(draft.due_day_of_month);
  if (dueDay !== null && (Number.isNaN(dueDay) || dueDay < 1 || dueDay > 31)) {
    errors.due_day_of_month = "Due day must be between 1 and 31.";
  }
  const after = parseDay(draft.due_days_after_close);
  if (after !== null && (Number.isNaN(after) || after < 0 || after > 60)) {
    errors.due_days_after_close = "Days after close must be between 0 and 60.";
  }
  if (draft.due_rule_kind === "fixed_day" && dueDay === null) {
    errors.due_day_of_month = "Pick a due day.";
  }
  if (draft.due_rule_kind === "days_after_close") {
    if (closeDay === null) {
      errors.statement_close_day = "Set the statement close day.";
    }
    if (after === null) {
      errors.due_days_after_close = "Set the number of days after close.";
    }
  }
  return errors;
}

function slugFromName(name: string): string {
  const slug = name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return slug === "" ? "card" : slug;
}

function uniqueIssuers(
  adapters: { key: string; institution: string }[],
): { institution: string; adapter: { key: string; institution: string } }[] {
  const seen = new Set<string>();
  const items: {
    institution: string;
    adapter: { key: string; institution: string };
  }[] = [];
  for (const adapter of adapters) {
    const key = adapter.institution.toLowerCase();
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    items.push({ institution: adapter.institution, adapter });
  }
  return items;
}

export function CardConfig({
  account,
  adapters = [],
  open,
  narrow,
  subscribed,
  today,
  onClose,
  onOpenNotifications,
  onOpenWalletAliases,
  onSave,
  onCreate,
}: {
  account: FinancialAccount | null;
  adapters?: StatementAdapter[];
  open: boolean;
  narrow: boolean;
  subscribed: boolean;
  today: Date;
  onClose: () => void;
  onOpenNotifications: () => void;
  onOpenWalletAliases: () => void;
  onSave?: (account: FinancialAccount, draft: CardConfigDraft) => Promise<void>;
  onCreate?: (draft: CardConfigDraft) => Promise<void>;
}) {
  const titleId = useId();
  const nameRef = useRef<HTMLInputElement>(null);
  const initial = useMemo(() => draftFromAccount(account), [account]);
  const [draft, setDraft] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [serverError, setServerError] = useState<string | null>(null);
  const [discarding, setDiscarding] = useState(false);
  const keepEditingRef = useRef<HTMLButtonElement>(null);
  const mode: "add" | "edit" = account === null ? "add" : "edit";
  const dirty = JSON.stringify(draft) !== JSON.stringify(initial);

  useEffect(() => {
    const frame = window.setTimeout(() => {
      nameRef.current?.focus();
    }, 0);
    return () => window.clearTimeout(frame);
  }, []);

  function requestClose() {
    if (dirty && !discarding) {
      setDiscarding(true);
      return;
    }
    onClose();
  }

  useEffect(() => {
    if (!discarding) {
      return;
    }
    keepEditingRef.current?.focus();
  }, [discarding]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        requestClose();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  });

  const preview = useMemo(() => {
    const closeDay =
      draft.statement_close_day === ""
        ? null
        : Number(draft.statement_close_day);
    if (draft.due_rule_kind === "fixed_day") {
      const dueDay =
        draft.due_day_of_month === "" ? null : Number(draft.due_day_of_month);
      return previewNextDue(
        {
          due_rule_kind: "fixed_day",
          due_day_of_month: dueDay,
          due_days_after_close: null,
          statement_close_day: Number.isFinite(closeDay) ? closeDay : null,
        },
        today,
      );
    }
    if (draft.due_rule_kind === "days_after_close") {
      const days =
        draft.due_days_after_close === ""
          ? null
          : Number(draft.due_days_after_close);
      return previewNextDue(
        {
          due_rule_kind: "days_after_close",
          due_day_of_month: null,
          due_days_after_close: Number.isFinite(days) ? days : null,
          statement_close_day: Number.isFinite(closeDay) ? closeDay : null,
        },
        today,
      );
    }
    return [];
  }, [draft, today]);

  const previewColour: Exclude<CardColour, "auto"> =
    draft.colour === "graphite" ||
    AUTO_COLOURS.includes(draft.colour as (typeof AUTO_COLOURS)[number])
      ? (draft.colour as Exclude<CardColour, "auto">)
      : autoColourForSlug(slugFromName(draft.display_name || "card"));

  const faceAccount: FinancialAccount = account ?? {
    id: "new",
    slug: slugFromName(draft.display_name || "card"),
    display_name: draft.display_name || "Card name",
    institution: draft.institution || "Issuer",
    kind: "credit_card",
    default_currency: "SGD",
    statement_adapter_key: draft.adapter_key || null,
    active: draft.active,
    password_configured: false,
    inbox_ready: false,
    aliases: [],
    last4: maskLast4(draft.last4),
    card_payment: defaultCardPayment(),
  };

  if (!open) {
    return null;
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const nextErrors = validateDraft(draft, mode);
    setErrors(nextErrors);
    setServerError(null);
    if (Object.keys(nextErrors).length > 0) {
      return;
    }
    setSaving(true);
    try {
      if (mode === "add") {
        await onCreate?.(draft);
      } else if (account !== null) {
        await onSave?.(account, draft);
      }
      onClose();
    } catch (error) {
      setServerError(saveErrorMessage(error));
    } finally {
      setSaving(false);
    }
  }

  const body = (
    <form
      id="card-config-form"
      className="accounts-config-body"
      onSubmit={onSubmit}
    >
      <div className="accounts-config-preview">
        <CardFace
          account={faceAccount}
          preview={{
            display_name: draft.display_name || "Card name",
            institution: draft.institution || "Issuer",
            last4: maskLast4(draft.last4),
            network: draft.network === "" ? null : draft.network,
            colour: previewColour,
          }}
        />
      </div>
      <label className="accounts-field">
        Name
        <input
          ref={nameRef}
          value={draft.display_name}
          autoComplete="off"
          onChange={(event) => {
            setDraft({ ...draft, display_name: event.target.value });
          }}
        />
        {errors.display_name ? (
          <p className="field-error">{errors.display_name}</p>
        ) : null}
      </label>
      <div className="accounts-field">
        <span id="card-issuer-label">Issuer</span>
        {mode === "edit" ? (
          <p
            className="accounts-issuer-readout"
            aria-labelledby="card-issuer-label"
          >
            {issuerLabel(draft.institution) || "—"}
          </p>
        ) : adapters.length > 0 ? (
          <div
            className="accounts-option-list"
            role="listbox"
            aria-labelledby="card-issuer-label"
            aria-required="true"
          >
            {uniqueIssuers(adapters).map((item) => {
              const selected =
                draft.adapter_key === item.adapter.key ||
                (draft.adapter_key === "" &&
                  draft.institution.toLowerCase() ===
                    item.institution.toLowerCase());
              return (
                <button
                  key={item.institution}
                  type="button"
                  role="option"
                  aria-selected={selected}
                  aria-pressed={selected}
                  onClick={() => {
                    setDraft({
                      ...draft,
                      adapter_key: item.adapter.key,
                      institution: item.institution,
                    });
                  }}
                >
                  {issuerLabel(item.institution)}
                </button>
              );
            })}
          </div>
        ) : (
          <input
            aria-labelledby="card-issuer-label"
            value={draft.institution}
            onChange={(event) => {
              setDraft({ ...draft, institution: event.target.value });
            }}
          />
        )}
        {errors.adapter_key ? (
          <p className="field-error">{errors.adapter_key}</p>
        ) : null}
      </div>
      <label className="accounts-field">
        Last 4
        <input
          inputMode="numeric"
          autoComplete="off"
          value={draft.last4}
          onChange={(event) => {
            setDraft({ ...draft, last4: event.target.value });
          }}
        />
        {errors.last4 ? <p className="field-error">{errors.last4}</p> : null}
      </label>
      <fieldset className="accounts-field">
        <legend>Network</legend>
        <div className="segmented" role="radiogroup" aria-label="Network">
          {NETWORKS.map((network) => (
            <button
              key={network}
              type="button"
              role="radio"
              aria-checked={draft.network === network}
              aria-pressed={draft.network === network}
              onClick={() => {
                setDraft({ ...draft, network });
              }}
            >
              {network}
            </button>
          ))}
        </div>
      </fieldset>
      <fieldset className="accounts-field">
        <legend>Colour</legend>
        <div className="swatch-list" role="radiogroup" aria-label="Colour">
          {(["auto", ...AUTO_COLOURS] as const).map((colour) => {
            const resolved =
              colour === "auto"
                ? autoColourForSlug(slugFromName(draft.display_name || "card"))
                : colour;
            return (
              <button
                key={colour}
                className="swatch"
                type="button"
                role="radio"
                aria-label={colour}
                aria-checked={draft.colour === colour}
                aria-pressed={draft.colour === colour}
                style={cardFaceVars(resolved)}
                onClick={() => {
                  setDraft({ ...draft, colour });
                }}
              />
            );
          })}
        </div>
      </fieldset>
      <fieldset className="accounts-field">
        <legend>Due rule</legend>
        <div className="segmented" role="radiogroup" aria-label="Due rule">
          <button
            type="button"
            role="radio"
            aria-checked={draft.due_rule_kind === "fixed_day"}
            aria-pressed={draft.due_rule_kind === "fixed_day"}
            onClick={() => {
              setDraft({
                ...draft,
                due_rule_kind: "fixed_day",
                due_days_after_close: "",
              });
            }}
          >
            Day of month
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={draft.due_rule_kind === "days_after_close"}
            aria-pressed={draft.due_rule_kind === "days_after_close"}
            onClick={() => {
              setDraft({
                ...draft,
                due_rule_kind: "days_after_close",
                due_day_of_month: "",
              });
            }}
          >
            Days after close
          </button>
        </div>
      </fieldset>
      {draft.due_rule_kind === "days_after_close" ? (
        <label className="accounts-field">
          Statement close day
          <input
            inputMode="numeric"
            value={draft.statement_close_day}
            onChange={(event) => {
              setDraft({ ...draft, statement_close_day: event.target.value });
            }}
          />
          {errors.statement_close_day ? (
            <p className="field-error">{errors.statement_close_day}</p>
          ) : null}
        </label>
      ) : null}
      {draft.due_rule_kind === "fixed_day" ? (
        <>
          <p className="muted">
            Days 29–31 use the last day of shorter months (28 Feb).
          </p>
          <DayGrid
            value={draft.due_day_of_month}
            onChange={(value) => {
              setDraft({ ...draft, due_day_of_month: value });
              setErrors((current) => {
                const next = { ...current };
                delete next.due_day_of_month;
                return next;
              });
            }}
          />
          {errors.due_day_of_month ? (
            <p className="field-error">{errors.due_day_of_month}</p>
          ) : null}
        </>
      ) : null}
      {draft.due_rule_kind === "days_after_close" ? (
        <label className="accounts-field">
          Days after close
          <input
            inputMode="numeric"
            value={draft.due_days_after_close}
            onChange={(event) => {
              setDraft({ ...draft, due_days_after_close: event.target.value });
            }}
          />
          {errors.due_days_after_close ? (
            <p className="field-error">{errors.due_days_after_close}</p>
          ) : null}
        </label>
      ) : null}
      {preview.length > 0 ? (
        <p>
          Next due{" "}
          {preview
            .map((item) => {
              const days = daysBetween(isoDate(today), item.date);
              const when =
                days === 0
                  ? "today"
                  : days === 1
                    ? "in 1 day"
                    : `in ${days} days`;
              return `${weekdayDayMonth(item.date)} · ${when} · ${sourceLabel(item.source)}`;
            })
            .join("; ")}
        </p>
      ) : null}
      {draft.due_rule_kind === "days_after_close" &&
      draft.statement_close_day !== "" &&
      draft.due_days_after_close !== "" &&
      preview[0] !== undefined ? (
        <p className="muted">
          Statement closes on day {draft.statement_close_day}; due{" "}
          {draft.due_days_after_close} days later falls on{" "}
          {dayMonthLabel(preview[0].date)}.
        </p>
      ) : null}

      <fieldset className="accounts-field">
        <legend>Reminders</legend>
        <label>
          <input
            type="checkbox"
            checked={draft.reminders_enabled}
            onChange={(event) => {
              setDraft({ ...draft, reminders_enabled: event.target.checked });
            }}
          />{" "}
          Reminders on
        </label>
        <p className="muted">Push to your iPhone at 9:00 AM Singapore time</p>
        <div className="lead-chips" aria-label="Days before">
          {LEAD_PRESETS.map((day) => (
            <button
              key={day}
              className="lead-chip"
              type="button"
              aria-pressed={draft.reminder_lead_days.includes(day)}
              onClick={() => {
                const has = draft.reminder_lead_days.includes(day);
                setDraft({
                  ...draft,
                  reminder_lead_days: has
                    ? draft.reminder_lead_days.filter((item) => item !== day)
                    : [...draft.reminder_lead_days, day],
                });
              }}
            >
              {day}
            </button>
          ))}
        </div>
        <label>
          <input
            type="checkbox"
            checked={draft.remind_on_due_day}
            onChange={(event) => {
              setDraft({ ...draft, remind_on_due_day: event.target.checked });
            }}
          />{" "}
          Morning of the due date, if unpaid
        </label>
        <label>
          <input
            type="checkbox"
            checked={draft.remind_when_overdue}
            onChange={(event) => {
              setDraft({
                ...draft,
                remind_when_overdue: event.target.checked,
              });
            }}
          />{" "}
          If it is still unpaid, remind me the day after
        </label>
        <p className="muted">
          {reminderSummary({
            ...defaultCardPayment(),
            reminders_enabled: draft.reminders_enabled,
            remind_on_due_day: draft.remind_on_due_day,
            remind_when_overdue: draft.remind_when_overdue,
            reminder_lead_days: draft.reminder_lead_days,
          })}
        </p>
        {!subscribed ? (
          <p className="accounts-warning">
            <span className="status-dot is-due_today" aria-hidden="true" />
            No device will receive these yet.{" "}
            <button
              className="text-link"
              type="button"
              onClick={onOpenNotifications}
            >
              Turn on notifications on your iPhone
            </button>
          </p>
        ) : null}
      </fieldset>

      {account !== null ? (
        <p>
          Wallet aliases: {account.aliases.length} ·{" "}
          <button
            className="text-link"
            type="button"
            onClick={onOpenWalletAliases}
          >
            Manage →
          </button>
        </p>
      ) : null}
      <label>
        <input
          type="checkbox"
          checked={draft.active}
          onChange={(event) => {
            setDraft({ ...draft, active: event.target.checked });
          }}
        />{" "}
        This card is active
      </label>
      {mode === "add" || account !== null ? (
        <details className="accounts-import">
          <summary>Statement import</summary>
          {mode === "edit" ? (
            <label className="accounts-field">
              Statement close day
              <input
                inputMode="numeric"
                value={draft.statement_close_day}
                onChange={(event) => {
                  setDraft({
                    ...draft,
                    statement_close_day: event.target.value,
                  });
                }}
              />
            </label>
          ) : (
            <p className="muted">
              Adapter {draft.adapter_key || "not set"}. Identifier can be the
              last 4.
            </p>
          )}
        </details>
      ) : null}
    </form>
  );

  const footer = (
    <div className={narrow ? "accounts-save-dock" : "accounts-config-footer"}>
      {serverError !== null ? (
        <p className="field-error accounts-config-error" role="alert">
          {serverError}
        </p>
      ) : null}
      {discarding ? (
        <div className="discard-bar">
          <span>Discard changes?</span>
          <Button
            ref={keepEditingRef}
            variant="ghost"
            onClick={() => {
              setDiscarding(false);
            }}
          >
            Keep editing
          </Button>
          <Button variant="primary" onClick={onClose}>
            Discard
          </Button>
        </div>
      ) : (
        <>
          <Button variant="ghost" onClick={requestClose} disabled={saving}>
            Cancel
          </Button>
          <Button
            variant="primary"
            type="submit"
            form="card-config-form"
            disabled={saving}
          >
            Save
          </Button>
        </>
      )}
    </div>
  );

  return (
    <AccountsOverlay
      narrow={narrow}
      titleId={titleId}
      title={account?.display_name ?? "Add card"}
      subtitle={last4Label(draft.last4 || account?.last4) ?? "•••• —"}
      onClose={requestClose}
      footer={footer}
    >
      {body}
    </AccountsOverlay>
  );
}

function DayGrid({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const selected = value === "" ? 1 : Number(value);
  const current = Number.isFinite(selected) ? selected : 1;

  function move(event: ReactKeyboardEvent<HTMLDivElement>) {
    let next: number;
    if (isBareKey(event.nativeEvent, "ArrowRight")) {
      next = Math.min(31, current + 1);
    } else if (isBareKey(event.nativeEvent, "ArrowLeft")) {
      next = Math.max(1, current - 1);
    } else if (isBareKey(event.nativeEvent, "ArrowDown")) {
      next = Math.min(31, current + 7);
    } else if (isBareKey(event.nativeEvent, "ArrowUp")) {
      next = Math.max(1, current - 7);
    } else {
      return;
    }
    event.preventDefault();
    onChange(String(next));
    const button = event.currentTarget.querySelector<HTMLButtonElement>(
      `[data-day="${next}"]`,
    );
    button?.focus();
  }

  return (
    <div
      className="day-grid"
      role="listbox"
      aria-label="Day of month"
      onKeyDown={move}
    >
      {Array.from({ length: 31 }, (_, index) => {
        const day = index + 1;
        const pressed = current === day && value !== "";
        return (
          <button
            key={day}
            type="button"
            data-day={day}
            className={day >= 29 ? "is-late" : undefined}
            role="option"
            aria-selected={pressed}
            aria-pressed={pressed}
            tabIndex={day === current ? 0 : -1}
            onClick={() => {
              onChange(String(day));
            }}
          >
            {day}
          </button>
        );
      })}
    </div>
  );
}
