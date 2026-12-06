import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

const shell = readFileSync("src/styles/shell.css", "utf8");
const screens = readFileSync("src/styles/screens.css", "utf8");
const tokens = readFileSync(
  "src/tokens.css".replace("src/tokens.css", "src/styles/tokens.css"),
  "utf8",
);

describe("retheme follow-up nits", () => {
  it("gives the phone stage 6px block start so search focus rings are not clipped", () => {
    const phone = shell.slice(shell.lastIndexOf("@media (max-width: 52rem)"));
    const stage = phone.slice(
      phone.indexOf("  .stage {"),
      phone.indexOf("  .toast {"),
    );
    expect(stage).toMatch(/padding-block-start:\s*6px/);
    expect(stage).not.toMatch(/padding-top:\s*0/);
  });

  it("scopes the full-width admin chip to the phone breakpoint", () => {
    const unscoped = screens.slice(
      0,
      screens.indexOf("@media (max-width: 52rem)"),
    );
    expect(unscoped).not.toMatch(
      /\.cat-admin-name \.cat-chip\s*\{[^}]*max-width:\s*100%/,
    );
    const phone = screens.slice(screens.indexOf("@media (max-width: 52rem)"));
    expect(phone).toMatch(
      /\.cat-admin-name \.cat-chip\s*\{[^}]*max-width:\s*100%/,
    );
  });

  it("uses the scrim token for the category picker backdrop", () => {
    expect(tokens).toMatch(/--bz-scrim:/);
    const backdrop = screens.slice(
      screens.indexOf(".cat-picker-backdrop {"),
      screens.indexOf(".cat-picker-option.is-back {"),
    );
    expect(backdrop).toMatch(/background:\s*var\(--bz-scrim\)/);
    expect(backdrop).not.toMatch(/#0a0a0a/);
  });
});
