import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  MIXED_ACCOUNTS,
  accountsForShot,
  duesForShot,
} from "../../dev/cardDueFixture";
import { UpcomingStrip } from "./UpcomingStrip";

const today = new Date(2026, 11, 6);

describe("UpcomingStrip", () => {
  it("orders overdue, due today, upcoming, then paid, in SGD", () => {
    render(
      <UpcomingStrip
        accounts={MIXED_ACCOUNTS}
        dues={duesForShot("mixed")}
        today={today}
        onOpenPayments={vi.fn()}
        onOpenAccounts={vi.fn()}
        onMarkPaid={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("heading", { name: /Upcoming payments/i }),
    ).toBeInTheDocument();
    const text = document.body.textContent ?? "";
    expect(text.indexOf("Citi Rewards")).toBeLessThan(
      text.indexOf("Citi PremierMiles"),
    );
    expect(text.indexOf("Citi PremierMiles")).toBeLessThan(
      text.indexOf("DBS Woman's World"),
    );
    expect(screen.getAllByText(/SGD /).length).toBeGreaterThan(0);
  });

  it("shows the four empty states", () => {
    const cases = [
      ["empty-accounts", "Add a card to track payment due dates"],
      ["no-rule", "Set a due date for"],
      ["all-paid", "All card payments paid up"],
      ["none-upcoming", "Nothing due in the next 14 days"],
    ] as const;
    for (const [shot, copy] of cases) {
      const { unmount } = render(
        <UpcomingStrip
          accounts={accountsForShot(shot)}
          dues={duesForShot(shot)}
          today={today}
          onOpenPayments={vi.fn()}
          onOpenAccounts={vi.fn()}
          onMarkPaid={vi.fn()}
        />,
      );
      expect(screen.getByText(new RegExp(copy))).toBeInTheDocument();
      if (shot === "all-paid" || shot === "none-upcoming") {
        expect(
          screen.getAllByRole("button", { name: "All payments →" }),
        ).toHaveLength(1);
      }
      if (shot === "all-paid") {
        expect(screen.queryByText("Paid 1 Dec")).not.toBeInTheDocument();
      }
      unmount();
    }
  });
});
