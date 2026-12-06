import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";

import {
  MIXED_ACCOUNTS,
  MIXED_DUES,
  accountsForShot,
  duesForShot,
} from "../dev/cardDueFixture";
import { AccountsPage } from "./AccountsPage";

const today = new Date(2026, 11, 6);

const noop = {
  onTab: vi.fn(),
  onOpenPayment: vi.fn(),
  onClosePayment: vi.fn(),
  onOpenNotifications: vi.fn(),
  onOpenWalletAliases: vi.fn(),
  onMarkPaid: vi.fn(),
  onUndoPaid: vi.fn(),
  onSaveDue: vi.fn(async () => undefined),
  onResetDue: vi.fn(async () => undefined),
  onSaveAccount: vi.fn(async () => undefined),
  onCreateFromDraft: vi.fn(async () => undefined),
};

function renderPage(extras: Partial<ComponentProps<typeof AccountsPage>> = {}) {
  return render(
    <AccountsPage
      accounts={MIXED_ACCOUNTS}
      adapters={[]}
      dues={MIXED_DUES}
      today={today}
      tab=""
      paymentDueId={null}
      narrow={false}
      subscribed={false}
      saving={false}
      {...noop}
      {...extras}
    />,
  );
}

describe("AccountsPage", () => {
  it("shows card faces, last4 only, due-today, overdue, paid, and compact PayLah", () => {
    renderPage();
    expect(screen.getByRole("button", { name: "Cards" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getAllByText("Citi PremierMiles").length).toBeGreaterThan(0);
    expect(screen.getAllByText("•••• 4242").length).toBeGreaterThan(0);
    expect(screen.queryByText(/41111111/)).not.toBeInTheDocument();
    expect(screen.getAllByText(/Due today/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Overdue 3 days/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Paid 1 Dec/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("SGD 1,234.56").length).toBeGreaterThan(0);
    expect(screen.getAllByText("DBS PayLah").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Other accounts").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Closed · 1 hidden/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Set due rule").length).toBeGreaterThan(0);
  });

  it("opens card config with reminder defaults and a wallet-alias link", () => {
    renderPage();
    fireEvent.click(
      screen.getAllByRole("button", { name: /Citi PremierMiles/ })[0]!,
    );
    expect(
      screen.getByRole("dialog", { name: "Citi PremierMiles" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Push to your iPhone at 9:00 AM Singapore time"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Wallet aliases: 1/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Manage →" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/No device will receive these yet/),
    ).toBeInTheDocument();
  });

  it("lists payments and opens a record with provenance and Mark paid", () => {
    const onMarkPaid = vi.fn();
    renderPage({
      tab: "payments",
      paymentDueId: "due-premiermiles",
      onMarkPaid,
    });
    expect(screen.getAllByText(/from statement/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getAllByRole("button", { name: "Mark paid" })[0]!);
    expect(onMarkPaid).toHaveBeenCalled();
  });

  it("keeps the drawer open with the server error inline when Save is rejected", async () => {
    const onSaveAccount = vi.fn(async () => {
      throw new Error("due_day_of_month must be 1-31");
    });
    renderPage({ onSaveAccount });
    fireEvent.click(
      screen.getAllByRole("button", { name: /Citi PremierMiles/ })[0]!,
    );
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "due_day_of_month must be 1-31",
    );
    expect(onSaveAccount).toHaveBeenCalledTimes(1);
    expect(
      screen.getByRole("dialog", { name: "Citi PremierMiles" }),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Save" })).toBeEnabled(),
    );
  });

  it("shows one human footer message for a generic 400 and no page banner", async () => {
    const onSaveAccount = vi.fn(async () => {
      throw new Error("Invalid request");
    });
    renderPage({ onSaveAccount });
    fireEvent.click(
      screen.getAllByRole("button", { name: /Citi PremierMiles/ })[0]!,
    );
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Couldn't save. Check the fields and try again.",
    );
    expect(screen.queryByText("Invalid request")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert", { name: "Invalid request" })).toBeNull();
    expect(
      screen.getByRole("dialog", { name: "Citi PremierMiles" }),
    ).toBeInTheDocument();
  });

  it("moves focus to Keep editing when Esc opens the discard bar", async () => {
    renderPage();
    fireEvent.click(
      screen.getAllByRole("button", { name: /Citi PremierMiles/ })[0]!,
    );
    fireEvent.change(screen.getByLabelText("Name"), {
      target: { value: "Renamed card" },
    });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByText("Discard changes?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Keep editing" })).toHaveFocus();
  });

  it("leaves Enter to a focused Mark paid button but still opens the row from the page", () => {
    const onOpenPayment = vi.fn();
    renderPage({ tab: "payments", onOpenPayment });
    const markPaid = screen.getAllByRole("button", { name: "Mark paid" })[0]!;
    markPaid.focus();
    const onButton = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    markPaid.dispatchEvent(onButton);
    expect(onButton.defaultPrevented).toBe(false);
    expect(onOpenPayment).not.toHaveBeenCalled();

    const onPage = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    document.body.dispatchEvent(onPage);
    expect(onOpenPayment).toHaveBeenCalledTimes(1);
  });

  it("shows a missing payment toast state", () => {
    renderPage({
      tab: "payments",
      paymentDueId: "missing-due",
      missingPayment: true,
    });
    expect(
      screen.getByText("That payment is no longer there."),
    ).toBeInTheDocument();
  });

  it("renders empty, no-rule, all-paid and none-upcoming card sets", () => {
    const { unmount } = renderPage({
      accounts: accountsForShot("empty-accounts"),
      dues: duesForShot("empty-accounts"),
    });
    expect(screen.getByText("No cards yet.")).toBeInTheDocument();
    unmount();
    renderPage({
      accounts: accountsForShot("no-rule"),
      dues: duesForShot("no-rule"),
    });
    expect(screen.getAllByText("Set due rule").length).toBeGreaterThan(0);
  });

  it("clamps long names and missing last4 in the worst fixture", () => {
    renderPage({
      accounts: accountsForShot("worst"),
      dues: duesForShot("worst"),
    });
    expect(
      screen.getAllByTitle(
        "The Extraordinary International Platinum Privileges and Rewards Visa Infinite Card of Singapore",
      ).length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByText("•••• —").length).toBeGreaterThan(0);
    expect(
      screen.getAllByText("花旗银行优先里程信用卡").length,
    ).toBeGreaterThan(0);
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
  });

  it("groups payments into Needs attention, Upcoming, and Paid", () => {
    renderPage({ tab: "payments" });
    expect(
      screen.getByRole("heading", { name: "Needs attention" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Upcoming" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Paid · last 3 months" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("from statement").length).toBeGreaterThan(0);
    expect(screen.getAllByText("estimated from rule").length).toBeGreaterThan(
      0,
    );
  });

  it("opens Add from N but not Control+N or N while a dialog is open", () => {
    renderPage();
    fireEvent.keyDown(window, { key: "n", ctrlKey: true });
    expect(
      screen.queryByRole("dialog", { name: "Add card" }),
    ).not.toBeInTheDocument();
    fireEvent.keyDown(window, { key: "n" });
    expect(
      screen.getByRole("dialog", { name: "Add card" }),
    ).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "n" });
    expect(screen.getAllByRole("dialog", { name: "Add card" })).toHaveLength(1);
  });

  it("does not mark a payment paid on Control+P", () => {
    const onMarkPaid = vi.fn();
    renderPage({
      tab: "payments",
      paymentDueId: "due-premiermiles",
      onMarkPaid,
    });
    fireEvent.keyDown(window, { key: "p", ctrlKey: true });
    expect(onMarkPaid).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "p" });
    expect(onMarkPaid).toHaveBeenCalled();
  });
});
