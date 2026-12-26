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
          detail: "wrong_code",
          title: "That code didn't work. 4 tries left. Check the newest email.",
        }),
      });
      return;
    }
    await route.fulfill({
      status: 400,
      contentType: "application/json",
      body: JSON.stringify({
        detail: "code_expired",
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

test("desktop /signin: disabled submit keeps full opacity, resend uses a fresh Turnstile token", async ({
  page,
}) => {
  await setupSignInMocks(page);
  const tokens: (string | null)[] = [];
  await page.route("**/api/auth/signin/request-code", async (route) => {
    const body = route.request().postDataJSON() as {
      turnstile_token?: string | null;
    };
    tokens.push(body.turnstile_token ?? null);
    if (tokens.length === 1) {
      await new Promise<void>((resolve) => setTimeout(resolve, 800));
    }
    await route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({
        status: "check_email",
        resend_in_s: tokens.length === 1 ? 1 : 30,
        expires_in_s: 300,
      }),
    });
  });
  await page.goto("/signin");
  await page.getByTestId("turnstile-widget").waitFor();
  await page.waitForTimeout(100);
  await page.getByLabel("Email").fill("owner@example.com");
  await page.getByRole("button", { name: "Send code" }).click();
  const sending = page.getByRole("button", { name: "Sending…" });
  await expect(sending).toBeDisabled();
  const style = await sending.evaluate((el) => {
    const cs = getComputedStyle(el);
    return { opacity: cs.opacity, background: cs.backgroundColor };
  });
  expect(style.opacity).toBe("1");
  expect(style.background).toBe("rgb(18, 47, 44)");

  await expect(
    page.getByRole("heading", { name: "Check your email" }),
  ).toBeVisible();
  // Verify stays disabled until all 6 digits are entered.
  await expect(page.getByRole("button", { name: "Verify" })).toBeDisabled();
  const resend = page.getByRole("button", { name: "Resend code" });
  await expect(resend).toBeVisible({ timeout: 5000 });
  await page.waitForTimeout(100);
  await resend.click();
  await expect.poll(() => tokens.length).toBe(2);
  expect(tokens[0]).toBeTruthy();
  expect(tokens[1]).toBeTruthy();
  expect(tokens[1]).not.toBe(tokens[0]);
});

test("desktop switcher: 340px popover, identity block, chord hints, aria-activedescendant, and input guard", async ({
  page,
}) => {
  const slice4Shots = process.env.SLICE4_SHOTS_DIR ?? "";
  await page.goto("/?data=one");
  const trigger = page.getByRole("button", { name: /Switch app/i });
  await expect(trigger).toBeVisible();
  await trigger.click();

  const dialog = page.getByRole("dialog", { name: "Switch app" });
  await expect(dialog).toBeVisible();
  const box = await dialog.boundingBox();
  expect(box).not.toBeNull();
  expect(Math.round(box!.width)).toBe(340);
  // Popover must not be clipped by the 264px rail: the right-most chord hint must be visible inside the viewport.
  const chordBox = await dialog
    .locator(".switcher-chord")
    .first()
    .boundingBox();
  expect(chordBox).not.toBeNull();
  expect(chordBox!.x + chordBox!.width).toBeLessThanOrEqual(
    box!.x + box!.width,
  );

  // Identity block and chord hints
  const identity = page.getByTestId("switcher-identity");
  await expect(identity).toBeVisible();
  await expect(identity).toContainText("Example Owner");
  await expect(identity).toContainText("example.owner@example.com");
  await expect(dialog).toContainText("Account & security");
  await expect(dialog.locator(".switcher-chord")).toHaveCount(4);

  // aria-activedescendant updates with arrow keys
  const combobox = page.getByRole("combobox", { name: "Switch app" });
  await expect(combobox).toHaveAttribute(
    "aria-activedescendant",
    "bill-switcher-opt-bill",
  );
  await page.keyboard.press("ArrowDown");
  await expect(combobox).toHaveAttribute(
    "aria-activedescendant",
    "bill-switcher-opt-pack",
  );

  if (slice4Shots) {
    await page.screenshot({
      path: slice4Shots + "/switcher-desktop-1440.png",
      fullPage: false,
    });
  }

  // Typing G P inside the filter input must not trigger navigation
  await combobox.fill("gp");
  await expect(combobox).toHaveValue("gp");
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
});

test("desktop switcher: current app host meets AA, filter shows focus, Tab out closes the popover", async ({
  page,
}) => {
  await page.goto("/?data=one");
  const trigger = page.getByRole("button", { name: /Switch app/i });
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "Switch app" });
  await expect(dialog).toBeVisible();

  const contrast = await dialog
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
      const surface = host.closest(".switcher-popover") as HTMLElement;
      const base = parse(getComputedStyle(surface).backgroundColor);
      const bg = over(parse(getComputedStyle(row).backgroundColor), base);
      const fg = parse(getComputedStyle(host).color);
      const [hi, lo] = [lum(fg), lum(bg)].sort((a, b) => b - a);
      return {
        color: getComputedStyle(host).color,
        ratio: (hi + 0.05) / (lo + 0.05),
      };
    });
  expect(contrast.color).toBe("rgb(168, 168, 168)");
  expect(contrast.ratio).toBeGreaterThanOrEqual(4.5);

  const filter = page.getByRole("combobox", { name: "Switch app" });
  await expect(filter).toBeFocused();
  const focusStyle = await filter.evaluate((el) => {
    const cs = getComputedStyle(el);
    return {
      visible: el.matches(":focus-visible"),
      style: cs.outlineStyle,
      width: cs.outlineWidth,
    };
  });
  expect(focusStyle.visible).toBe(true);
  expect(focusStyle.style).toBe("solid");
  expect(parseFloat(focusStyle.width)).toBeGreaterThanOrEqual(2);

  // Tab through the popover's focusable items; leaving it closes it.
  for (let i = 0; i < 8; i++) {
    if ((await dialog.count()) === 0) break;
    await page.keyboard.press("Tab");
  }
  await expect(dialog).toHaveCount(0);
});
