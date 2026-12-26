import { expect, test, type Page } from "@playwright/test";

const SHOTS = process.env.SLICE3_SHOTS_DIR ?? "";
const TURNSTILE_STUB =
  'window.__tsCount = 0;\n  window.turnstile = {\n  render: function (el, opts) {\n    el.textContent = "Verified (Turnstile)";\n    window.__tsOpts = opts;\n    setTimeout(function () { window.__tsCount += 1; if (opts && opts.callback) opts.callback("e2e-turnstile-token-" + window.__tsCount); }, 20);\n    return "w1";\n  },\n  reset: function () {\n    var opts = window.__tsOpts;\n    setTimeout(function () { window.__tsCount += 1; if (opts && opts.callback) opts.callback("e2e-turnstile-token-" + window.__tsCount); }, 20);\n  }\n};';

async function maybeShot(page: Page, name: string): Promise<void> {
  if (SHOTS) {
    await page.screenshot({
      path: SHOTS + "/" + name + ".png",
      fullPage: false,
    });
  }
}

async function assertFits390(page: Page): Promise<void> {
  const m = await page.evaluate(() => ({
    sw: document.documentElement.scrollWidth,
    iw: window.innerWidth,
  }));
  expect(m.iw).toBe(390);
  expect(m.sw).toBeLessThanOrEqual(390);
}

test("phone 390 /signin: default, error, code step, expired OTP, no horizontal overflow", async ({
  page,
}) => {
  await page.route("https://challenges.cloudflare.com/**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/javascript",
      body: TURNSTILE_STUB,
    }),
  );
  await page.route("**/api/auth/config", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        platform_auth_enabled: true,
        turnstile_site_key: "test-site-key",
        apps_shell_url: "https://apps.wuchuan.xyz",
        tailscale_header_auth_enabled: true,
      }),
    }),
  );
  await page.route("**/api/auth/signin/request-code", (route) =>
    route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({
        status: "check_email",
        resend_in_s: 30,
        expires_in_s: 300,
      }),
    }),
  );
  await page.route("**/api/auth/signin/verify-code", (route) =>
    route.fulfill({
      status: 400,
      contentType: "application/json",
      body: JSON.stringify({
        detail: "code_expired",
        title: "This code expired.",
      }),
    }),
  );

  await page.goto("/signin");
  await page.getByTestId("turnstile-widget").waitFor();
  await page.waitForTimeout(100);
  await assertFits390(page);
  await maybeShot(page, "signin-default-390");

  await page.getByLabel("Email").fill("owner@example.com");
  await page.getByRole("button", { name: "Send code" }).tap();
  await expect(
    page.getByRole("heading", { name: "Enter your code" }),
  ).toBeVisible();
  await expect(page.getByText(/Sent to owner@example.com/)).toBeVisible();
  await assertFits390(page);
  await maybeShot(page, "signin-code-390");

  await page.getByLabel("6-digit code").fill("111111");
  await expect(
    page.getByRole("button", { name: "Send a new code" }),
  ).toBeVisible();
  await assertFits390(page);
  await maybeShot(page, "signin-code-expired-390");
});

test("phone 390 app switcher opens as bottom sheet from nav drawer", async ({
  page,
}) => {
  await page.goto("/?data=one#/overview");
  await page.getByRole("button", { name: "Open navigation" }).tap();
  await page.getByRole("button", { name: /Switch app, current: Bill/ }).tap();
  const dialog = page.getByRole("dialog", { name: "Switch app" });
  await expect(dialog).toBeVisible();
  await assertFits390(page);
  await maybeShot(page, "switcher-390");
  await page.getByRole("button", { name: "Close", exact: true }).tap();
  await expect(dialog).toHaveCount(0);
});

