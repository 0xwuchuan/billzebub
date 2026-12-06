import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";

import type { CardPaymentConfig, FinancialAccount } from "../../api";
import { useBackgroundInert } from "../../hooks/useBackgroundInert";
import { useDialogFocus } from "../../hooks/useDialogFocus";
import {
  AUTO_COLOURS,
  DEFAULT_LEAD_DAYS,
  LEAD_PRESETS,
  NETWORKS,
  defaultCardPayment,
  last4Label,
  previewNextDue,
  reminderSummary,
} from "../../lib/cardDue";
import { dayMonthLabel } from "../../lib/labels";
import { Button } from "../ui/Button";
import { CloseIcon } from "../icons";

export type CardConfigDraft = {
  display_name: string;
  last4: string;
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

function draftFromAccount(account: FinancialAccount): CardConfigDraft {
  const rule = account.card_payment ?? defaultCardPayment();
  return {
    display_name: account.display_name,
    last4: account.last4 ?? "",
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

export function CardConfig({
  account,
  open,
  narrow,
  subscribed,
  today,
  onClose,
  onOpenNotifications,
  onOpenWalletAliases,
  onSave,
}: {
  account: FinancialAccount;
  open: boolean;
  narrow: boolean;
  subscribed: boolean;
  today: Date;
  onClose: () => void;
  onOpenNotifications: () => void;
  onOpenWalletAliases: () => void;
  onSave: (account: FinancialAccount, draft: CardConfigDraft) => Promise<void>;
}) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState(() => draftFromAccount(account));
  const [saving, setSaving] = useState(false);

  useDialogFocus(panelRef);
  useBackgroundInert(narrow);
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        onClose();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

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

  if (!open) {
    return null;
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    try {
      await onSave(account, draft);
      onClose();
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
      <label className="accounts-field">
        Display name
        <input
          value={draft.display_name}
          onChange={(event) => {
            setDraft({ ...draft, display_name: event.target.value });
          }}
        />
      </label>
      <p className="muted">Last 4 {last4Label(draft.last4) ?? "•••• —"}</p>
      <fieldset className="accounts-field">
        <legend>Network</legend>
        <div className="accounts-option-list">
          {NETWORKS.map((network) => (
            <button
              key={network}
              type="button"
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
        <div className="accounts-option-list">
          {["auto", ...AUTO_COLOURS].map((colour) => (
            <button
              key={colour}
              type="button"
              aria-pressed={draft.colour === colour}
              onClick={() => {
                setDraft({ ...draft, colour });
              }}
            >
              {colour === "auto" ? "Auto" : colour}
            </button>
          ))}
        </div>
      </fieldset>
      <label className="accounts-field">
        Statement close day
        <input
          inputMode="numeric"
          value={draft.statement_close_day}
          onChange={(event) => {
            setDraft({ ...draft, statement_close_day: event.target.value });
          }}
        />
      </label>
      <fieldset className="accounts-field">
        <legend>Due rule</legend>
        <div className="accounts-option-list">
          <button
            type="button"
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
      {draft.due_rule_kind === "fixed_day" ? (
        <>
          <p className="muted">
            Days 29–31 use the last day of shorter months (28 Feb).
          </p>
          <DayGrid
            value={draft.due_day_of_month}
            onChange={(value) => {
              setDraft({ ...draft, due_day_of_month: value });
            }}
          />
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
        </label>
      ) : null}
      {preview.length > 0 ? (
        <p>
          Next due {preview.map((item) => dayMonthLabel(item.date)).join(" · ")}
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
        <p className="muted">
          If it's still unpaid, one more reminder the day after.
        </p>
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
      <label>
        <input
          type="checkbox"
          checked={draft.active}
          onChange={(event) => {
            setDraft({ ...draft, active: event.target.checked });
          }}
        />{" "}
        Card is open
      </label>
    </form>
  );

  const footer = (
    <div className={narrow ? "accounts-save-dock" : "accounts-config-footer"}>
      <Button variant="ghost" onClick={onClose} disabled={saving}>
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
    </div>
  );

  return (
    <>
      <button
        className={
          narrow ? "accounts-sheet-backdrop" : "accounts-drawer-backdrop"
        }
        type="button"
        aria-label="Close card settings"
        onClick={onClose}
      />
      <div
        ref={panelRef}
        className={narrow ? "accounts-sheet" : "accounts-drawer"}
        role="dialog"
        tabIndex={-1}
        aria-modal="true"
        aria-labelledby={titleId}
      >
        {narrow ? <div className="accounts-sheet-handle" /> : null}
        <div className="accounts-config-head">
          <div>
            <h2 id={titleId}>{account.display_name}</h2>
            <p className="muted">{last4Label(account.last4) ?? "•••• —"}</p>
          </div>
          <button className="icon-btn" type="button" onClick={onClose}>
            <CloseIcon />
            <span className="sr-only">Close</span>
          </button>
        </div>
        {body}
        {footer}
      </div>
    </>
  );
}

function DayGrid({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const selected = value === "" ? null : Number(value);
  return (
    <div className="day-grid" role="group" aria-label="Day of month">
      {Array.from({ length: 31 }, (_, index) => {
        const day = index + 1;
        return (
          <button
            key={day}
            type="button"
            className={day >= 29 ? "is-late" : undefined}
            aria-pressed={selected === day}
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
