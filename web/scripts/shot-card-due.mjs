import { mkdir, copyFile } from "node:fs/promises";
import { join } from "node:path";
import { chromium } from "@playwright/test";

const root = new URL("../..", import.meta.url).pathname;
const mockDir = "/workspace/billzebub-redesign/card-due-reminders";
const dests = [
  join(root, "docs/card-due-reminders"),
  "/workspace/billzebub-redesign/card-due-reminders/forge-pr-r4",
];
const origin = process.env.SHOT_ORIGIN ?? "http://127.0.0.1:4179";

const shots = [
  { name: "accounts-cards", url: "/?data=worst#/accounts", scroll: true },
  { name: "accounts-empty", url: "/?data=empty&shot=empty-accounts#/accounts" },
  { name: "accounts-no-rule", url: "/?data=worst&shot=no-rule#/accounts" },
  { name: "accounts-worst", url: "/?data=worst&shot=worst#/accounts" },
  {
    name: "accounts-payments",
    url: "/?data=worst#/accounts/payments",
    scroll: true,
  },
  {
    name: "accounts-payment-record",
    url: "/?data=worst#/accounts/payments/due-premiermiles",
  },
  { name: "overview-strip", url: "/?data=worst#/overview", scroll: true },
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
  {
    name: "settings-accounts-moved",
    url: "/?data=worst#/settings",
    scroll: true,
  },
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
];

const widths = [
  { width: 1440, height: 900, suffix: "1440" },
  { width: 1280, height: 800, suffix: "1280" },
  { width: 390, height: 844, suffix: "390", hasTouch: true },
];

const sbs = [
  [
    "01-accounts-desktop-dark.png",
    "accounts-cards-1440.png",
    "sbs-01-accounts-1440.png",
  ],
  [
    "02-accounts-phone-dark.png",
    "accounts-cards-390.png",
    "sbs-02-accounts-390.png",
  ],
  [
    "03-card-face-system-dark.png",
    "accounts-cards-1440.png",
    "sbs-03-card-faces-1440.png",
  ],
  [
    "04a-card-config-desktop-dark.png",
    "accounts-card-config-1440.png",
    "sbs-04a-config-1440.png",
  ],
  [
    "04b-card-config-phone-dark.png",
    "accounts-card-config-390.png",
    "sbs-04b-config-390.png",
  ],
  [
    "05a-overview-strip-desktop-dark.png",
    "overview-strip-1440.png",
    "sbs-05a-strip-1440.png",
  ],
  [
    "05c-overview-strip-phone-dark.png",
    "overview-strip-390.png",
    "sbs-05c-strip-390.png",
  ],
  [
    "06-payments-desktop-dark.png",
    "accounts-payments-1440.png",
    "sbs-06-payments-1440.png",
  ],
  [
    "07-payments-phone-dark.png",
    "accounts-payments-390.png",
    "sbs-07-payments-390.png",
  ],
  [
    "08-notifications-phone-dark.png",
    "notifications-granted-390.png",
    "sbs-08-notify-390.png",
  ],
  [
    "09-notifications-desktop-dark.png",
    "notifications-desktop-1440.png",
    "sbs-09-notify-1440.png",
  ],
];

async function hideChrome(page) {
  await page.addStyleTag({
    content: `[data-agentation-toolbar], .dev-fixture-switch { display: none !important; }`,
  });
}

async function writeAll(path, dests) {
  const file = path.split("/").at(-1);
  const first = dests[0];
  const from = join(first, file);
  if (path !== from) {
    await copyFile(path, from);
  }
  for (const dest of dests.slice(1)) {
    await copyFile(from, join(dest, file));
  }
}

for (const dest of dests) {
  await mkdir(dest, { recursive: true });
}

const browser = await chromium.launch();
for (const shot of shots) {
  for (const viewport of widths) {
    if (shot.name === "notifications-desktop" && viewport.width === 390) {
      continue;
    }
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      deviceScaleFactor: 1,
      hasTouch: Boolean(viewport.hasTouch),
    });
    const page = await context.newPage();
    await page.goto(`${origin}${shot.url}`, { waitUntil: "networkidle" });
    await hideChrome(page);
    await page.waitForTimeout(250);
    const file = `${shot.name}-${viewport.suffix}.png`;
    const first = join(dests[0], file);
    await page.screenshot({ path: first, fullPage: false });
    await writeAll(first, dests);
    console.log("wrote", file);
    if (shot.scroll && viewport.width === 390) {
      await page.evaluate(() => {
        const stage =
          document.querySelector(".stage") ?? document.scrollingElement;
        stage?.scrollBy(0, 400);
      });
      await page.waitForTimeout(200);
      const scrolled = `${shot.name}-390-scrolled.png`;
      const scrolledPath = join(dests[0], scrolled);
      await page.screenshot({ path: scrolledPath, fullPage: false });
      await writeAll(scrolledPath, dests);
      console.log("wrote", scrolled);
    }
    await context.close();
  }
}

for (const viewport of widths) {
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    hasTouch: Boolean(viewport.hasTouch),
  });
  const page = await context.newPage();
  await page.goto(`${origin}/?data=worst#/accounts`, {
    waitUntil: "networkidle",
  });
  await hideChrome(page);
  await page
    .getByRole("button", { name: /Citi PremierMiles/ })
    .first()
    .click();
  await page.getByRole("dialog").waitFor({ timeout: 5000 });
  await page.waitForTimeout(200);
  const file = `accounts-card-config-${viewport.suffix}.png`;
  const first = join(dests[0], file);
  await page.screenshot({ path: first, fullPage: false });
  await writeAll(first, dests);
  console.log("wrote", file);
  await context.close();
}

for (const viewport of widths) {
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    hasTouch: Boolean(viewport.hasTouch),
  });
  const page = await context.newPage();
  await page.goto(`${origin}/?data=worst#/accounts`, {
    waitUntil: "networkidle",
  });
  await hideChrome(page);
  await page.getByRole("button", { name: /^\+ Add card/ }).click();
  await page.getByRole("dialog").waitFor({ timeout: 5000 });
  await page.waitForTimeout(200);
  const file = `accounts-add-card-${viewport.suffix}.png`;
  const first = join(dests[0], file);
  await page.screenshot({ path: first, fullPage: false });
  await writeAll(first, dests);
  console.log("wrote", file);
  await context.close();
}

{
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    hasTouch: true,
  });
  const page = await context.newPage();
  await page.goto(
    `${origin}/?data=worst&notify=granted#/settings/notifications`,
    {
      waitUntil: "networkidle",
    },
  );
  await hideChrome(page);
  await page.locator("[data-remove-for]").nth(1).click();
  await page.waitForTimeout(200);
  const file = "notifications-remove-confirm-390.png";
  const first = join(dests[0], file);
  await page.screenshot({ path: first, fullPage: false });
  await writeAll(first, dests);
  console.log("wrote", file);
  await context.close();
}

{
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
  });
  const page = await context.newPage();
  await page.goto(`${origin}/?data=worst#/accounts`, {
    waitUntil: "networkidle",
  });
  await hideChrome(page);
  await page.getByRole("button", { name: "Payments" }).click();
  const markPaid = page.locator(".payment-row .mark-paid.is-urgent").first();
  await markPaid.waitFor();
  await markPaid.hover();
  await page.waitForTimeout(200);
  const file = "accounts-markpaid-hover-1440.png";
  const first = join(dests[0], file);
  await page.screenshot({ path: first, fullPage: false });
  await writeAll(first, dests);
  console.log("wrote", file);
  await context.close();
}

await browser.close();

console.log("shots done");
