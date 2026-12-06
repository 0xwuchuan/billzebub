import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import {
  categoryColor,
  dateGroupLabel,
  formatOwnerCardLabel,
  issuerLabel,
  removeDeviceCopy,
  SAVE_ERROR_COPY,
  saveErrorMessage,
  shortMonthLabel,
} from "./labels";
import { ApiError } from "../api";

describe("formatOwnerCardLabel", () => {
  it("shows card names without bullet-masking", () => {
    expect(formatOwnerCardLabel("Citi PremierMiles")).toBe("Citi PremierMiles");
    expect(formatOwnerCardLabel("  DBS Woman's World  ")).toBe(
      "DBS Woman's World",
    );
    expect(formatOwnerCardLabel("Citi PremierMiles")).not.toMatch(/•{2,}/);
  });

  it("shows last4 digits instead of masking them", () => {
    expect(formatOwnerCardLabel("4321")).toBe("4321");
    expect(formatOwnerCardLabel("Visa 8899")).toBe("Visa • 8899");
    expect(formatOwnerCardLabel("DBS Live Fresh •••• 1234")).toBe(
      "DBS Live Fresh • 1234",
    );
    expect(formatOwnerCardLabel("4321")).not.toMatch(/•/);
  });

  it("abbreviates calendar months for coverage chips", () => {
    expect(shortMonthLabel("2026-04")).toBe("Apr");
    expect(shortMonthLabel("2026-09")).toBe("Sep");
  });
});

describe("categoryColor", () => {
  it("maps named categories and leaves Uncategorized muted", () => {
    expect(categoryColor("Groceries")).toBe("var(--bz-cat-groceries)");
    expect(categoryColor("Dining")).toBe("var(--bz-cat-dining)");
    expect(categoryColor("Uncategorized")).toBe("var(--bz-cat-uncat)");
    expect(categoryColor("")).toBe("var(--bz-cat-uncat)");
  });

  it("assigns other categories a stable hue token", () => {
    const color = categoryColor("School");
    expect(color).toMatch(/^var\(--bz-hue-/);
    expect(categoryColor("School")).toBe(color);
    expect(color).not.toMatch(/#[0-9a-fA-F]{3,8}/);
  });

  it("hashes category hues without cyan, red, or status colors", () => {
    const source = readFileSync("src/lib/labels.ts", "utf8");
    const list = source.slice(
      source.indexOf("const CATEGORY_HUES"),
      source.indexOf("] as const"),
    );
    expect(list).toMatch(/--bz-hue-lime/);
    expect(list).toMatch(/--bz-hue-yellow/);
    expect(list).not.toMatch(/--bz-hue-cyan/);
    expect(list).not.toMatch(/--bz-hue-red/);
    expect(list).not.toMatch(
      /--bz-accent|--bz-provisional|--bz-accent|--bz-danger/,
    );
  });
});

describe("dateGroupLabel", () => {
  it("uses Today, Yesterday, and a weekday heading", () => {
    const today = new Date(2026, 0, 12);
    expect(dateGroupLabel("2026-01-12", today)).toBe("Today");
    expect(dateGroupLabel("2026-01-11", today)).toBe("Yesterday");
    expect(dateGroupLabel("2026-01-10", today)).toBe("Saturday, January 10");
  });
});

describe("issuer and save/remove copy", () => {
  it("labels issuers with bank acronyms kept short", () => {
    expect(issuerLabel("citi")).toBe("Citi");
    expect(issuerLabel("dbs")).toBe("DBS");
    expect(issuerLabel("uob")).toBe("UOB");
    expect(issuerLabel("ocbc")).toBe("OCBC");
    expect(issuerLabel("example")).toBe("Example");
  });

  it("keeps field-specific save errors and rewrites generic 400 titles", () => {
    expect(saveErrorMessage(new ApiError("Invalid request"))).toBe(
      SAVE_ERROR_COPY,
    );
    expect(saveErrorMessage(new Error("due_day_of_month must be 1-31"))).toBe(
      "due_day_of_month must be 1-31",
    );
  });

  it("names the device in the remove confirm, and keeps This iPhone for this device", () => {
    const added = { name: "iPhone", created_at: "2026-08-18T09:11:00+08:00" };
    expect(removeDeviceCopy(added, true)).toBe(
      "Remove this iPhone? It will stop getting reminders.",
    );
    expect(removeDeviceCopy(added, false)).toBe(
      "Remove iPhone added 18 Aug? It will stop getting reminders.",
    );
    expect(
      removeDeviceCopy({ name: "iPad", created_at: added.created_at }, false),
    ).toBe("Remove this iPad? It will stop getting reminders.");
  });
});