test("phone 390: Change email lets a corrected address send during the resend cooldown", async ({
  page,
}) => {
  await page.route("https://challenges.cloudflare.com/**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/javascript",
      body: TURNSTILE_STUB,
    }),
  );
  await page.route("**/api/auth/config", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        platform_auth_enabled: true,
        turnstile_site_key: "test-site-key",
        apps_shell_url: "https://apps.wuchuan.xyz",
        tailscale_header_auth_enabled: true,
      }),
    }),
  );
  const sentTo: string[] = [];
  await page.route("**/api/auth/signin/request-code", async (route) => {
    const body = route.request().postDataJSON() as { email?: string };
    sentTo.push(body.email ?? "");
    await route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({
        status: "check_email",
        resend_in_s: 30,
        expires_in_s: 300,
      }),
    });
  });
  await page.goto("/signin");
  await page.getByTestId("turnstile-widget").waitFor();
  await page.waitForTimeout(100);

  // Turnstile sits between the email field and Send code.
  const order = await page.evaluate(() => {
    const email = document.getElementById("bill-signin-email");
    const widget = document.querySelector('[data-testid="turnstile-widget"]');
    const button = document.querySelector("button.auth-submit");
    if (!email || !widget || !button) return "missing";
    const after = (a: Element, b: Element) =>
      Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    return after(email, widget) && after(widget, button) ? "ok" : "wrong";
  });
  expect(order).toBe("ok");

  await page.getByLabel("Email").fill("typo@example.com");
  await page.getByRole("button", { name: "Send code" }).tap();
  await expect(
    page.getByRole("heading", { name: "Enter your code" }),
  ).toBeVisible();
  await expect(page.getByText(/Resend code in 0:/)).toBeVisible();
  if (SHOTS) {
    await page.screenshot({
      path: SHOTS + "/signin-code-turnstile-390.png",
    });
  }

  await page.getByRole("button", { name: "‹ Change email" }).tap();
  const email = page.getByLabel("Email");
  await email.fill("correct@example.com");
  const send = page.getByRole("button", { name: "Send code" });
  await expect(send).toBeEnabled();
  if (SHOTS) {
    await page.screenshot({
      path: SHOTS + "/signin-change-email-cooldown-390.png",
    });
  }
  await send.tap();
  await expect(
    page.getByRole("heading", { name: "Enter your code" }),
  ).toBeVisible();
  await expect(page.getByText(/Sent to correct@example.com/)).toBeVisible();

  // Enter submits too.
  await page.getByRole("button", { name: "‹ Change email" }).tap();
  await page.getByLabel("Email").fill("third@example.com");
  await expect(page.getByRole("button", { name: "Send code" })).toBeEnabled();
  await page.getByLabel("Email").press("Enter");
  await expect(page.getByText(/Sent to third@example.com/)).toBeVisible();
  expect(sentTo).toEqual([
    "typo@example.com",
    "correct@example.com",
    "third@example.com",
  ]);
});

test("phone 390 switcher sheet: grabber, 44px Close, identity block, inert background, focus trap", async ({
  page,
}) => {
  const slice4Shots = process.env.SLICE4_SHOTS_DIR ?? "";
  await page.goto("/?data=one");
  await page.getByRole("button", { name: "Open navigation" }).tap();
  const trigger = page
    .locator("#mobile-nav")
    .getByRole("button", { name: /Switch app/i });
  await expect(trigger).toBeVisible();
  await trigger.tap();

  const sheet = page.getByRole("dialog", { name: "Switch app" });
  await expect(sheet).toBeVisible();
  await expect(sheet.locator(".switcher-sheet-grabber")).toBeVisible();
  await expect(sheet.getByTestId("switcher-identity")).toContainText(
    "Example Owner",
  );

  // Close button tap target >= 44x44
  const closeBtn = sheet.getByRole("button", { name: "Close" });
  const closeBox = await closeBtn.boundingBox();
  expect(closeBox).not.toBeNull();
  expect(closeBox!.width).toBeGreaterThanOrEqual(44);
  expect(closeBox!.height).toBeGreaterThanOrEqual(44);

  // Background is inert while sheet is open; sheet itself is not inert
  const inertCheck = await page.evaluate(() => ({
    topbar: document.querySelector(".topbar")?.hasAttribute("inert") ?? false,
    stage: document.querySelector(".stage")?.hasAttribute("inert") ?? false,
    navDrawer:
      document.querySelector(".nav-drawer")?.hasAttribute("inert") ?? false,
    sheetInert:
      document.querySelector(".switcher-sheet")?.closest("[inert]") !== null,
  }));
  expect(inertCheck).toEqual({
    topbar: true,
    stage: true,
    navDrawer: true,
    sheetInert: false,
  });

  // Focus moved into the sheet and Tab stays trapped inside
  const focusedInside = await page.evaluate(() => {
    const sheetEl = document.querySelector(".switcher-sheet");
    return Boolean(sheetEl && sheetEl.contains(document.activeElement));
  });
  expect(focusedInside).toBe(true);
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press("Tab");
    const stillInside = await page.evaluate(() => {
      const sheetEl = document.querySelector(".switcher-sheet");
      return Boolean(sheetEl && sheetEl.contains(document.activeElement));
    });
    expect(stillInside).toBe(true);
  }

  if (slice4Shots) {
    await page.screenshot({
      path: slice4Shots + "/switcher-mobile-390.png",
      fullPage: false,
    });
  }

  await closeBtn.tap();
  await expect(sheet).toHaveCount(0);
  const restored = await page.evaluate(() => ({
    topbar: document.querySelector(".topbar")?.hasAttribute("inert") ?? false,
    stage: document.querySelector(".stage")?.hasAttribute("inert") ?? false,
  }));
  expect(restored).toEqual({ topbar: false, stage: false });
});

