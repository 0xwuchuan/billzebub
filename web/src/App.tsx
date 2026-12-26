import { useEffect, useMemo, useRef, useState } from "react";

import type {
  CardPaymentConfig,
  FinancialAccount,
  Review,
  Transaction,
} from "./api";
import { DueUndoToast } from "./components/accounts/DueUndoToast";
import { AppShell } from "./components/AppShell";
import { TransactionDrawer } from "./components/TransactionDrawer";
import { accountsForShot, readCardDueShot } from "./dev/cardDueFixture";
import { DemoDataChrome } from "./dev/DemoDataChrome";
import { useFixtureMode } from "./dev/fixtureMode";
import { useNarrow } from "./hooks/useNarrow";
import {
  usePaymentDues,
  UNDO_MS,
  type DueNotice,
} from "./hooks/usePaymentDues";
import { useRecurrings } from "./hooks/useRecurrings";
import { useRoute } from "./hooks/useRoute";
import { useSetup } from "./hooks/useSetup";
import { useMerchantReview } from "./hooks/useMerchantReview";
import { useWorkspace } from "./hooks/useWorkspace";
import { previewNextDue } from "./lib/cardDue";
import { isoDate, monthYearLabel } from "./lib/labels";
import {
  emptyRoute,
  type ConfirmationFilter,
  type ReviewFilter,
  type Route,
} from "./lib/route";
import { gatesMet } from "./lib/setup";
import { draftToCreateInput } from "./lib/accountsDraft";
import { AccountsPage } from "./pages/AccountsPage";
import { ImportsPage } from "./pages/ImportsPage";
import { OnboardingPage } from "./pages/OnboardingPage";
import { OverviewPage } from "./pages/OverviewPage";
import { RecurringsPage } from "./pages/RecurringsPage";
import { ReviewPage } from "./pages/ReviewPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SpendingPage } from "./pages/SpendingPage";
import { TransactionsPage } from "./pages/TransactionsPage";

