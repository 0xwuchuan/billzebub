import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

const shell = readFileSync("src/styles/shell.css", "utf8");
const base = readFileSync("src/styles/base.css", "utf8");
const screens = readFileSync("src/styles/screens.css", "utf8");
const html = readFileSync("index.html", "utf8");
const main = readFileSync("src/main.tsx", "utf8");
const app = readFileSync("src/App.tsx", "utf8");

function withoutHoverMedia(source: string): string {
  const needle = "@media (hover: hover) and (pointer: fine)";
  let result = "";
  let index = 0;
  while (index < source.length) {
    const at = source.indexOf(needle, index);
    if (at === -1) {
      result += source.slice(index);
      break;
    }
    result += source.slice(index, at);
    const open = source.indexOf("{", at);
    let depth = 0;
    let cursor = open;
    for (; cursor < source.length; cursor += 1) {
      const char = source[cursor];
      if (char === "{") {
        depth += 1;
      } else if (char === "}") {
        depth -= 1;
        if (depth === 0) {
          cursor += 1;
          break;
        }
      }
    }
    index = cursor;
  }
  return result;
}

function blockAfter(source: string, marker: string): string {
  const start = source.indexOf(marker);
  expect(start).toBeGreaterThanOrEqual(0);
  return source.slice(start);
}

