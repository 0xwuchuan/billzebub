import { useEffect, useRef, useState } from "react";

import type {
  CreateFinancialAccountInput,
  FinancialAccount,
  PaymentDue,
  StatementAdapter,
} from "../api";
import {
  CardConfig,
  type CardConfigDraft,
} from "../components/accounts/CardConfig";
import { CardFace, GhostCardFace } from "../components/accounts/CardFace";
import { DueLine } from "../components/accounts/DueLine";
import { PaymentInspector } from "../components/accounts/PaymentInspector";
import { AccountsPanel } from "../components/settings/AccountsPanel";
import { Button } from "../components/ui/Button";
import { useBackgroundInert } from "../hooks/useBackgroundInert";
import { useDialogFocus } from "../hooks/useDialogFocus";
import { useEntrance } from "../hooks/useEntrance";
import {
  accountSections,
  dueAmountLine,
  formatDueAmount,
  last4Label,
  latestDueForAccount,
  paymentsInWindow,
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
  saving,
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
  onCreateAccount,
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
  onCreateAccount: (input: CreateFinancialAccountInput) => Promise<void>;
}) {
  const fresh = useEntrance("accounts");
  const view = tab === "payments" ? "payments" : "cards";
  const [configId, setConfigId] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [closedOpen, setClosedOpen] = useState(false);
  const [centerId, setCenterId] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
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

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT")
      ) {
        return;
      }
      if (event.key === "n" || event.key === "N") {
        event.preventDefault();
        setAdding(true);
        return;
      }
      if (
        (event.key === "p" || event.key === "P") &&
        selectedDue !== null &&
        selectedDue.status !== "paid"
      ) {
        event.preventDefault();
        onMarkPaid(selectedDue.id);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onMarkPaid, selectedDue]);

  useEffect(() => {
    const root = scroller.current;
    if (root === null) {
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
  }, [cardIds]);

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

  return (
    <div className={`accounts-page${fresh ? " stage-enter" : ""}`}>
      <div className="accounts-toolbar">
        <div className="filters" aria-label="Accounts">
          <button
            className="chip chip-quiet"
            type="button"
            aria-pressed={view === "cards"}
            onClick={() => onTab("cards")}
          >
            Cards
          </button>
          <button
            className="chip chip-quiet"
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
            Add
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
              <div className="accounts-grid">
                {cardTiles}
                <div className="account-tile add-card-tile">
                  <GhostCardFace onAdd={() => setAdding(true)} />
                </div>
              </div>
              <div className="accounts-carousel" ref={scroller}>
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
                    {focusedDue !== null && focusedDue.status !== "paid" ? (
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
                    cards.findIndex((account) => account.id === focusedId) + 1,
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
                          ?.querySelector(`[data-account-id="${account.id}"]`)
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
            <PaymentGroup
              title="Current"
              dues={groups.current}
              accounts={accounts}
              today={today}
              selectedId={paymentDueId}
              onOpen={onOpenPayment}
              onMarkPaid={onMarkPaid}
            />
            <PaymentGroup
              title="Upcoming"
              dues={groups.upcoming}
              accounts={accounts}
              today={today}
              selectedId={paymentDueId}
              onOpen={onOpenPayment}
              onMarkPaid={onMarkPaid}
            />
            {groups.current.length === 0 && groups.upcoming.length === 0 ? (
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
        <AddAccountDialog
          accounts={accounts}
          adapters={adapters}
          saving={saving}
          narrow={narrow}
          onClose={() => setAdding(false)}
          onCreateAccount={async (input) => {
            await onCreateAccount(input);
            setAdding(false);
          }}
        />
      ) : null}
    </div>
  );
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
              <button type="button" onClick={() => onOpen(due.id)}>
                <strong dir="auto">{account?.display_name ?? "Card"}</strong>
                <span className="muted">
                  {" "}
                  {last4Label(account?.last4) ?? ""} · {statusLabel(due, today)}{" "}
                  · {dayMonthLabel(due.due_date)}
                </span>
              </button>
              <span className="due-amount">{dueAmountLine(due)}</span>
              {due.status !== "paid" ? (
                <Button
                  variant={urgent ? "primary" : "outline"}
                  className={urgent ? "mark-paid is-urgent" : "mark-paid"}
                  onClick={() => onMarkPaid(due.id)}
                >
                  Mark paid
                </Button>
              ) : null}
            </div>
          );
        })}
      </div>
    </section>
  );
}

function AddAccountDialog({
  accounts,
  adapters,
  saving,
  narrow,
  onClose,
  onCreateAccount,
}: {
  accounts: FinancialAccount[];
  adapters: StatementAdapter[];
  saving: boolean;
  narrow: boolean;
  onClose: () => void;
  onCreateAccount: (input: CreateFinancialAccountInput) => Promise<void>;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  useDialogFocus(panelRef);
  useBackgroundInert(narrow);
  return (
    <>
      <button
        className={
          narrow ? "accounts-sheet-backdrop" : "accounts-drawer-backdrop"
        }
        type="button"
        aria-label="Close add account"
        onClick={onClose}
      />
      <div
        ref={panelRef}
        className={narrow ? "accounts-sheet" : "accounts-drawer"}
        role="dialog"
        tabIndex={-1}
        aria-modal="true"
        aria-label="Add account"
      >
        {narrow ? <div className="accounts-sheet-handle" /> : null}
        <div className="accounts-config-head">
          <h2>Add account</h2>
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
        </div>
        <div className="accounts-config-body">
          <AccountsPanel
            accounts={accounts}
            adapters={adapters}
            saving={saving}
            onCreateAccount={onCreateAccount}
            mode="form"
          />
        </div>
      </div>
    </>
  );
}