export function App() {
  const workspace = useWorkspace();
  const createdPending = useRef<{
    key: string;
    account: FinancialAccount;
  } | null>(null);
  const fixtureMode = useFixtureMode();
  const merchant = useMerchantReview({
    reviews: workspace.workspace.reviews,
    transactions: workspace.workspace.transactions.items,
    categories: workspace.workspace.categories,
    fixtureMode,
    reload: workspace.loadWorkspace,
  });
  const ownerCategories = workspace.workspace.categories.filter(
    (category) => category.active && category.name !== "Uncategorized",
  );
  const gates = {
    accountCount: workspace.workspace.accounts.length,
    categoryCount: ownerCategories.length,
  };
  const { state: setup, dispatch: setupDispatch } = useSetup(gates);
  const configured = gatesMet(gates);
  const workspaceReady = !workspace.loading;
  const fixtureOn = fixtureMode !== null;
  const onboarded =
    fixtureOn || setup.onboarded || (workspaceReady && configured);
  const { route, go } = useRoute(onboarded);
  const recurrings = useRecurrings();
  const [categoryDraft, setCategoryDraft] = useState<Record<string, string>>(
    {},
  );
  const [listCategory, setListCategory] = useState("");
  const [categoryFamily, setCategoryFamily] = useState<string[]>([]);
  const [categoryDirect, setCategoryDirect] = useState(false);
  const [listAccount, setListAccount] = useState("");
  const [reviewSelection, setReviewSelection] = useState(fixtureMatchSelection);
  const [toast, setToast] = useState("");
  const [dueNotice, setDueNotice] = useState<DueNotice | null>(null);
  const today = useMemo(() => new Date(), []);
  const narrow = useNarrow();
  const payments = usePaymentDues(setDueNotice);
  const fixtureOnAccounts = import.meta.env.DEV && fixtureMode !== null;
  const shot = readCardDueShot();
  const paymentAccounts = fixtureOnAccounts
    ? accountsForShot(fixtureMode === "empty" ? "empty-accounts" : shot)
    : workspace.workspace.accounts;
  const paymentDues = payments.dues;

  useEffect(() => {
    if (toast === "") {
      return;
    }
    const timer = window.setTimeout(() => {
      setToast("");
    }, 1600);
    return () => {
      window.clearTimeout(timer);
    };
  }, [toast]);

  useEffect(() => {
    if (dueNotice === null) {
      return;
    }
    const timer = window.setTimeout(
      () => {
        setDueNotice(null);
      },
      dueNotice.undo === undefined ? 1600 : UNDO_MS,
    );
    return () => {
      window.clearTimeout(timer);
    };
  }, [dueNotice]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape" && route.drawerId !== null) {
        go({ ...route, drawerId: null });
      }
    }
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [go, route]);

  const blockingCount = workspace.workspace.reviews.filter(
    (review) => review.severity === "blocking",
  ).length;
  const drawerTransaction =
    workspace.workspace.transactions.items.find(
      (item) => item.id === route.drawerId,
    ) ?? null;

  function navigate(page: Route["page"]) {
    go({
      page,
      ...emptyRoute,
    });
  }

  function openTransactions(
    confirmation: ConfirmationFilter,
    category = "",
    accountId = "",
  ) {
    setListCategory(category);
    setCategoryFamily([]);
    setCategoryDirect(false);
    setListAccount(accountId);
    go({
      page: "transactions",
      reviewFilter: "",
      confirmation,
      drawerId: null,
      importId: null,
      accountId: null,
      recurringTab: "",
      accountsTab: "",
      paymentDueId: null,
      settingsSection: "",
    });
  }

  function setReviewFilter(filter: ReviewFilter) {
    go({
      page: "review",
      reviewFilter: filter,
      confirmation: "",
      drawerId: null,
      importId: null,
      accountId: null,
      recurringTab: "",
      accountsTab: "",
      paymentDueId: null,
      settingsSection: "",
    });
  }

  function openDrawer(id: string) {
    go({
      page: "transactions",
      reviewFilter: "",
      confirmation: route.page === "transactions" ? route.confirmation : "",
      drawerId: id,
      importId: null,
      accountId: null,
      recurringTab: "",
      accountsTab: "",
      paymentDueId: null,
      settingsSection: "",
    });
  }

  function openImport(id: string | null = null) {
    go({
      page: "imports",
      reviewFilter: "",
      confirmation: "",
      drawerId: null,
      importId: id,
      accountId: route.accountId,
      recurringTab: "",
      accountsTab: "",
      paymentDueId: null,
      settingsSection: "",
    });
  }

  function openRecurrings(tab: "proposed" | "active") {
    go({
      page: "recurrings",
      ...emptyRoute,
      recurringTab: tab,
      accountsTab: "",
      paymentDueId: null,
      settingsSection: "",
    });
  }

  function openAccountImports(accountId: string) {
    go({
      page: "imports",
      ...emptyRoute,
      accountId,
    });
  }

  async function assignCategory(transaction: Transaction): Promise<boolean> {
    const listed = workspace.workspace.transactions.items.find(
      (item) => item.id === transaction.id,
    );
    const target = listed ?? transaction;
    const categoryId = categoryDraft[target.id] ?? "";
    if (categoryId === "") {
      return false;
    }
    const ok = await workspace.saveCategory(target, categoryId);
    if (ok) {
      setCategoryDraft((current) => ({ ...current, [target.id]: "" }));
      setToast(`Category assigned to ${target.counterparty}`);
    }
    return ok;
  }

  async function assignMany(ids: string[], categoryId: string): Promise<void> {
    const items = workspace.workspace.transactions.items;
    for (const id of ids) {
      const target = items.find((item) => item.id === id);
      if (target === undefined) {
        continue;
      }
      await workspace.saveCategory(target, categoryId);
    }
  }

  const showOnboarding =
    !fixtureOn && workspaceReady && !setup.onboarded && !configured;
  if (showOnboarding) {
    return (
      <OnboardingPage
        state={setup}
        dispatch={setupDispatch}
        gates={gates}
        identity={workspace.workspace.identity}
        accounts={workspace.workspace.accounts}
        adapters={workspace.workspace.adapters}
        categories={workspace.workspace.categories}
        tokens={workspace.workspace.tokens}
        issuedToken={workspace.issuedToken}
        saving={workspace.saving}
        transactionCount={workspace.workspace.transactions.items.length}
        reviewCount={workspace.workspace.reviews.length}
        blockingCount={blockingCount}
        onCreateAccount={async (input) => {
          await workspace.addAccount(input);
        }}
        onAddAlias={workspace.addWalletAlias}
        onCreateCategory={workspace.addCategory}
        onIssueToken={workspace.addToken}
        onRotateToken={workspace.replaceToken}
        onRevokeToken={workspace.removeToken}
        onDismissIssuedToken={workspace.dismissIssuedToken}
        onReturn={() => {
          go({
            page: "overview",
            ...emptyRoute,
          });
        }}
      />
    );
  }

  if (!workspaceReady && !setup.onboarded) {
    return (
      <div className="app is-onboarding">
        <div className="onboard">
          <article className="card onboard-card">
            <p className="eyebrow">Billzebub</p>
            <h1>Loading workspace…</h1>
          </article>
        </div>
      </div>
    );
  }

  return (
    <>
      <AppShell
        identity={workspace.workspace.identity}
        route={route}
        periodLabel={monthYearLabel(isoDate(today))}
        reviewCount={workspace.workspace.reviews.length}
        reviewBlocking={blockingCount > 0}
        proposedCount={recurrings.proposed.length}
        accounts={workspace.workspace.accounts}
        selectedAccountId={listAccount}
        error={workspace.error}
        onNavigate={navigate}
        onSelectAccount={(accountId) => {
          if (listAccount === accountId && route.page === "transactions") {
            setListAccount("");
            return;
          }
          openTransactions(
            route.page === "transactions" ? route.confirmation : "",
            listCategory,
            accountId,
          );
        }}
      >
        {import.meta.env.DEV ? <DemoDataChrome /> : null}
        {route.page === "overview" ? (
          <OverviewPage
            transactions={workspace.workspace.transactions.items}
            reviewCount={workspace.workspace.reviews.length}
            blockingCount={blockingCount}
            today={today}
            onOpenTransaction={openDrawer}
            onFilterConfirmed={() => {
              openTransactions("confirmed");
            }}
            onFilterProvisional={() => {
              openTransactions("provisional");
            }}
            onOpenReview={() => {
              navigate("review");
            }}
            onOpenTransactions={() => {
              openTransactions("");
            }}
            catalog={workspace.workspace.categories}
            onFilterCategory={(name) => {
              openTransactions("confirmed", name);
            }}
            onOpenFilter={(filter) => {
              setListCategory(filter.label);
              setCategoryFamily(filter.ids);
              setCategoryDirect(filter.direct);
              setListAccount("");
              go({
                page: "transactions",
                reviewFilter: "",
                confirmation: "",
                drawerId: null,
                importId: null,
                accountId: null,
                recurringTab: "",
                accountsTab: "",
                paymentDueId: null,
                settingsSection: "",
              });
            }}
            summary={recurrings.summary}
            proposedCount={recurrings.proposed.length}
            onOpenRecurrings={() => {
              openRecurrings(
                recurrings.proposed.length > 0 ? "proposed" : "active",
              );
            }}
            accounts={paymentAccounts}
            dues={fixtureOnAccounts ? paymentDues : payments.dues}
            onOpenPayments={(dueId) => {
              go({
                page: "accounts",
                ...emptyRoute,
                accountsTab: "payments",
                paymentDueId: dueId ?? null,
              });
            }}
            onOpenAccounts={() => {
              go({ page: "accounts", ...emptyRoute });
            }}
            onMarkPaid={(id) => {
              const due = payments.dues.find((item) => item.id === id);
              const account = paymentAccounts.find(
                (item) => item.id === due?.financial_account_id,
              );
              void payments.markPaid(id, undefined, account?.display_name);
            }}
          />
        ) : null}
        {route.page === "spending" ? (
          <SpendingPage
            transactions={workspace.workspace.transactions.items}
            today={today}
            catalog={workspace.workspace.categories}
            onOpenTransactions={() => {
              openTransactions("");
            }}
            onOpenFilter={(filter) => {
              setListCategory(filter.label);
              setCategoryFamily(filter.ids);
              setCategoryDirect(filter.direct);
              setListAccount("");
              go({
                page: "transactions",
                reviewFilter: "",
                confirmation: "",
                drawerId: null,
                importId: null,
                accountId: null,
                recurringTab: "",
                accountsTab: "",
                paymentDueId: null,
                settingsSection: "",
              });
            }}
          />
        ) : null}
        {route.page === "review" ? (
          <ReviewPage
            reviews={workspace.workspace.reviews}
            transactions={workspace.workspace.transactions.items}
            imports={workspace.workspace.imports}
            categories={workspace.workspace.categories}
            filter={route.reviewFilter}
            selectedId={reviewSelection}
            drafts={categoryDraft}
            saving={workspace.saving}
            today={today}
            onFilter={setReviewFilter}
            onSelect={setReviewSelection}
            onDraft={(transactionId, categoryId) => {
              setCategoryDraft((current) => ({
                ...current,
                [transactionId]: categoryId,
              }));
            }}
            onAssign={assignCategory}
            onApply={(transaction, categoryId) =>
              workspace.saveCategory(transaction, categoryId)
            }
            onDecide={(review, choice) =>
              workspace.resolveReview(review, choice).then((ok) => {
                const notice = decisionToast(review, choice);
                if (ok && notice !== null) {
                  setToast(notice);
                }
                return ok;
              })
            }
            onOpenTransaction={openDrawer}
            onOpenImport={openImport}
            onOpenSettings={() => {
              navigate("settings");
            }}
            merchantGroups={merchant.groups}
            suppressedReviewIds={merchant.suppressedReviewIds}
            merchantUndo={merchant.undo}
            merchantSaving={merchant.saving}
            onApplyMerchantGroup={(request) => {
              void merchant.applyGroup(request);
            }}
            onUndoMerchantGroup={() => {
              void merchant.undoApply();
            }}
          />
        ) : null}
        {route.page === "imports" ? (
          <ImportsPage
            imports={workspace.workspace.imports}
            coverage={workspace.workspace.coverage}
            selectedId={route.importId}
            accountId={route.accountId}
            today={today}
            includeDismissed={workspace.includeDismissed}
            saving={workspace.saving}
            onSelect={openImport}
            onSelectAccount={openAccountImports}
            onClearAccount={() => {
              go({
                page: "imports",
                ...emptyRoute,
                importId: route.importId,
              });
            }}
            onOpenReview={(reviewId) => {
              setReviewSelection(reviewId);
              go({
                page: "review",
                ...emptyRoute,
              });
            }}
            onShowDismissed={(show) => {
              void workspace.showDismissedImports(show);
            }}
            onDismiss={(extractionId) => {
              void workspace.dismissFailedExtraction(extractionId);
            }}
            onDismissFailed={() => {
              void workspace.dismissAllFailedExtractions();
            }}
          />
        ) : null}
        {route.page === "recurrings" ? (
          <RecurringsPage
            proposed={recurrings.proposed}
            active={recurrings.active}
            paused={recurrings.paused}
            categories={ownerCategories}
            accounts={workspace.workspace.accounts.map((account) => ({
              id: account.id,
              name: account.display_name,
              currency: account.default_currency,
            }))}
            tab={route.recurringTab}
            loading={recurrings.loading}
            saving={recurrings.saving}
            error={recurrings.error}
            today={today}
            onTab={(next) => {
              openRecurrings(next);
            }}
            onConfirm={recurrings.confirm}
            onDismiss={recurrings.dismiss}
            onUpdate={recurrings.update}
            onCreate={recurrings.create}
            onNotice={setToast}
          />
        ) : null}
        {route.page === "transactions" ? (
          <TransactionsPage
            transactions={workspace.workspace.transactions.items}
            categories={workspace.workspace.categories}
            accounts={workspace.workspace.accounts.map((account) => ({
              id: account.id,
              name: account.display_name,
            }))}
            confirmation={route.confirmation}
            category={listCategory}
            categoryIds={
              categoryDirect ? categoryFamily.slice(0, 1) : categoryFamily
            }
            directOnly={categoryDirect}
            accountId={listAccount}
            selectedId={route.drawerId}
            today={today}
            loadingMore={workspace.loadingMore}
            hasMore={workspace.workspace.transactions.next_cursor !== null}
            saving={workspace.saving}
            onConfirmation={(value) => {
              go({
                page: "transactions",
                reviewFilter: "",
                confirmation: value,
                drawerId: null,
                importId: null,
                accountId: null,
                recurringTab: "",
                accountsTab: "",
                paymentDueId: null,
                settingsSection: "",
              });
            }}
            onCategory={(value) => {
              setListCategory(value);
              setCategoryFamily([]);
              setCategoryDirect(false);
            }}
            onDirectOnly={() => {
              setCategoryDirect((current) => !current);
            }}
            onAccount={setListAccount}
            onOpen={openDrawer}
            onLoadMore={() => {
              void workspace.loadMoreTransactions();
            }}
            onCategorizeMany={assignMany}
            detail={
              drawerTransaction === null ? null : (
                <TransactionDrawer
                  transaction={drawerTransaction}
                  categories={workspace.workspace.categories}
                  draft={categoryDraft[drawerTransaction.id] ?? ""}
                  saving={workspace.saving === drawerTransaction.id}
                  onDraft={(categoryId) => {
                    setCategoryDraft((current) => ({
                      ...current,
                      [drawerTransaction.id]: categoryId,
                    }));
                  }}
                  onSave={(transaction) => {
                    void assignCategory(transaction);
                  }}
                  onClose={() => {
                    go({ ...route, drawerId: null });
                  }}
                />
              )
            }
          />
        ) : null}
        {route.page === "accounts" ? (
          <AccountsPage
            accounts={paymentAccounts}
            adapters={workspace.workspace.adapters}
            dues={fixtureOnAccounts ? paymentDues : payments.dues}
            today={today}
            tab={route.accountsTab}
            paymentDueId={route.paymentDueId}
            narrow={narrow}
            subscribed={false}
            saving={workspace.saving === "account"}
            missingPayment={
              route.paymentDueId !== null &&
              !(fixtureOnAccounts ? paymentDues : payments.dues).some(
                (due) => due.id === route.paymentDueId,
              )
            }
            onTab={(tab) => {
              go({
                page: "accounts",
                ...emptyRoute,
                accountsTab: tab,
              });
            }}
            onOpenPayment={(id) => {
              go({
                page: "accounts",
                ...emptyRoute,
                accountsTab: "payments",
                paymentDueId: id,
              });
            }}
            onClosePayment={() => {
              go({
                page: "accounts",
                ...emptyRoute,
                accountsTab: "payments",
              });
            }}
            onOpenNotifications={() => {
              go({
                page: "settings",
                ...emptyRoute,
                settingsSection: "notifications",
              });
            }}
            onOpenWalletAliases={() => {
              go({ page: "settings", ...emptyRoute });
            }}
            onMarkPaid={(id, amount) => {
              const due = payments.dues.find((item) => item.id === id);
              const account = paymentAccounts.find(
                (item) => item.id === due?.financial_account_id,
              );
              void payments.markPaid(id, amount, account?.display_name);
            }}
            onUndoPaid={(id) => {
              void payments.undoPaid(id);
            }}
            onSaveDue={payments.saveDue}
            onResetDue={payments.resetDue}
            onSaveAccount={async (account, draft) => {
              const closeDay =
                draft.statement_close_day === ""
                  ? null
                  : Number(draft.statement_close_day);
              const dueDay =
                draft.due_day_of_month === ""
                  ? null
                  : Number(draft.due_day_of_month);
              const after =
                draft.due_days_after_close === ""
                  ? null
                  : Number(draft.due_days_after_close);
              const card_payment: Partial<CardPaymentConfig> = {
                network: draft.network === "" ? null : draft.network,
                colour: draft.colour,
                statement_close_day: Number.isFinite(closeDay)
                  ? closeDay
                  : null,
                due_rule_kind: draft.due_rule_kind,
                due_day_of_month:
                  draft.due_rule_kind === "fixed_day" && Number.isFinite(dueDay)
                    ? dueDay
                    : null,
                due_days_after_close:
                  draft.due_rule_kind === "days_after_close" &&
                  Number.isFinite(after)
                    ? after
                    : null,
                reminders_enabled: draft.reminders_enabled,
                remind_on_due_day: draft.remind_on_due_day,
                remind_when_overdue: draft.remind_when_overdue,
                reminder_lead_days: draft.reminder_lead_days,
                next_due: previewNextDue(
                  {
                    due_rule_kind: draft.due_rule_kind,
                    due_day_of_month:
                      draft.due_rule_kind === "fixed_day" ? dueDay : null,
                    due_days_after_close:
                      draft.due_rule_kind === "days_after_close" ? after : null,
                    statement_close_day: Number.isFinite(closeDay)
                      ? closeDay
                      : null,
                  },
                  today,
                ),
              };
              const digits = draft.last4.replace(/\D/g, "").slice(-4);
              if (fixtureOnAccounts) {
                return;
              }
              const saved = await workspace.updateAccount(account.id, {
                display_name: draft.display_name,
                active: draft.active,
                card_payment,
                ...(digits !== "" && digits !== (account.last4 ?? "")
                  ? { statement_account_identifier: digits }
                  : {}),
              });
              if (!saved.ok) {
                throw new Error(saved.error);
              }
              await payments.reload();
            }}
            onCreateFromDraft={async (draft) => {
              const input = draftToCreateInput(
                draft,
                workspace.workspace.adapters,
              );
              const retryKey = JSON.stringify(input);
              const pending = createdPending.current;
              const created =
                pending !== null && pending.key === retryKey
                  ? pending.account
                  : await workspace.addAccount(input);
              if (created === null) {
                throw new Error(
                  "Example data stays in the browser. Nothing was written.",
                );
              }
              const closeDay =
                draft.statement_close_day === ""
                  ? null
                  : Number(draft.statement_close_day);
              const dueDay =
                draft.due_day_of_month === ""
                  ? null
                  : Number(draft.due_day_of_month);
              const after =
                draft.due_days_after_close === ""
                  ? null
                  : Number(draft.due_days_after_close);
              createdPending.current = { key: retryKey, account: created };
              const configured = await workspace.updateAccount(created.id, {
                active: draft.active,
                card_payment: {
                  network: draft.network === "" ? null : draft.network,
                  colour: draft.colour,
                  statement_close_day: Number.isFinite(closeDay)
                    ? closeDay
                    : null,
                  due_rule_kind: draft.due_rule_kind,
                  due_day_of_month:
                    draft.due_rule_kind === "fixed_day" &&
                    Number.isFinite(dueDay)
                      ? dueDay
                      : null,
                  due_days_after_close:
                    draft.due_rule_kind === "days_after_close" &&
                    Number.isFinite(after)
                      ? after
                      : null,
                  reminders_enabled: draft.reminders_enabled,
                  remind_on_due_day: draft.remind_on_due_day,
                  remind_when_overdue: draft.remind_when_overdue,
                  reminder_lead_days: draft.reminder_lead_days,
                },
              });
              if (!configured.ok) {
                throw new Error(
                  `Card added, but its due settings didn't save: ${configured.error}`,
                );
              }
              createdPending.current = null;
              await payments.reload();
            }}
          />
        ) : null}
        {route.page === "settings" ? (
          <SettingsPage
            identity={workspace.workspace.identity}
            accounts={workspace.workspace.accounts}
            adapters={workspace.workspace.adapters}
            categories={workspace.workspace.categories}
            tokens={workspace.workspace.tokens}
            issuedToken={workspace.issuedToken}
            coverage={workspace.workspace.coverage}
            saving={workspace.saving}
            onCreateAccount={async (input) => {
              await workspace.addAccount(input);
            }}
            onAddAlias={workspace.addWalletAlias}
            transactions={workspace.workspace.transactions.items}
            month={today.toISOString().slice(0, 7)}
            onCreateCategory={workspace.addCategory}
            onUpdateCategory={workspace.reviseCategory}
            onIssueToken={workspace.addToken}
            onRotateToken={workspace.replaceToken}
            onRevokeToken={workspace.removeToken}
            onDismissIssuedToken={workspace.dismissIssuedToken}
            onOpenAccountImports={openAccountImports}
            onOpenAccounts={() => {
              go({ page: "accounts", ...emptyRoute });
            }}
            section={route.settingsSection}
            fixture={fixtureOnAccounts}
            narrow={narrow}
            onNotice={(message, undo) => {
              if (undo !== undefined) {
                setDueNotice({ message, undo });
                return;
              }
              setToast(message);
            }}
            merchantRules={merchant.rules}
            onRemoveMerchantRule={(normalizedKey) => {
              void merchant.removeRule(normalizedKey);
            }}
          />
        ) : null}
      </AppShell>
      {dueNotice !== null ? (
        <DueUndoToast
          message={dueNotice.message}
          {...(dueNotice.undo === undefined
            ? {}
            : {
                onUndo: () => {
                  dueNotice.undo?.();
                  setDueNotice(null);
                },
              })}
        />
      ) : toast !== "" ? (
        <div className="toast" role="status">
          {toast}
        </div>
      ) : null}
    </>
  );
}

function decisionToast(review: Review, choice: string): string | null {
  if (
    choice.startsWith("match:") ||
    (review.condition_code === "reconciliation_ambiguous" &&
      choice === "reject_all")
  ) {
    return null;
  }
  return choice
    .replaceAll("_", " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function fixtureMatchSelection(): string {
  if (!import.meta.env.DEV || typeof window === "undefined") {
    return "";
  }
  const params = new URLSearchParams(window.location.search);
  if (params.get("data") !== "worst") {
    return "";
  }
  const match = params.get("match");
  if (match === null || !/^[a-z0-9-]{1,32}$/.test(match)) {
    return "";
  }
  return `example-review-match-${match}`;
}