describe("phone layout contracts", () => {
  it("keeps the entrance animation from trapping fixed chrome", () => {
    const keyframes = base.slice(
      base.indexOf("@keyframes stage-enter"),
      base.indexOf("@keyframes bar-rise"),
    );
    expect(keyframes).not.toMatch(/transform/);
  });

  it("gives phone icon buttons, a 44px target", () => {
    const phone = blockAfter(shell, "@media (max-width: 52rem)");
    expect(phone).toMatch(/\.icon-btn\s*\{[^}]*min-width:\s*2\.75rem/);
    expect(phone).toMatch(/\.icon-btn\s*\{[^}]*min-height:\s*2\.75rem/);
  });

  it("anchors the transaction sheet to the bottom of the phone viewport", () => {
    const phone = blockAfter(shell, "@media (max-width: 52rem)");
    const drawer = phone.slice(
      phone.indexOf(".drawer {"),
      phone.indexOf(".drawer.open"),
    );
    expect(drawer).toMatch(/bottom:\s*0/);
    expect(drawer).toMatch(/top:\s*auto/);
  });

  it("lets the settings dialog body scroll inside the dialog", () => {
    expect(screens).toMatch(/\.settings-dialog\s*\{[^}]*display:\s*flex/);
    expect(screens).toMatch(
      /\.settings-dialog-body\s*\{[^}]*overflow-y:\s*auto/,
    );
    expect(screens).toMatch(/\.settings-dialog-body\s*\{[^}]*min-height:\s*0/);
  });

  it("keeps phone drawer section labels in flow above their groups", () => {
    const groups = shell.slice(
      shell.indexOf(".nav-drawer .rail-group,"),
      shell.indexOf(".nav-drawer .rail-item"),
    );
    expect(groups).toMatch(/\.nav-drawer \.rail-accounts/);
    expect(groups).toMatch(/flex-shrink:\s*0/);
    expect(groups).toMatch(/min-height:\s*auto/);
    expect(groups).not.toMatch(/min-height:\s*0/);
    expect(groups).not.toMatch(/position:\s*absolute/);
    expect(groups).not.toMatch(/position:\s*sticky/);
    expect(groups).not.toMatch(/margin-top:\s*-/);
  });

  it("gives transaction checkboxes a 44px phone hit target", () => {
    const phone = blockAfter(screens, "@media (max-width: 52rem)");
    const check = phone.slice(
      phone.indexOf(".tx-check {"),
      phone.indexOf(".tx-check input"),
    );
    expect(check).toMatch(/min-width:\s*2\.75rem/);
    expect(check).toMatch(/min-height:\s*2\.75rem/);
  });

  it("lets phone counterparty names use two lines instead of one clipped line", () => {
    const phone = blockAfter(screens, "@media (max-width: 52rem)");
    const name = phone.slice(phone.indexOf(".tx-row-copy strong {"));
    expect(name).toMatch(/white-space:\s*normal/);
    expect(name).toMatch(/-webkit-line-clamp:\s*2/);
  });

  it("lets transaction filter chips share a row", () => {
    const phone = blockAfter(screens, "@media (max-width: 52rem)");
    const filter = phone.slice(
      phone.indexOf(".add-filter {"),
      phone.indexOf(".add-filter-menu"),
    );
    expect(filter).toMatch(/width:\s*auto/);
    expect(filter).not.toMatch(/width:\s*100%/);
  });

  it("pins phone Review actions in a dock and scrolls only the category list", () => {
    const phoneStart = screens.indexOf("@media (max-width: 52rem)");
    const phoneEnd = screens.indexOf("@media (min-width: 52.01rem)");
    const phone = screens.slice(phoneStart, phoneEnd);
    const desk = screens.slice(0, phoneStart);
    expect(phone).toMatch(
      /\.stage:has\(\.review-page\)\s*\{[^}]*overflow:\s*hidden/,
    );
    expect(phone).toMatch(
      /\.review-page \.decision-subject\s*\{[^}]*-webkit-line-clamp:\s*2/,
    );
    expect(phone).toMatch(
      /\.review-page \.cat-picker-list\s*\{[^}]*overflow:\s*auto/,
    );
    expect(phone).toMatch(
      /\.review-page \.cat-picker-list\s*\{[^}]*max-height:\s*none/,
    );
    const dock = phone.slice(
      phone.indexOf(".review-page .review-action-dock {"),
    );
    expect(dock).toMatch(/safe-area-inset-bottom/);
    expect(dock).toMatch(/border-top:\s*1px solid var\(--bz-border\)/);
    expect(dock).toMatch(/background:\s*var\(--bz-bg-raised\)/);
    expect(desk).not.toMatch(/\.review-action-dock/);
  });

  it("does not stretch an empty Review card to the viewport", () => {
    const tablet = blockAfter(screens, "@media (max-width: 64rem)");
    const empty = tablet.slice(tablet.indexOf(".evidence-pane.is-empty"));
    expect(empty).toMatch(/min-height:\s*0/);
  });

  it("keeps hover rules behind a fine pointer", () => {
    for (const source of [base, shell, screens]) {
      expect(withoutHoverMedia(source)).not.toMatch(/:hover/);
      expect(source).toMatch(/@media \(hover: hover\) and \(pointer: fine\)/);
    }
  });

  it("uses dynamic viewport units and keeps zoom enabled", () => {
    const css = `${base}\n${shell}\n${screens}`;
    expect(css).not.toMatch(/100vh/);
    expect(css).toMatch(/minmax\(40vh,\s*1fr\)/);
    expect(html).toMatch(/viewport-fit=cover/);
    expect(html).toMatch(/interactive-widget=resizes-content/);
    expect(html).not.toMatch(/maximum-scale|user-scalable/);
    expect(html).toMatch(/theme-color/);
    expect(html).toMatch(/#0a0a0a/);
    expect(html).not.toMatch(/#f2f0e5|#1c1b1a/);
  });

  it("sets the mobile baseline on the document and controls", () => {
    expect(base).toMatch(/-webkit-tap-highlight-color:\s*transparent/);
    expect(base).toMatch(/overscroll-behavior:\s*none/);
    expect(base).toMatch(
      /@media \(pointer: coarse\)\s*\{\s*input,\s*textarea,\s*select\s*\{\s*\/\*[^*]*\*\/\s*font-size:\s*16px;/,
    );
    expect(base.slice(0, base.indexOf("@media (pointer: coarse)"))).not.toMatch(
      /font-size:\s*16px/,
    );
    expect(base).toMatch(/touch-action:\s*manipulation/);
    expect(base).not.toMatch(/body\s*\{[^}]*user-select:\s*none/);
    expect(base).toMatch(/\.amount,\s*\n\.tx-amount[\s\S]*user-select:\s*text/);
  });

  it("presses wide surfaces with a background instead of a scale", () => {
    const scale = base.slice(
      base.indexOf(".btn:active"),
      base.indexOf(".recurring-strip,"),
    );
    expect(scale).toMatch(/transform:\s*scale\(var\(--bz-press\)\)/);
    for (const selector of [
      ".queue-item:active",
      ".tx-row-main:active",
      ".cat-row:active",
      ".recurring-strip:active",
      ".bento-attention-hit:active",
    ]) {
      expect(scale).not.toContain(selector);
    }
    expect(base).toMatch(
      /\.recurring-strip:active,\s*\n\.bento-attention-hit:active\s*\{[^}]*background:\s*var\(--bz-bg-hover\)/,
    );
    expect(base).toMatch(
      /\.tx-row-main:active,[\s\S]*?background:\s*var\(--bz-bg-hover\)/,
    );
    const reduced = base.slice(
      base.indexOf("@media (prefers-reduced-motion: reduce)"),
    );
    expect(reduced).toMatch(/transform:\s*none/);
    expect(reduced).not.toMatch(
      /\.queue-item:active|\.tx-row-main:active|\.cat-row:active|\.recurring-strip:active|\.bento-attention-hit:active/,
    );
  });

  it("pads the phone drawer and sheets away from the notch", () => {
    const drawer = shell.slice(
      shell.indexOf(".nav-drawer.open"),
      shell.indexOf(".nav-drawer .rail-body"),
    );
    expect(drawer).toMatch(/safe-area-inset-top/);
    expect(drawer).toMatch(/safe-area-inset-bottom/);
    expect(drawer).toMatch(/safe-area-inset-left/);
    expect(shell).toMatch(
      /\.drawer-body\s*\{[^}]*overscroll-behavior:\s*contain/,
    );
    expect(screens).toMatch(
      /\.settings-dialog-body\s*\{[^}]*overscroll-behavior:\s*contain/,
    );
  });

  it("clamps a phone merchant title to two lines across the row", () => {
    const phone = blockAfter(screens, ".merchant-group-head {");
    const head = phone.slice(
      phone.lastIndexOf(".merchant-group-head {"),
      phone.indexOf(".merchant-group-title,"),
    );
    expect(head).toMatch(/grid-template-columns:\s*auto minmax\(0,\s*1fr\)/);
    const title = phone.slice(phone.lastIndexOf(".merchant-group-title,"));
    expect(title).toMatch(/\.merchant-group h2\s*\{[^}]*min-width:\s*0/);
    expect(title).toMatch(/-webkit-line-clamp:\s*2/);
    expect(title).toMatch(/-webkit-box-orient:\s*vertical/);
  });

  it("wraps merchant meta only between segments, never inside dates or amount", () => {
    expect(screens).toMatch(
      /\.merchant-dates,\s*\.merchant-meta-total\s*\{[^}]*white-space:\s*nowrap/,
    );
  });

  it("gives clipped focus stops an inset ring and a visible skip link", () => {
    expect(base).toMatch(
      /\.recurring-strip:focus-visible,\s*\.cat-picker-trigger:focus-visible,\s*\.tx-row-main:focus-visible\s*\{[^}]*outline-offset:\s*-2px/,
    );
    expect(base).toMatch(/\.skip-link:focus-visible\s*\{[^}]*clip:\s*auto/);
    expect(shell).toMatch(
      /\.rail-body\s*\{[^}]*margin-inline:\s*-6px;[^}]*padding-inline:\s*6px/,
    );
    expect(shell).toMatch(/\.stage\s*\{[^}]*scroll-padding-block/);
    expect(shell).toMatch(
      /\.drawer-hero \.decision-subject\s*\{[^}]*-webkit-line-clamp:\s*3/,
    );
  });

  it("lifts dev chrome above the phone merchant save dock", () => {
    const phone = blockAfter(screens, "--merchant-save-dock-height");
    expect(phone).toMatch(
      /--merchant-save-dock-height:\s*calc\(\s*1px \+ var\(--bz-space-3\) \+ 2\.75rem \+ var\(--bz-space-3\)\s*\)/,
    );
    const lift = phone.slice(
      phone.indexOf("body:has(.merchant-save-dock)"),
      phone.indexOf(".merchant-save-dock .btn"),
    );
    expect(lift).toMatch(/\[data-agentation-toolbar\]/);
    expect(lift).toMatch(/\.dev-fixture-switch/);
    expect(lift).toMatch(
      /bottom:\s*calc\(\s*var\(--merchant-save-dock-height\)\s*\+\s*12px\s*\+\s*env\(safe-area-inset-bottom,\s*0px\)\s*\)/,
    );
    expect(main).toMatch(/import\.meta\.env\.DEV \? \([\s\S]*<Agentation/);
    expect(app).toMatch(/import\.meta\.env\.DEV \? <DemoDataChrome \/> : null/);
  });

  it("clears the transactions bulk bar, including the safe area", () => {
    const phone = blockAfter(screens, "@media (max-width: 52rem)");
    expect(phone).toMatch(
      /\.tx-page\.has-bulk\s*\{[^}]*safe-area-inset-bottom/,
    );
    const bulk = phone.slice(phone.indexOf(".bulk-bar {"));
    expect(bulk).toMatch(/transform:\s*none/);
    expect(bulk).not.toMatch(/translateX/);
  });
});
