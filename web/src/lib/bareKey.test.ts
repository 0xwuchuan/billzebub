import { describe, expect, it } from "vitest";

import {
  dialogIsOpen,
  focusIsInInput,
  hasKeyModifier,
  isBareKey,
  isBarePageKey,
} from "./bareKey";

function key(
  name: string,
  extras: Partial<KeyboardEvent> & { target?: EventTarget | null } = {},
): KeyboardEvent {
  const event = new KeyboardEvent("keydown", {
    key: name,
    ctrlKey: Boolean(extras.ctrlKey),
    metaKey: Boolean(extras.metaKey),
    altKey: Boolean(extras.altKey),
    bubbles: true,
  });
  if (extras.target !== undefined) {
    Object.defineProperty(event, "target", { value: extras.target });
  }
  return event;
}

describe("bare page keys", () => {
  it("accepts a letter with no modifiers", () => {
    expect(isBareKey(key("p"), "p")).toBe(true);
    expect(isBareKey(key("P"), "p")).toBe(true);
    expect(isBareKey(key("n"), "N")).toBe(true);
  });

  it("ignores Control, Meta, and Alt", () => {
    expect(hasKeyModifier(key("p", { ctrlKey: true }))).toBe(true);
    expect(isBareKey(key("p", { ctrlKey: true }), "p")).toBe(false);
    expect(isBareKey(key("p", { metaKey: true }), "p")).toBe(false);
    expect(isBareKey(key("n", { altKey: true }), "n")).toBe(false);
    expect(isBarePageKey(key("p", { ctrlKey: true }), "p")).toBe(false);
  });

  it("ignores keys while focus is in an input", () => {
    const input = document.createElement("input");
    expect(focusIsInInput(input)).toBe(true);
    expect(isBareKey(key("p", { target: input }), "p")).toBe(false);
    const area = document.createElement("textarea");
    expect(isBareKey(key("n", { target: area }), "n")).toBe(false);
  });

  it("ignores page keys while a dialog is open", () => {
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    document.body.append(dialog);
    expect(dialogIsOpen()).toBe(true);
    expect(isBarePageKey(key("n"), "n")).toBe(false);
    expect(isBareKey(key("p"), "p")).toBe(true);
    dialog.remove();
    expect(dialogIsOpen()).toBe(false);
    expect(isBarePageKey(key("n"), "n")).toBe(true);
  });
});

describe("Enter and Space on interactive targets", () => {
  it("leaves Enter and Space to buttons, links and role=button", () => {
    const button = document.createElement("button");
    const link = document.createElement("a");
    link.href = "#/x";
    const role = document.createElement("div");
    role.setAttribute("role", "button");
    const inner = document.createElement("span");
    button.append(inner);
    for (const target of [button, inner, link, role]) {
      expect(isBarePageKey(key("Enter", { target }), "Enter")).toBe(false);
      expect(isBarePageKey(key(" ", { target }), " ")).toBe(false);
    }
  });

  it("still takes Enter from the page and letter keys on a button", () => {
    const button = document.createElement("button");
    expect(
      isBarePageKey(key("Enter", { target: document.body }), "Enter"),
    ).toBe(true);
    expect(isBarePageKey(key("j", { target: button }), "j")).toBe(true);
  });
});
