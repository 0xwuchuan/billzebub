import { useEffect, useRef, useState } from "react";

import type { FinancialAccount, PaymentDue, StatementAdapter } from "../api";
import {
  CardConfig,
  type CardConfigDraft,
} from "../components/accounts/CardConfig";
import { CardFace, GhostCardFace } from "../components/accounts/CardFace";
import { DueLine } from "../components/accounts/DueLine";
import { PaymentInspector } from "../components/accounts/PaymentInspector";
import { Button } from "../components/ui/Button";
import { useEntrance } from "../hooks/useEntrance";
import { isBareKey, isBarePageKey } from "../lib/bareKey";
import {
  accountSections,
  dueAmountLine,
  formatDueAmount,
  last4Label,
  latestDueForAccount,
  paymentsInWindow,
  sourceLabel,
  statusLabel,
} from "../lib/cardDue";
import { dayMonthLabel } from "../lib/labels";
import type { AccountsTab } from "../lib/route";
import { StatusDot } from "../components/accounts/StatusDot";

export function AccountsPage({
  accounts,
  adapters,
  dues,
  today,
  tab,
  paymentDueId,
  narrow,
  subscribed,
  missingPayment = false,
  onTab,
  onOpenPayment,
  onClosePayment,
  onOpenNotifications,
  onOpenWalletAliases,
  onMarkPaid,
  onUndoPaid,
  onSaveDue,
  onResetDue,
  onSaveAccount,
  onCreateFromDraft,
}: {
  accounts: FinancialAccount[];
  adapters: StatementAdapter[];
  dues: PaymentDue[];
  today: Date;
  tab: AccountsTab;
  paymentDueId: string | null;
  narrow: boolean;
  subscribed: boolean;
  saving: boolean;
  // kept so App can pass the workspace flag through
  missingPayment?: boolean;
  onTab: (tab: "cards" | "payments") => void;
  onOpenPayment: (id: string) => void;
  onClosePayment: () => void;
  onOpenNotifications: () => void;
  onOpenWalletAliases: () => void;
  onMarkPaid: (id: string, paidAmount?: string | null) => void;
  onUndoPaid: (id: string) => void;
  onSaveDue: (
    id: string,
    patch: {
      due_date?: string;
      statement_balance?: string | null;
      minimum_due?: string | null;
    },
  ) => Promise<void>;
  onResetDue: (id: string) => Promise<void>;
  onSaveAccount: (
    account: FinancialAccount,
    draft: CardConfigDraft,
  ) => Promise<void>;
  onCreateFromDraft: (draft: CardConfigDraft) => Promise<void>;
}) {
  const fresh = useEntrance("accounts");
  const view = tab === "payments" ? "payments" : "cards";
  const [configId, setConfigId] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [closedOpen, setClosedOpen] = useState(false);
  const [centerId, setCenterId] = useState<string | null>(null);
  const [cardFilter, setCardFilter] = useState<string | "all">("all");
  const [hidePaid, setHidePaid] = useState(false);
  const [showAllPaid, setShowAllPaid] = useState(false);
  const [cursorId, setCursorId] = useState<string | null>(paymentDueId);
  const scroller = useRef<HTMLDivElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const filterRef = useRef<HTMLDivElement>(null);
  const { open, closed } = accountSections(accounts);
  const cards =
    open.find((section) => section.id === "credit_card")?.accounts ?? [];
  const others = open.find((section) => section.id === "other")?.accounts ?? [];
  const configAccount =
    accounts.find((account) => account.id === configId) ?? null;
  const selectedDue = dues.find((due) => due.id === paymentDueId) ?? null;
  const selectedAccount =
    selectedDue === null
      ? null
      : (accounts.find(
          (account) => account.id === selectedDue.financial_account_id,
        ) ?? null);
  const groups = paymentsInWindow(dues, today);
  const focusedId = centerId ?? cards[0]?.id ?? null;
  const focused = cards.find((account) => account.id === focusedId) ?? null;
  const focusedDue =
    focused === null ? null : latestDueForAccount(dues, focused.id, today);
  const cardIds = cards.map((account) => account.id).join();

  const visiblePayments = [
    ...groups.attention,
    ...groups.upcoming,
    ...(hidePaid ? [] : groups.paid),
  ].filter(
    (due) => cardFilter === "all" || due.financial_account_id === cardFilter,
  );

  function movePayment(delta: number) {
    if (visiblePayments.length === 0) {
      return;
    }
    const current = cursorId ?? paymentDueId ?? visiblePayments[0]?.id ?? null;
    const index = visiblePayments.findIndex((due) => due.id === current);
    const next =
      visiblePayments[
        Math.min(
          visiblePayments.length - 1,
          Math.max(0, (index === -1 ? 0 : index) + delta),
        )
      ];
    if (next === undefined) {
      return;
    }
    setCursorId(next.id);
    if (!narrow) {
      onOpenPayment(next.id);
    }
  }

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (isBarePageKey(event, "n")) {
        event.preventDefault();
        setAdding(true);
        return;
      }
      if (view !== "payments") {
        if (
          !narrow &&
          view === "cards" &&
          moveGrid(event, cards, gridRef, setConfigId)
        ) {
          return;
        }
        return;
      }
      if (isBarePageKey(event, "f")) {
        event.preventDefault();
        filterRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
        return;
      }
      if (isBarePageKey(event, "j") || isBarePageKey(event, "ArrowDown")) {
        event.preventDefault();
        movePayment(1);
        return;
      }
      if (isBarePageKey(event, "k") || isBarePageKey(event, "ArrowUp")) {
        event.preventDefault();
        movePayment(-1);
        return;
      }
      if (isBarePageKey(event, "Enter")) {
        const id = cursorId ?? visiblePayments[0]?.id;
        if (id !== undefined) {
          event.preventDefault();
          onOpenPayment(id);
        }
        return;
      }
      if (
        isBareKey(event, "p") &&
        !adding &&
        configAccount === null &&
        selectedDue !== null &&
        selectedDue.status !== "paid"
      ) {
        event.preventDefault();
        onMarkPaid(selectedDue.id);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  useEffect(() => {
    const root = scroller.current;
    if (root === null || !narrow) {
      return;
    }
    const slides = [...root.querySelectorAll<HTMLElement>("[data-account-id]")];
    if (slides.length === 0 || typeof IntersectionObserver === "undefined") {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort(
            (left, right) => right.intersectionRatio - left.intersectionRatio,
          )[0];
        const id = visible?.target.getAttribute("data-account-id");
        if (id) {
          setCenterId(id);
        }
      },
      { root, threshold: [0.5, 0.75, 1] },
    );
    for (const slide of slides) {
      observer.observe(slide);
    }
    return () => observer.disconnect();
  }, [cardIds, narrow]);

  const cardTiles = cards.map((account) => {
    const due = latestDueForAccount(dues, account.id, today);
    return (
      <div className="account-tile" key={account.id}>
        <CardFace
          account={account}
          selected={focusedId === account.id}
          onOpen={() => setConfigId(account.id)}
        />
        <DueLine due={due} today={today} onMarkPaid={onMarkPaid} />
      </div>
    );
  });

  const paidVisible = hidePaid
    ? []
    : groups.paid.filter(
        (due) =>
          cardFilter === "all" || due.financial_account_id === cardFilter,
      );
  const paidShown = showAllPaid ? paidVisible : paidVisible.slice(0, 3);

  return (
    <div className={`accounts-page${fresh ? " stage-enter" : ""}`}>
      <div className="accounts-toolbar">
        <div className="filters" aria-label="Accounts">
          <button
            className="chip chip-quiet accounts-tab-chip"
            type="button"
            aria-pressed={view === "cards"}
            onClick={() => onTab("cards")}
          >
            Cards
          </button>
          <button
            className="chip chip-quiet accounts-tab-chip"
            type="button"
            aria-pressed={view === "payments"}
            onClick={() => onTab("payments")}
          >
            Payments
          </button>
        </div>
        {view === "cards" ? (
          <Button
            variant="primary"
            onClick={() => {
              setAdding(true);
            }}
          >
            + Add card · {cards.length}
          </Button>
        ) : null}
      </div>

      {view === "cards" ? (
        <>
          {cards.length === 0 && others.length === 0 ? (
            <p className="empty">
              No cards yet.{" "}
              <button
                className="text-link"
                type="button"
                onClick={() => setAdding(true)}
              >
                Add a card →
              </button>
            </p>
          ) : null}
          {cards.length > 0 ? (
            <>
              <h2 className="accounts-section-label">Credit card</h2>
              {!narrow ? (
                <div className="accounts-grid" ref={gridRef} role="group">
                  {cardTiles}
                  <div className="account-tile add-card-tile">
                    <GhostCardFace onAdd={() => setAdding(true)} />
                  </div>
                </div>
              ) : (
                <>
                  <div
                    className="accounts-carousel"
                    ref={scroller}
                    role="group"
                    aria-roledescription="carousel"
                  >
                    {cards.map((account) => (
                      <div
                        className="account-slide"
                        data-account-id={account.id}
                        key={`slide-${account.id}`}
                      >
                        <CardFace
                          account={account}
                          selected={focusedId === account.id}
                          onOpen={() => setConfigId(account.id)}
                        />
                      </div>
                    ))}
                    <div className="account-slide" data-account-id="add">
                      <GhostCardFace onAdd={() => setAdding(true)} />
                    </div>
                  </div>
                  {focused !== null ? (
                    <div className="accounts-focus">
                      <strong dir="auto">
                        {focused.display_name}{" "}
                        {last4Label(focused.last4) ?? "•••• —"}
                      </strong>
                      {focusedDue !== null ? (
                        <p>
                          <StatusDot status={focusedDue.status} />{" "}
                          {statusLabel(focusedDue, today)} ·{" "}
                          {dayMonthLabel(focusedDue.due_date)}
                        </p>
                      ) : (
                        <p>Set due rule</p>
                      )}
                      <p>
                        <span className="due-amount">
                          {dueAmountLine(focusedDue)}
                        </span>{" "}
                        <span className="due-min">
                          {focusedDue?.minimum_due
                            ? `min ${formatDueAmount(focusedDue.minimum_due, focusedDue.currency)}`
                            : ""}
                        </span>
                      </p>
                      <div className="accounts-focus-actions">
                        {focusedDue !== null &&
                        (focusedDue.status === "due_today" ||
                          focusedDue.status === "overdue") ? (
                          <Button
                            variant="primary"
                            onClick={() => onMarkPaid(focusedDue.id)}
                          >
                            Mark paid
                          </Button>
                        ) : null}
                        <Button
                          variant="outline"
                          onClick={() => setConfigId(focused.id)}
                        >
                          Edit card
                        </Button>
                      </div>
                    </div>
                  ) : null}
                  {cards.length > 7 ? (
                    <p className="accounts-index">
                      {Math.max(
                        1,
                        cards.findIndex((account) => account.id === focusedId) +
                          1,
                      )}{" "}
                      / {cards.length}
                    </p>
                  ) : (
                    <div className="accounts-dots">
                      {cards.map((account) => (
                        <button
                          key={`dot-${account.id}`}
                          type="button"
                          aria-current={account.id === focusedId}
                          aria-label={`Show ${account.display_name}`}
                          onClick={() => {
                            setCenterId(account.id);
                            scroller.current
                              ?.querySelector(
                                `[data-account-id="${account.id}"]`,
                              )
                              ?.scrollIntoView({
                                inline: "center",
                                block: "nearest",
                              });
                          }}
                        >
                          <span />
                        </button>
                      ))}
                    </div>
                  )}
                </>
              )}
            </>
          ) : null}
          {others.length > 0 ? (
            <section>
              <h2 className="accounts-section-label">Other accounts</h2>
              <div className="other-accounts">
                {others.map((account) => (
                  <button
                    className="compact-tile"
                    type="button"
                    key={account.id}
                    onClick={() => setConfigId(account.id)}
                  >
                    <span dir="auto">{account.display_name}</span>
                    <span className="muted">{account.institution}</span>
                  </button>
                ))}
              </div>
            </section>
          ) : null}
          {closed.length > 0 ? (
            <details
              className="closed-accounts"
              open={closedOpen}
              onToggle={(event) => {
                setClosedOpen(event.currentTarget.open);
              }}
            >
              <summary>Closed · {closed.length} hidden</summary>
              <div className="accounts-grid" style={{ marginTop: "1rem" }}>
                {closed.map((account) => (
                  <div className="account-tile" key={account.id}>
                    <CardFace
                      account={account}
                      onOpen={() => setConfigId(account.id)}
                    />
                  </div>
                ))}
              </div>
            </details>
          ) : null}
        </>
      ) : (
        <div
          className={`payments-layout${selectedDue === null && !missingPayment ? " is-empty-inspector" : ""}`}
        >
          <div>
            <div
              className="filters payment-filters"
              ref={filterRef}
              aria-label="Filter payments"
            >
              <button
                className="chip chip-quiet filter-chip"
                type="button"
                aria-pressed={cardFilter === "all"}
                onClick={() => setCardFilter("all")}
              >
                <span className="filter-chip-label">All cards</span>
              </button>
              {cards.map((account) => (
                <button
                  key={account.id}
                  className="chip chip-quiet filter-chip"
                  type="button"
                  aria-pressed={cardFilter === account.id}
                  onClick={() => setCardFilter(account.id)}
                >
                  <span className="filter-chip-label">
                    {account.display_name}
                  </span>
                </button>
              ))}
              <button
                className="chip chip-quiet filter-chip"
                type="button"
                aria-pressed={hidePaid}
                onClick={() => setHidePaid((value) => !value)}
              >
                <span className="filter-chip-label">Hide paid</span>
              </button>
            </div>
            <PaymentGroup
              title="Needs attention"
              dues={groups.attention.filter(
                (due) =>
                  cardFilter === "all" ||
                  due.financial_account_id === cardFilter,
              )}
              accounts={accounts}
              today={today}
              selectedId={narrow ? cursorId : paymentDueId}
              onOpen={onOpenPayment}
              onMarkPaid={onMarkPaid}
            />
            <PaymentGroup
              title="Upcoming"
              dues={groups.upcoming.filter(
                (due) =>
                  cardFilter === "all" ||
                  due.financial_account_id === cardFilter,
              )}
              accounts={accounts}
              today={today}
              selectedId={narrow ? cursorId : paymentDueId}
              onOpen={onOpenPayment}
              onMarkPaid={onMarkPaid}
            />
            {!hidePaid ? (
              <PaymentGroup
                title="Paid · last 3 months"
                dues={paidShown}
                accounts={accounts}
                today={today}
                selectedId={narrow ? cursorId : paymentDueId}
                onOpen={onOpenPayment}
                onMarkPaid={onMarkPaid}
              />
            ) : null}
            {!hidePaid && paidVisible.length > 3 && !showAllPaid ? (
              <button
                className="text-link"
                type="button"
                onClick={() => setShowAllPaid(true)}
              >
                Show all
              </button>
            ) : null}
            {groups.attention.length === 0 &&
            groups.upcoming.length === 0 &&
            paidVisible.length === 0 ? (
              <p className="empty">No payments in this window.</p>
            ) : null}
          </div>
          {selectedDue !== null || missingPayment ? (
            <PaymentInspector
              key={selectedDue?.id ?? "missing"}
              due={selectedDue}
              account={selectedAccount}
              today={today}
              narrow={narrow}
              missing={missingPayment}
              onClose={onClosePayment}
              onMarkPaid={onMarkPaid}
              onUndoPaid={onUndoPaid}
              onSave={onSaveDue}
              onReset={onResetDue}
            />
          ) : !narrow ? (
            <p className="muted">Select a payment to inspect it.</p>
          ) : null}
        </div>
      )}

      {configAccount !== null ? (
        <CardConfig
          key={configAccount.id}
          account={configAccount}
          adapters={adapters}
          open
          narrow={narrow}
          subscribed={subscribed}
          today={today}
          onClose={() => setConfigId(null)}
          onOpenNotifications={onOpenNotifications}
          onOpenWalletAliases={onOpenWalletAliases}
          onSave={onSaveAccount}
        />
      ) : null}

      {adding ? (
        <CardConfig
          account={null}
          adapters={adapters}
          open
          narrow={narrow}
          subscribed={subscribed}
          today={today}
          onClose={() => setAdding(false)}
          onOpenNotifications={onOpenNotifications}
          onOpenWalletAliases={onOpenWalletAliases}
          onCreate={onCreateFromDraft}
        />
      ) : null}
    </div>
  );
}

