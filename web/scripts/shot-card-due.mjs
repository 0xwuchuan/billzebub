import { mkdir, copyFile } from "node:fs/promises";
import { join } from "node:path";
import { chromium } from "playwright";

const root = new URL("../..", import.meta.url).pathname;
const dests = [
  join(root, "docs/card-due-reminders"),
  "/workspace/billzebub-redesign/card-due-reminders/forge-pr",
];
const origin = process.env.SHOT_ORIGIN ?? "http://127.0.0.1:4179";

const shots = [
  { name: "accounts-cards", url: "/?data=worst#/accounts" },
  { name: "accounts-empty", url: "/?data=empty&shot=empty-accounts#/accounts" },
  { name: "accounts-no-rule", url: "/?data=worst&shot=no-rule#/accounts" },
  { name: "accounts-worst", url: "/?data=worst&shot=worst#/accounts" },
  { name: "accounts-payments", url: "/?data=worst#/accounts/payments" },
  {
    name: "accounts-payment-record",
    url: "/?data=worst#/accounts/payments/due-premiermiles",
  },
  { name: "overview-strip", url: "/?data=worst#/overview" },
  { name: "overview-strip-empty", url: "/?data=empty#/overview" },
  {
    name: "overview-strip-no-rule",
    url: "/?data=worst&shot=no-rule#/overview",
  },
  {
    name: "overview-strip-all-paid",
    url: "/?data=worst&shot=all-paid#/overview",
  },
  {
    name: "overview-strip-none-upcoming",
    url: "/?data=worst&shot=none-upcoming#/overview",
  },
  { name: "settings-accounts-moved", url: "/?data=worst#/settings" },
  {
    name: "notifications-not-installed",
    url: "/?data=worst&notify=not-installed#/settings/notifications",
  },
  {
    name: "notifications-ask",
    url: "/?data=worst&notify=ask#/settings/notifications",
  },
  {
    name: "notifications-granted",
    url: "/?data=worst&notify=granted#/settings/notifications",
  },
  {
    name: "notifications-denied",
    url: "/?data=worst&notify=denied#/settings/notifications",
  },
  {
    name: "notifications-desktop",
    url: "/?data=worst&notify=desktop#/settings/notifications",
  },
  {
    name: "nit68-tx-search-focus-after",
    url: "/?data=worst#/transactions",
    after: "search",
  },
  {
    name: "nit68-cat-admin-after",
    url: "/?data=worst#/settings",
    after: "taxonomy",
  },
];

async function prepare(page, after) {
  if (after === "search") {
    const field = page
      .locator("input[type=search], .tx-toolbar .field")
      .first();
    await field.click();
    await field.focus();
    return;
  }
  if (after === "taxonomy") {
    const chip = page.locator(".cat-admin-name, .settings-taxonomy").first();
    if ((await chip.count()) > 0) {
      await chip.scrollIntoViewIfNeeded();
    }
  }
}

const widths = [
  { width: 1440, height: 900, suffix: "1440" },
  { width: 390, height: 844, suffix: "390" },
];

const browser = await chromium.launch();
for (const dest of dests) {
  await mkdir(dest, { recursive: true });
}
for (const shot of shots) {
  for (const viewport of widths) {
    if (shot.name === "notifications-desktop" && viewport.width === 390)
      continue;
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      deviceScaleFactor: 1,
    });
    const page = await context.newPage();
    await page.goto(`${origin}${shot.url}`, { waitUntil: "networkidle" });
    await page.waitForTimeout(250);
    if (shot.after) {
      await prepare(page, shot.after);
      await page.waitForTimeout(150);
    }
    const file = `${shot.name}-${viewport.suffix}.png`;
    const first = join(dests[0], file);
    await page.screenshot({ path: first, fullPage: false });
    for (const dest of dests.slice(1)) {
      await copyFile(first, join(dest, file));
    }
    console.log("wrote", file);
    await context.close();
  }
}

for (const viewport of widths) {
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
  });
  const page = await context.newPage();
  await page.goto(`${origin}/?data=worst#/accounts`, {
    waitUntil: "networkidle",
  });
  await page
    .getByRole("button", { name: /Citi PremierMiles/ })
    .first()
    .click();
  await page.getByRole("dialog").waitFor({ timeout: 5000 });
  const file = `accounts-card-config-${viewport.suffix}.png`;
  const first = join(dests[0], file);
  await page.screenshot({ path: first, fullPage: false });
  for (const dest of dests.slice(1)) {
    await copyFile(first, join(dest, file));
  }
  console.log("wrote", file);
  await context.close();
}

await browser.close();
