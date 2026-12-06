import type { PaymentDue } from "../../api";
import { Button } from "../ui/Button";
import { dayMonthLabel } from "../../lib/labels";
import {
  dueAmountLine,
  formatDueAmount,
  sourceLabel,
  statusLabel,
} from "../../lib/cardDue";
import { StatusDot } from "./StatusDot";

export function DueLine({
  due,
  today,
  onMarkPaid,
}: {
  due: PaymentDue | null;
  today: Date;
  onMarkPaid?: (id: string) => void;
}) {
  if (due === null) {
    return (
      <div className="due-line">
        <span className="due-line-status">Set due rule</span>
      </div>
    );
  }
  const urgent = due.status === "due_today" || due.status === "overdue";
  return (
    <div className="due-line">
      <div className="due-line-main">
        <span className="due-line-status">
          <StatusDot status={due.status} />
          {due.status === "paid"
            ? `✓ ${statusLabel(due, today)}`
            : statusLabel(due, today)}
        </span>
        <span className="due-line-meta">· {dayMonthLabel(due.due_date)}</span>
        <span className="source-label">
          · {sourceLabel(due.source.due_date)}
        </span>
      </div>
      <span className="due-amount">{dueAmountLine(due)}</span>
      <span className="due-min">
        {due.minimum_due === null
          ? ""
          : `min ${formatDueAmount(due.minimum_due, due.currency)}`}
      </span>
      {due.status !== "paid" && onMarkPaid !== undefined ? (
        <Button
          className={urgent ? "mark-paid is-urgent" : "mark-paid"}
          variant={urgent ? "primary" : "outline"}
          onClick={(event) => {
            event.stopPropagation();
            onMarkPaid(due.id);
          }}
        >
          Mark paid
        </Button>
      ) : null}
    </div>
  );
}
