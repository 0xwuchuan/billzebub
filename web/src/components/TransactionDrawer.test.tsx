import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Transaction } from "../api";
import { TransactionDrawer } from "./TransactionDrawer";

const originalMatchMedia = window.matchMedia;

const transaction: Transaction = {
  id: "00000000-0000-0000-0000-000000000010",
  version: 1,
  financial_account: {
    id: "00000000-0000-0000-0000-000000000011",
    name: "Synthetic Card",
  },
  counterparty: "Synthetic Coffee",
  posted_amount: { amount: "-12.34", currency: "SGD" },
  authorized_amount: null,
  effective_date: "2026-01-10",
  kind: "expense",
  category_splits: [
    {
      id: "00000000-0000-0000-0000-000000000012",
      name: "Groceries",
      amount: { amount: "12.34", currency: "SGD" },
    },
  ],
  reviews: [],
};

afterEach(() => {
  window.matchMedia = originalMatchMedia;
});

describe("TransactionDrawer", () => {
  it("renders an in-flow detail on desk, with a confirmation dot and no backdrop", () => {
    render(
      <TransactionDrawer
        transaction={transaction}
        categories={[]}
        draft=""
        saving={false}
        onDraft={() => undefined}
        onSave={() => undefined}
        onClose={() => undefined}
      />,
    );

    const detail = screen.getByRole("complementary", {
      name: "Synthetic Coffee",
    });
    expect(detail).toHaveClass("tx-detail");
    expect(detail.querySelector(".decision-hero")).not.toBeNull();
    expect(detail.querySelector(".cat-chip")).toHaveTextContent("Groceries");
    expect(detail.querySelector(".confirm-dot")).not.toBeNull();
    expect(detail).toHaveTextContent("Confirmed by Statement Claim");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.querySelector(".drawer-backdrop")).toBeNull();
  });

  it("keeps a dialog and backdrop on the phone overlay", () => {
    window.matchMedia = ((query: string) => ({
      matches: query.includes("max-width"),
      media: query,
      onchange: null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    })) as typeof window.matchMedia;
    const onClose = vi.fn();
    render(
      <TransactionDrawer
        transaction={transaction}
        categories={[]}
        draft=""
        saving={false}
        onDraft={() => undefined}
        onSave={() => undefined}
        onClose={onClose}
      />,
    );

    expect(
      screen.getByRole("dialog", { name: "Synthetic Coffee" }),
    ).toBeInTheDocument();
    expect(document.querySelector(".tx-detail")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Close detail" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("moves focus into the phone drawer, traps Tab, and returns focus on close", () => {
    window.matchMedia = ((query: string) => ({
      matches: query.includes("max-width"),
      media: query,
      onchange: null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    })) as typeof window.matchMedia;
    const drawer = (open: Transaction | null) => (
      <>
        <button type="button">Synthetic opener row</button>
        <TransactionDrawer
          transaction={open}
          categories={[]}
          draft=""
          saving={false}
          onDraft={() => undefined}
          onSave={() => undefined}
          onClose={() => undefined}
        />
      </>
    );
    const { rerender } = render(drawer(null));
    const opener = screen.getByRole("button", { name: "Synthetic opener row" });
    opener.focus();

    rerender(drawer(transaction));
    const dialog = screen.getByRole("dialog", { name: "Synthetic Coffee" });
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Close" }),
    );

    const stops = Array.from(
      dialog.querySelectorAll<HTMLElement>(
        "a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled])",
      ),
    );
    const first = stops[0];
    const last = stops.at(-1);
    expect(first).toBeDefined();
    expect(last).toBeDefined();
    last?.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(last);
    opener.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(dialog).toContainElement(document.activeElement as HTMLElement);

    rerender(drawer(null));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it("does not trap focus in the desk detail pane", () => {
    const outside = document.createElement("button");
    document.body.append(outside);
    outside.focus();
    render(
      <TransactionDrawer
        transaction={transaction}
        categories={[]}
        draft=""
        saving={false}
        onDraft={() => undefined}
        onSave={() => undefined}
        onClose={() => undefined}
      />,
    );
    expect(document.activeElement).toBe(outside);
    outside.remove();
  });

  it("makes the rail, topbar, and stage inert while the phone drawer is open", () => {
    window.matchMedia = ((query: string) => ({
      matches: query.includes("max-width"),
      media: query,
      onchange: null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    })) as typeof window.matchMedia;
    const { rerender, unmount } = render(
      <div className="app">
        <aside className="rail">
          <button type="button">Overview</button>
        </aside>
        <div className="main">
          <header className="topbar">
            <button type="button">Menu</button>
          </header>
          <main className="stage">
            <TransactionDrawer
              transaction={transaction}
              categories={[]}
              draft=""
              saving={false}
              onDraft={() => undefined}
              onSave={() => undefined}
              onClose={() => undefined}
            />
          </main>
        </div>
      </div>,
    );
    expect(document.querySelector(".rail")).toHaveAttribute("inert");
    expect(document.querySelector(".topbar")).toHaveAttribute("inert");
    expect(document.querySelector(".stage")).toHaveAttribute("inert");
    expect(screen.getByRole("dialog")).not.toHaveAttribute("inert");
    rerender(
      <div className="app">
        <aside className="rail">
          <button type="button">Overview</button>
        </aside>
        <div className="main">
          <header className="topbar">
            <button type="button">Menu</button>
          </header>
          <main className="stage" />
        </div>
      </div>,
    );
    expect(document.querySelector(".rail")).not.toHaveAttribute("inert");
    expect(document.querySelector(".topbar")).not.toHaveAttribute("inert");
    expect(document.querySelector(".stage")).not.toHaveAttribute("inert");
    unmount();
  });
});