test("phone 390 switcher sheet: Escape closes only the sheet, keeps the nav drawer open, and restores focus to the trigger", async ({
  page,
}) => {
  await page.goto("/?data=one");
  await page.getByRole("button", { name: "Open navigation" }).tap();
  const trigger = page
    .locator("#mobile-nav")
    .getByRole("button", { name: /Switch app/i });
  await expect(trigger).toBeVisible();
  await trigger.tap();

  const sheet = page.getByRole("dialog", { name: "Switch app" });
  await expect(sheet).toBeVisible();

  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await expect(page.locator(".nav-drawer.open")).toHaveCount(1);
  await expect(trigger).toBeVisible();
  await expect(trigger).toBeFocused();
  expect(
    await page.evaluate(() => document.activeElement === document.body),
  ).toBe(false);

  // A second Escape still closes the drawer as before.
  await page.keyboard.press("Escape");
  await expect(page.locator(".nav-drawer.open")).toHaveCount(0);
});

test("phone 390 switcher sheet: current app host text meets AA on the current-row background", async ({
  page,
}) => {
  await page.goto("/?data=one");
  await page.getByRole("button", { name: "Open navigation" }).tap();
  await page
    .locator("#mobile-nav")
    .getByRole("button", { name: /Switch app/i })
    .tap();
  const sheet = page.getByRole("dialog", { name: "Switch app" });
  await expect(sheet).toBeVisible();

  const result = await sheet
    .locator(".switcher-item.is-current .switcher-item-host")
    .evaluate((host) => {
      const parse = (value: string) =>
        (value.match(/[\d.]+/g) ?? []).map(Number);
      const over = (top: number[], bottom: number[]) => {
        const alpha = top.length > 3 ? top[3] : 1;
        return [0, 1, 2].map((i) => top[i] * alpha + bottom[i] * (1 - alpha));
      };
      const lum = (rgb: number[]) => {
        const [r, g, b] = rgb.map((c) => {
          const s = c / 255;
          return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      };
      const row = host.closest(".switcher-item") as HTMLElement;
      const surface = host.closest(".switcher-sheet") as HTMLElement;
      const base = parse(getComputedStyle(surface).backgroundColor);
      const bg = over(parse(getComputedStyle(row).backgroundColor), base);
      const fg = parse(getComputedStyle(host).color);
      const [hi, lo] = [lum(fg), lum(bg)].sort((a, b) => b - a);
      return {
        color: getComputedStyle(host).color,
        ratio: (hi + 0.05) / (lo + 0.05),
      };
    });
  expect(result.color).toBe("rgb(168, 168, 168)");
  expect(result.ratio).toBeGreaterThanOrEqual(4.5);
});