function moveGrid(
  event: KeyboardEvent,
  cards: FinancialAccount[],
  gridRef: { current: HTMLDivElement | null },
  setConfigId: (id: string) => void,
): boolean {
  const keys = ["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp"];
  const matched = keys.find((key) => isBarePageKey(event, key));
  if (matched === undefined || cards.length === 0) {
    return false;
  }
  const active = document.activeElement;
  const buttons = [
    ...(gridRef.current?.querySelectorAll<HTMLButtonElement>(".card-face") ??
      []),
  ];
  const index = buttons.findIndex((button) => button === active);
  const width = gridRef.current?.clientWidth ?? 280;
  const cols = Math.max(1, Math.floor((width + 16) / 296));
  let next = index === -1 ? 0 : index;
  if (matched === "ArrowRight") {
    next = Math.min(buttons.length - 1, next + 1);
  } else if (matched === "ArrowLeft") {
    next = Math.max(0, next - 1);
  } else if (matched === "ArrowDown") {
    next = Math.min(buttons.length - 1, next + cols);
  } else {
    next = Math.max(0, next - cols);
  }
  event.preventDefault();
  buttons[next]?.focus();
  void setConfigId;
  return true;
}

function PaymentGroup({
  title,
  dues,
  accounts,
  today,
  selectedId,
  onOpen,
  onMarkPaid,
}: {
  title: string;
  dues: PaymentDue[];
  accounts: FinancialAccount[];
  today: Date;
  selectedId: string | null;
  onOpen: (id: string) => void;
  onMarkPaid: (id: string) => void;
}) {
  if (dues.length === 0) {
    return null;
  }
  return (
    <section className="payment-group">
      <h2>{title}</h2>
      <div>
        {dues.map((due) => {
          const account = accounts.find(
            (item) => item.id === due.financial_account_id,
          );
          const urgent = due.status === "due_today" || due.status === "overdue";
          return (
            <div
              key={due.id}
              className={`payment-row${selectedId === due.id ? " is-selected" : ""}`}
            >
              <button
                type="button"
                className="payment-main"
                onClick={() => onOpen(due.id)}
              >
                <span className="payment-name">
                  <strong dir="auto">{account?.display_name ?? "Card"}</strong>
                  <span className="muted">
                    {" "}
                    {last4Label(account?.last4) ?? ""}
                  </span>
                </span>
                <span className="due-line-status">
                  <StatusDot status={due.status} />
                  <span>{statusLabel(due, today)}</span>
                  <span className="due-line-meta">
                    {" "}
                    · {dayMonthLabel(due.due_date)}
                  </span>
                </span>
                <span className="source-label">
                  <span className="source-sep"> · </span>
                  {sourceLabel(due.source.due_date)}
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
                  variant="primary"
                  className="mark-paid is-urgent"
                  onClick={() => onMarkPaid(due.id)}
                >
                  <span className="mark-paid-label">Mark paid</span>
                  <span className="mark-paid-check" aria-hidden="true">
                    ✓
                  </span>
                </Button>
              ) : (
                <span className="mark-slot" aria-hidden="true" />
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
