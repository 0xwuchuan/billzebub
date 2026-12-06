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

  test("urgent Mark paid on Payments keeps hover contrast >= 4.5:1", async ({
    page,
  }) => {
    await page.goto("/?data=worst#/accounts");
    await page.getByRole("button", { name: "Payments" }).click();
    const markPaid = page.locator(".payment-row .mark-paid.is-urgent").first();
    await expect(markPaid).toBeVisible();
    await markPaid.scrollIntoViewIfNeeded();
    await markPaid.hover();
    expect(await markPaid.evaluate((el) => el.matches(":hover"))).toBe(true);
    const png = await markPaid.screenshot();
    const ratio = await page.evaluate(async (b64) => {
      const image = new Image();
      image.src = `data:image/png;base64,${b64}`;
      await image.decode();
      const canvas = document.createElement("canvas");
      canvas.width = image.width;
      canvas.height = image.height;
      const ctx = canvas.getContext("2d");
      if (ctx === null) {
        throw new Error("no canvas");
      }
      ctx.drawImage(image, 0, 0);
      const { data } = ctx.getImageData(0, 0, image.width, image.height);
      const lum = (r: number, g: number, b: number) => {
        const to = (channel: number) => {
          const c = channel / 255;
          return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
        };
        return 0.2126 * to(r) + 0.7152 * to(g) + 0.0722 * to(b);
      };
      const buckets = new Map<
        string,
        { n: number; r: number; g: number; b: number; l: number }
      >();
      for (let i = 0; i < data.length; i += 4) {
        const r = data[i] ?? 0;
        const g = data[i + 1] ?? 0;
        const b = data[i + 2] ?? 0;
        const key = `${r >> 3},${g >> 3},${b >> 3}`;
        const cur = buckets.get(key);
        if (cur === undefined) {
          buckets.set(key, { n: 1, r, g, b, l: lum(r, g, b) });
        } else {
          cur.n += 1;
        }
      }
      const ranked = [...buckets.values()].sort((a, b) => b.n - a.n);
      const bg = ranked[0];
      if (bg === undefined) {
        throw new Error("empty screenshot");
      }
      // The label is near-black on this button; use the darkest well-populated cluster.
      const text =
        ranked
          .filter((item) => item.n >= 20 && item.l < bg.l - 0.05)
          .sort((a, b) => a.l - b.l)[0] ?? ranked.at(-1);
      if (text === undefined) {
        throw new Error("no text pixels");
      }
      return (Math.max(bg.l, text.l) + 0.05) / (Math.min(bg.l, text.l) + 0.05);
    }, png.toString("base64"));
    expect(ratio).toBeGreaterThanOrEqual(4.5);
  });
});
