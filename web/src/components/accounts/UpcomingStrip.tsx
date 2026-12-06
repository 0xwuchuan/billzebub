import type { FinancialAccount, PaymentDue } from "../../api";
import {
  dueAmountLine,
  formatDueAmount,
  last4Label,
  statusLabel,
  cardsMissingDueRule,
  nextDateAfterHorizon,
  stripEmptyCopy,
  stripEmptyReason,
  upcomingStripItems,
} from "../../lib/cardDue";
import { dayMonthLabel } from "../../lib/labels";
import { Button } from "../ui/Button";
import { StatusDot } from "./StatusDot";

export function UpcomingStrip({
  accounts,
  dues,
  today,
  onOpenPayments,
  onOpenAccounts,
  onMarkPaid,
}: {
  accounts: FinancialAccount[];
  dues: PaymentDue[];
  today: Date;
  onOpenPayments: (dueId?: string) => void;
  onOpenAccounts: () => void;
  onMarkPaid: (id: string) => void;
}) {
  const reason = stripEmptyReason(accounts, dues, today);
  const empty = stripEmptyCopy(
    reason,
    nextDateAfterHorizon(accounts, dues, today),
    cardsMissingDueRule(accounts),
  );
  const items = upcomingStripItems(accounts, dues, today);
  const desktop = items.slice(0, 3);
  const unpaid = items.filter((item) => item.status !== "paid");
  const phone = unpaid.slice(0, 3);
  const more = Math.max(0, unpaid.length - 3);

  return (
    <section
      className="card dash-card upcoming-strip"
      aria-label="Upcoming payments"
    >
      <div className="upcoming-strip-head">
        <h2 className="eyebrow">Upcoming payments</h2>
        <button
          className="text-link"
          type="button"
          onClick={() => onOpenPayments()}
        >
          All payments →
        </button>
      </div>
      {reason !== null && empty !== null ? (
        <p className="upcoming-empty">
          {empty.title}
          {empty.action !== "" ? (
            <>
              {" "}
              <button
                className="text-link"
                type="button"
                onClick={
                  reason === "no-cards" || reason === "no-rule"
                    ? onOpenAccounts
                    : () => onOpenPayments()
                }
              >
                {empty.action}
              </button>
            </>
          ) : null}
        </p>
      ) : (
        <>
          <div className="upcoming-strip-cells">
            {desktop.map((due) => {
              const account = accounts.find(
                (item) => item.id === due.financial_account_id,
              );
              const urgent =
                due.status === "due_today" || due.status === "overdue";
              return (
                <div className="upcoming-cell" key={due.id}>
                  <button
                    className="upcoming-cell-name"
                    type="button"
                    onClick={() => onOpenPayments(due.id)}
                  >
                    {account?.display_name} {last4Label(account?.last4) ?? ""}
                  </button>
                  <span className="due-line-status">
                    <StatusDot status={due.status} />
                    {statusLabel(due, today)} · {dayMonthLabel(due.due_date)}
                  </span>
                  <span>
                    <span className="due-amount">{dueAmountLine(due)}</span>{" "}
                    <span className="due-min">
                      {due.minimum_due === null
                        ? ""
                        : `min ${formatDueAmount(due.minimum_due, due.currency)}`}
                    </span>
                    {urgent ? (
                      <Button
                        className="mark-paid is-urgent"
                        variant="primary"
                        onClick={() => onMarkPaid(due.id)}
                      >
                        Mark paid
                      </Button>
                    ) : null}
                  </span>
                </div>
              );
            })}
          </div>
          <div className="upcoming-phone-rows">
            {phone.map((due) => {
              const account = accounts.find(
                (item) => item.id === due.financial_account_id,
              );
              const urgent =
                due.status === "due_today" || due.status === "overdue";
              return (
                <div className="upcoming-phone-row" key={due.id}>
                  <button
                    type="button"
                    className="upcoming-phone-main"
                    onClick={() => onOpenPayments(due.id)}
                  >
                    <span className="upcoming-cell-name" dir="auto">
                      {account?.display_name}
                    </span>
                    <span className="due-line-status">
                      <StatusDot status={due.status} />
                      <span>{statusLabel(due, today)}</span>
                      <span className="due-line-meta">
                        {" "}
                        · {dayMonthLabel(due.due_date)}
                      </span>
                    </span>
                  </button>
                  <span className="payment-amount">
                    <span className="due-amount">{dueAmountLine(due)}</span>
                    {due.minimum_due === null ? null : (
                      <span className="due-min">
                        min {formatDueAmount(due.minimum_due, due.currency)}
                      </span>
                    )}
                  </span>
                  {urgent ? (
                    <Button
                      className="mark-paid-round is-urgent"
                      variant="primary"
                      aria-label={`Mark ${account?.display_name ?? "payment"} paid`}
                      onClick={() => onMarkPaid(due.id)}
                    >
                      ✓
                    </Button>
                  ) : (
                    <span className="mark-slot" aria-hidden="true" />
                  )}
                </div>
              );
            })}
            {more > 0 ? (
              <button
                className="text-link"
                type="button"
                onClick={() => onOpenPayments()}
              >
                + {more} more →
              </button>
            ) : null}
          </div>
        </>
      )}
    </section>
  );
}
