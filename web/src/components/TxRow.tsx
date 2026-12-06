import type { Category, Transaction } from "../api";
import { chipParts } from "../lib/categoryTree";
import { dayMonthLabel, kindLabel } from "../lib/labels";
import { formatMoney, formatUnsigned } from "../lib/money";
import {
  activityAmount,
  confirmationState,
  isExpense,
  isMoneyIn,
  needsCategorization,
} from "../lib/workspace";
import { counterpartyText } from "../lib/identity";
import { MoneyText } from "./MoneyText";
import { UserLabel } from "./UserLabel";
import { Badge } from "./ui/Badge";
import { CategoryChip } from "./ui/CategoryChip";
import { ProvisionalBadge } from "./ui/ProvisionalBadge";

export function TxRow({
  transaction,
  selected = false,
  checked = false,
  selectable = false,
  provisionalMark = "badge",
  density = "regular",
  categories = [],
  onOpen,
  onToggle,
}: {
  transaction: Transaction;
  categories?: Category[];
  selected?: boolean;
  checked?: boolean;
  selectable?: boolean;
  provisionalMark?: "badge" | "dot";
  density?: "regular" | "compact";
  onOpen: (id: string) => void;
  onToggle?: (id: string) => void;
}) {
  const split = transaction.category_splits[0];
  const chip =
    split === undefined
      ? { name: "Uncategorized", parentName: null, archived: false }
      : chipParts(categories, split.id, split.name);
  const unsure =
    chip.parentName === null &&
    categories.some(
      (category) => category.active && category.parent_id === split?.id,
    ) &&
    transaction.reviews.some(
      (review) => review.condition_code === "categorization_needed",
    );
  const provisional = confirmationState(transaction) === "provisional";
  const transfer = !isExpense(transaction) && transaction.kind === "transfer";
  const amount = transfer
    ? formatUnsigned(activityAmount(transaction))
    : formatMoney(activityAmount(transaction), true);
  const review = needsCategorization(transaction);
  const moneyIn = isMoneyIn(transaction);
  // Ledger sign can print money-in as "−SGD"; name the kind so colour is not the only cue.
  const kindCue = moneyIn && /^[−-]/.test(amount);
  const rowClass = `tx-row${selected ? " is-selected" : ""}${density === "compact" ? " is-compact" : ""}`;

  const counterparty = counterpartyText(transaction.counterparty);
  const unknown = transaction.counterparty.trim() === "";
  const body = (
    <>
      <span className="tx-row-copy">
        <strong className={unknown ? "is-unknown" : undefined}>
          <UserLabel value={transaction.counterparty} />
        </strong>
        <span className="meta">
          {dayMonthLabel(transaction.effective_date)}
          {" · "}
          <UserLabel
            value={transaction.financial_account.name}
            kind="account"
          />
        </span>
      </span>
      <span className="tx-row-trailing">
        <span className="tx-row-status">
          <CategoryChip
            name={chip.name}
            parentName={chip.parentName}
            archived={chip.archived}
            unsure={unsure}
          />
          {provisional && provisionalMark === "badge" ? (
            <ProvisionalBadge />
          ) : null}
          {transfer ? <Badge tone="count">Transfer</Badge> : null}
          {kindCue ? (
            <Badge tone="count">{kindLabel(transaction.kind)}</Badge>
          ) : null}
          {review ? <i className="review-dot" title="Needs review" /> : null}
        </span>
        <span className="tx-amount-side">
          {provisional && provisionalMark === "dot" ? (
            <i
              className="provisional-dot"
              title="Provisional"
              aria-label="Provisional"
            />
          ) : null}
          <strong
            className={`amount tx-amount${transfer ? " muted" : ""}${moneyIn ? " is-income" : ""}`}
            title={
              moneyIn ? `Money in · ${kindLabel(transaction.kind)}` : undefined
            }
          >
            {moneyIn ? <span className="sr-only">Money in: </span> : null}
            <MoneyText text={amount} />
          </strong>
        </span>
      </span>
    </>
  );

  if (!selectable) {
    return (
      <div className={rowClass}>
        <button
          className="tx-row-main"
          type="button"
          onClick={() => {
            onOpen(transaction.id);
          }}
        >
          {body}
        </button>
      </div>
    );
  }

  return (
    <div className={rowClass}>
      <label className="tx-check">
        <span className="sr-only">Select {counterparty}</span>
        <input
          type="checkbox"
          checked={checked}
          onChange={() => {
            onToggle?.(transaction.id);
          }}
        />
      </label>
      <button
        className="tx-row-main"
        type="button"
        onClick={() => {
          onOpen(transaction.id);
        }}
      >
        {body}
      </button>
    </div>
  );
}
