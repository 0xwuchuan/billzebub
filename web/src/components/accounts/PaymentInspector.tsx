import { useEffect, useId, useRef, useState, type FormEvent } from "react";

import type { FinancialAccount, PaymentDue } from "../../api";
import {
  formatDueAmount,
  last4Label,
  parsePaidAmount,
  sourceLabel,
  statusLabel,
} from "../../lib/cardDue";
import { dayMonthLabel } from "../../lib/labels";
import { Button } from "../ui/Button";
import { AccountsOverlay } from "./AccountsOverlay";
import { StatusDot } from "./StatusDot";

export function PaymentInspector({
  due,
  account,
  today,
  narrow,
  missing = false,
  onClose,
  onMarkPaid,
  onUndoPaid,
  onSave,
  onReset,
}: {
  due: PaymentDue | null;
  account: FinancialAccount | null;
  today: Date;
  narrow: boolean;
  missing?: boolean;
  onClose: () => void;
  onMarkPaid: (id: string, paidAmount?: string | null) => void;
  onUndoPaid: (id: string) => void;
  onSave: (
    id: string,
    patch: {
      due_date?: string;
      statement_balance?: string | null;
      minimum_due?: string | null;
    },
  ) => Promise<void>;
  onReset: (id: string) => Promise<void>;
}) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const [editing, setEditing] = useState(false);
  const [dueDate, setDueDate] = useState(due?.due_date ?? "");
  const [balance, setBalance] = useState(due?.statement_balance ?? "");
  const [minimum, setMinimum] = useState(due?.minimum_due ?? "");
  const [paidAmount, setPaidAmount] = useState(
    due?.paid_amount ?? due?.statement_balance ?? "",
  );
  const [amountError, setAmountError] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);

  useEffect(() => {
    if (!narrow) {
      return;
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        onClose();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [narrow, onClose]);

  useEffect(() => {
    if (due !== null && due.status !== "paid" && narrow) {
      panelRef.current?.querySelector<HTMLButtonElement>(".mark-paid")?.focus();
    }
  }, [due, narrow]);

  if (due === null && !missing) {
    return null;
  }

  const title = account?.display_name ?? "Payment";
  const last4 = last4Label(account?.last4) ?? "•••• —";
  const edited = due !== null && due.source.due_date === "edited";

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (due === null) {
      return;
    }
    await onSave(due.id, {
      due_date: dueDate,
      statement_balance: balance === "" ? null : balance,
      minimum_due: minimum === "" ? null : minimum,
    });
    setEditing(false);
  }

  function markPaid() {
    if (due === null) {
      return;
    }
    const parsed = parsePaidAmount(paidAmount);
    if (parsed === "invalid") {
      setAmountError("Enter an amount like 123.45");
      return;
    }
    setAmountError(null);
    onMarkPaid(due.id, parsed);
  }

  const body =
    due === null ? (
      <p role="status">That payment is no longer there.</p>
    ) : (
      <>
        <p>
          <StatusDot status={due.status} /> {statusLabel(due, today)}
        </p>
        {editing ? (
          <form className="stack" onSubmit={submit}>
            <label className="accounts-field">
              Due date
              <input
                type="date"
                value={dueDate}
                onChange={(event) => {
                  setDueDate(event.target.value);
                }}
              />
            </label>
            <label className="accounts-field">
              Statement balance
              <input
                value={balance}
                onChange={(event) => {
                  setBalance(event.target.value);
                }}
              />
            </label>
            <label className="accounts-field">
              Minimum due
              <input
                value={minimum}
                onChange={(event) => {
                  setMinimum(event.target.value);
                }}
              />
            </label>
            <Button variant="primary" type="submit">
              Save
            </Button>
          </form>
        ) : (
          <dl className="accounts-field">
            <div>
              <dt>Due date</dt>
              <dd>
                {dayMonthLabel(due.due_date)} ·{" "}
                {sourceLabel(due.source.due_date)}
                {edited ? (
                  confirmReset ? (
                    <>
                      {" "}
                      Reset due date, balance and minimum?{" "}
                      <button
                        className="text-link"
                        type="button"
                        onClick={() => {
                          void onReset(due.id);
                          setConfirmReset(false);
                        }}
                      >
                        Confirm
                      </button>{" "}
                      <button
                        className="text-link"
                        type="button"
                        onClick={() => {
                          setConfirmReset(false);
                        }}
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <>
                      {" "}
                      <button
                        className="text-link"
                        type="button"
                        onClick={() => {
                          setConfirmReset(true);
                        }}
                      >
                        Reset
                      </button>
                    </>
                  )
                ) : null}
              </dd>
            </div>
            <div>
              <dt>Statement balance</dt>
              <dd>
                {formatDueAmount(due.statement_balance, due.currency)} ·{" "}
                {sourceLabel(due.source.statement_balance)}
              </dd>
            </div>
            <div>
              <dt>Minimum due</dt>
              <dd>
                {formatDueAmount(due.minimum_due, due.currency)} ·{" "}
                {sourceLabel(due.source.minimum_due)}
              </dd>
            </div>
            <div>
              <dt>Paid amount</dt>
              <dd>
                <input
                  value={paidAmount}
                  inputMode="decimal"
                  aria-label="Paid amount"
                  onChange={(event) => {
                    setPaidAmount(event.target.value);
                    setAmountError(null);
                  }}
                />
                {amountError !== null ? (
                  <p className="field-error">{amountError}</p>
                ) : null}
              </dd>
            </div>
          </dl>
        )}
        <div className="accounts-focus-actions">
          {due.status === "paid" ? (
            <Button
              variant="outline"
              onClick={() => {
                onUndoPaid(due.id);
              }}
            >
              Undo paid
            </Button>
          ) : (
            <Button
              variant="primary"
              className="mark-paid is-urgent"
              onClick={markPaid}
            >
              Mark paid
            </Button>
          )}
          <Button
            variant="ghost"
            onClick={() => {
              setEditing((value) => !value);
            }}
          >
            {editing ? "Cancel" : "Edit"}
          </Button>
        </div>
      </>
    );

  if (narrow) {
    return (
      <AccountsOverlay
        narrow
        titleId={titleId}
        title={title}
        subtitle={last4}
        onClose={onClose}
      >
        <div className="accounts-inspector-body">{body}</div>
      </AccountsOverlay>
    );
  }

  return (
    <aside className="accounts-inspector-desktop" aria-labelledby={titleId}>
      <div className="accounts-inspector-head">
        <div>
          <h2 id={titleId}>{title}</h2>
          <p className="muted">{last4}</p>
        </div>
        <button className="icon-btn" type="button" onClick={onClose}>
          <span className="sr-only">Close</span>×
        </button>
      </div>
      <div className="accounts-inspector-body">{body}</div>
    </aside>
  );
}
