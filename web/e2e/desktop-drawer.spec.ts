import { expect, test } from "@playwright/test";

test.describe("1440 account drawer", () => {
  test("card config is a fixed, right-docked drawer over a scrim and returns focus", async ({
    page,
  }) => {
    await page.goto("/?data=one#/accounts");
    const opener = page
      .getByRole("button", { name: /Citi PremierMiles/ })
      .first();
    await opener.click();

    const drawer = page.getByRole("dialog", { name: "Citi PremierMiles" });
    await expect(drawer).toBeVisible();
    expect(await drawer.evaluate((el) => getComputedStyle(el).position)).toBe(
      "fixed",
    );
    const box = await drawer.boundingBox();
    expect(box).not.toBeNull();
    expect(Math.round(box!.x + box!.width)).toBe(1440);
    expect(Math.round(box!.y)).toBe(0);
    expect(Math.round(box!.height)).toBe(900);
    expect(box!.x).toBeGreaterThan(400);

    const scrim = page.locator(".accounts-drawer-backdrop");
    await expect(scrim).toBeVisible();
    const scrimBox = await scrim.boundingBox();
    expect(Math.round(scrimBox!.width)).toBe(1440);
    expect(Math.round(scrimBox!.height)).toBe(900);
    expect(
      await scrim.evaluate((el) => getComputedStyle(el).backgroundColor),
    ).not.toBe("rgba(0, 0, 0, 0)");

    await page.keyboard.press("Escape");
    await expect(drawer).toHaveCount(0);
    await expect(opener).toBeFocused();
  });

  test("Add card opens as the same fixed drawer", async ({ page }) => {
    await page.goto("/?data=one#/accounts");
    await page.getByRole("button", { name: /^\+ Add card/ }).click();
    const drawer = page.getByRole("dialog", { name: "Add card" });
    await expect(drawer).toBeVisible();
    expect(await drawer.evaluate((el) => getComputedStyle(el).position)).toBe(
      "fixed",
    );
    await expect(page.locator(".accounts-drawer-backdrop")).toBeVisible();
  });

  test("Enter on a focused Mark paid marks the payment paid", async ({
    page,
  }) => {
    await page.goto("/?data=one#/accounts");
    await page.getByRole("button", { name: "Payments" }).click();
    const markPaid = page.locator(".payment-row .mark-paid").first();
    await expect(markPaid).toBeVisible();
    await markPaid.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText(/marked paid/)).toBeVisible();
  });

  test("Mark paid hover keeps text contrast >= 4.5:1", async ({ page }) => {
    await page.goto("/?data=one#/accounts");
    await page.getByRole("button", { name: "Payments" }).click();
    const markPaid = page.locator(".payment-row .mark-paid").first();
    await markPaid.hover();
    const colours = await markPaid.evaluate((el) => {
      const style = getComputedStyle(el);
      return { fg: style.color, bg: style.backgroundColor };
    });
    const parse = (value: string) =>
      value
        .match(/[\d.]+/g)!
        .slice(0, 3)
        .map(Number);
    const lum = ([r, g, b]: number[]) => {
      const [lr, lg, lb] = [r, g, b].map((channel) => {
        const c = channel! / 255;
        return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * lr! + 0.7152 * lg! + 0.0722 * lb!;
    };
    const a = lum(parse(colours.fg));
    const b = lum(parse(colours.bg));
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    expect(ratio).toBeGreaterThanOrEqual(4.5);
  });
});
