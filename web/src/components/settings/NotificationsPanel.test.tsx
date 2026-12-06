import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FIXTURE_DEVICES } from "../../dev/cardDueFixture";
import { NotificationsPanel } from "./NotificationsPanel";

describe("NotificationsPanel", () => {
  it("walks the four phone states and the desktop read-only copy", () => {
    const { rerender } = render(
      <NotificationsPanel
        fixture
        shot="not-installed"
        narrow
        onNotice={vi.fn()}
      />,
    );
    expect(screen.getByText("Add to Home Screen")).toBeInTheDocument();
    expect(
      screen.getByRole("button", {
        name: "Turn on notifications on this iPhone",
      }),
    ).toBeDisabled();
    expect(screen.getByText(/Needs iOS 16.4 or later/)).toBeInTheDocument();

    rerender(
      <NotificationsPanel fixture shot="ask" narrow onNotice={vi.fn()} />,
    );
    expect(
      screen.getByRole("button", {
        name: "Turn on notifications on this iPhone",
      }),
    ).toBeEnabled();

    rerender(
      <NotificationsPanel fixture shot="denied" narrow onNotice={vi.fn()} />,
    );
    expect(
      screen.getByText(
        /Settings › Notifications › billzebub › Allow Notifications/,
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Check again" }),
    ).toBeInTheDocument();

    rerender(
      <NotificationsPanel fixture shot="granted" narrow onNotice={vi.fn()} />,
    );
    expect(
      screen.getByText(/Notifications are on for this iPhone/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Send test notification" }),
    ).toBeInTheDocument();

    rerender(
      <NotificationsPanel
        fixture
        shot="desktop"
        narrow={false}
        onNotice={vi.fn()}
      />,
    );
    expect(screen.getByText(/Desktop can't subscribe/)).toBeInTheDocument();
  });

  it("confirms remove in place: Keep is focused, Esc keeps, no Undo", () => {
    const onNotice = vi.fn();
    render(
      <NotificationsPanel fixture shot="granted" narrow onNotice={onNotice} />,
    );
    const removeButtons = screen.getAllByRole("button", { name: /^Remove / });
    const first = removeButtons[0]!;
    fireEvent.click(first);
    expect(
      screen.getByText("Remove this iPhone? It will stop getting reminders."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Keep" })).toHaveFocus();
    expect(onNotice).not.toHaveBeenCalled();

    fireEvent.keyDown(screen.getByRole("button", { name: "Keep" }), {
      key: "Escape",
    });
    expect(
      screen.queryByText("Remove this iPhone? It will stop getting reminders."),
    ).not.toBeInTheDocument();
    expect(onNotice).not.toHaveBeenCalled();
    expect(
      screen
        .getAllByRole("button", { name: /^Remove / })[0]!
        .getAttribute("data-remove-for"),
    ).toBe(first.getAttribute("data-remove-for"));
    expect(
      screen.getAllByRole("button", { name: /^Remove / })[0],
    ).toHaveFocus();

    fireEvent.click(screen.getAllByRole("button", { name: /^Remove / })[0]!);
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(onNotice.mock.calls[0]?.[0]).toMatch(/removed/);
    expect(onNotice.mock.calls[0]?.[1]).toBeUndefined();
    // Focus moves to the next row's Remove, not BODY.
    expect(document.activeElement?.getAttribute("data-remove-for")).not.toBe(
      null,
    );
  });

  it("labels the row whose id matches this iPhone", () => {
    render(
      <NotificationsPanel fixture shot="granted" narrow onNotice={vi.fn()} />,
    );
    expect(screen.getByText("This iPhone")).toBeInTheDocument();
  });

  it("labels a disabled subscription as needing re-enabling", () => {
    render(
      <NotificationsPanel fixture shot="granted" narrow onNotice={vi.fn()} />,
    );
    expect(
      screen.getByText(/This device needs re-enabling/),
    ).toBeInTheDocument();
    expect(FIXTURE_DEVICES.some((device) => device.disabled_at)).toBe(true);
  });

  it("uses the other device's name or added date in the confirm", () => {
    render(
      <NotificationsPanel fixture shot="granted" narrow onNotice={vi.fn()} />,
    );
    const buttons = screen.getAllByRole("button", { name: /^Remove / });
    fireEvent.click(buttons.at(-1)!);
    expect(
      screen.getByText(
        "Remove iPhone added 18 Aug? It will stop getting reminders.",
      ),
    ).toBeInTheDocument();
  });
});
