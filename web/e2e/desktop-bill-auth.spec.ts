import { expect, test, type Page } from "@playwright/test";

const SHOTS = process.env.SLICE3_SHOTS_DIR ?? "";
const TURNSTILE_STUB =
  'window.turnstile = {\n  render: function (el, opts) {\n    el.textContent = "Verified (Turnstile)";\n    setTimeout(function () { if (opts && opts.callback) opts.callback("e2e-turnstile-token"); }, 20);\n    return "w1";\n  },\n  reset: function () {}\n};';

async function maybeShot(page: Page, name: string): Promise<void> {
  if (SHOTS) {
    await page.screenshot({
      path: SHOTS + "/" + name + ".png",
      fullPage: false,
    });
  }
}

async function setupSignInMocks(page: Page): Promise<void> {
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
}

test("desktop /signin: default, error, loading, code step, wrong code, expired OTP", async ({
  page,
}) => {
  await setupSignInMocks(page);

  let releaseSend: (() => void) | null = null;
  await page.route("**/api/auth/signin/request-code", async (route) => {
    if (releaseSend === null) {
      await new Promise<void>((resolve) => {
        releaseSend = resolve;
      });
    }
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

  await page.route("**/api/auth/signin/verify-code", async (route) => {
    const body = route.request().postDataJSON() as { code?: string };
    if (body.code === "000000") {
      await route.fulfill({
        status: 400,
        contentType: "application/json",
        body: JSON.stringify({
          code: "wrong_code",
          title: "That code didn't work. 4 tries left. Check the newest email.",
        }),
      });
      return;
    }
    await route.fulfill({
      status: 400,
      contentType: "application/json",
      body: JSON.stringify({
        code: "code_expired",
        title: "This code expired.",
      }),
    });
  });

  await page.goto("/signin");
  await expect(page.getByText("Bill · Sign in")).toBeVisible();
  await page.getByTestId("turnstile-widget").waitFor();
  await page.waitForTimeout(100);
  await maybeShot(page, "signin-default-1440");

  // Invalid email error
  await page.getByLabel("Email").fill("not-an-email");
  await page.getByRole("button", { name: "Send code" }).click();
  await expect(page.getByRole("alert")).toContainText(
    "Enter a full email address.",
  );
  await maybeShot(page, "signin-email-error-1440");

  // Loading state
  await page.getByLabel("Email").fill("owner@example.com");
  await page.getByRole("button", { name: "Send code" }).click();
  await expect(page.getByRole("button", { name: "Sending…" })).toBeDisabled();
  await maybeShot(page, "signin-loading-1440");

  // Release send -> code step
  (releaseSend as (() => void) | null)?.();
  await expect(
    page.getByRole("heading", { name: "Check your email" }),
  ).toBeVisible();
  await maybeShot(page, "signin-code-1440");

  // Wrong code error
  await page.getByLabel("6-digit code").fill("000000");
  await expect(page.getByRole("alert")).toContainText("That code didn't work.");
  await maybeShot(page, "signin-code-error-1440");

  // Expired OTP
  await page.getByLabel("6-digit code").fill("111111");
  await expect(page.getByRole("alert")).toContainText("This code expired.");
  await expect(
    page.getByRole("button", { name: "Send a new code" }),
  ).toBeVisible();
  await maybeShot(page, "signin-code-expired-1440");
});

test("desktop app switcher opens via click and G S, filters, and closes on Esc", async ({
  page,
}) => {
  await page.goto("/?data=one#/overview");
  const trigger = page.getByRole("button", {
    name: /Switch app, current: Bill/,
  });
  await expect(trigger).toBeVisible();
  await trigger.click();
  const filter = page.getByRole("combobox", { name: "Switch app" });
  await expect(filter).toBeVisible();
  await expect(page.getByRole("option")).toHaveCount(3);
  await maybeShot(page, "switcher-1440");

  await filter.fill("pac");
  await expect(page.getByRole("option")).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(filter).toHaveCount(0);

  // G S chord reopens it
  await page.keyboard.press("g");
  await page.keyboard.press("s");
  await expect(
    page.getByRole("combobox", { name: "Switch app" }),
  ).toBeVisible();
});
