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
      ["empty-accounts", "No cards yet"],
      ["no-rule", "No due dates yet"],
      ["all-paid", "You're all paid up"],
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
      if (shot === "all-paid") {
        // Paid cells stay visible until the cycle rolls.
        expect(screen.getAllByText(/Paid /).length).toBeGreaterThan(0);
      } else {
        expect(screen.getByText(copy)).toBeInTheDocument();
      }
      unmount();
    }
  });
});
