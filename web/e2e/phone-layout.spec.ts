import { expect, test, type Locator } from "@playwright/test";

type Box = { x: number; y: number; width: number; height: number };

async function box(locator: Locator): Promise<Box> {
  const result = await locator.boundingBox();
  expect(result).not.toBeNull();
  return result!;
}

function disjointX(left: Box, right: Box) {
  expect(left.x + left.width).toBeLessThanOrEqual(right.x + 0.5);
}

for (const data of ["one", "worst"]) {
  test.describe(`390 layout (${data})`, () => {
    test("Overview strip rows do not collide and keep the status dot", async ({
      page,
    }) => {
      await page.goto(`/?data=${data}#/overview`);
      const rows = page.locator(".upcoming-phone-row");
      await expect(rows.first()).toBeVisible();
      for (let index = 0; index < (await rows.count()); index += 1) {
        const row = rows.nth(index);
        const main = await box(row.locator(".upcoming-phone-main"));
        const amount = await box(row.locator(".payment-amount"));
        const rowBox = await box(row);
        disjointX(main, amount);
        expect(amount.x + amount.width).toBeLessThanOrEqual(
          rowBox.x + rowBox.width + 0.5,
        );
        const dot = await box(row.locator(".status-dot"));
        expect(dot.width).toBeGreaterThan(0);
        expect(dot.x).toBeGreaterThanOrEqual(main.x - 0.5);
        const name = await box(row.locator(".upcoming-cell-name"));
        const status = await box(row.locator(".due-line-status"));
        disjointX(status, amount);
        expect(name.y + name.height).toBeLessThanOrEqual(status.y + 0.5);
        const check = row.locator(".mark-paid-round");
        if ((await check.count()) > 0) {
          const checkBox = await box(check);
          disjointX(amount, checkBox);
          expect(checkBox.width).toBeGreaterThanOrEqual(44);
          expect(checkBox.height).toBeGreaterThanOrEqual(44);
        }
      }
    });

    test("Payments rows and filter chips fit at 390", async ({ page }) => {
      await page.goto(`/?data=${data}#/accounts`);
      await page.getByRole("button", { name: "Payments" }).tap();
      const rows = page.locator(".payment-row");
      await expect(rows.first()).toBeVisible();
      for (let index = 0; index < (await rows.count()); index += 1) {
        const row = rows.nth(index);
        const main = await box(row.locator(".payment-main"));
        const amount = await box(row.locator(".payment-amount"));
        disjointX(main, amount);
        const dot = await box(row.locator(".status-dot"));
        const status = await box(row.locator(".due-line-status"));
        disjointX(status, amount);
        expect(dot.x).toBeGreaterThanOrEqual(status.x - 0.5);
        expect(dot.x + dot.width).toBeLessThanOrEqual(
          status.x + status.width + 0.5,
        );
        const markPaid = row.locator(".mark-paid");
        if ((await markPaid.count()) > 0) {
          const markBox = await box(markPaid);
          disjointX(amount, markBox);
          expect(markBox.height).toBeGreaterThanOrEqual(44);
          expect(markBox.width).toBeGreaterThanOrEqual(44);
        }
      }
      const tabs = page.locator(".accounts-toolbar .accounts-tab-chip");
      expect(await tabs.count()).toBe(2);
      for (let index = 0; index < (await tabs.count()); index += 1) {
        expect((await box(tabs.nth(index))).height).toBeGreaterThanOrEqual(44);
      }
      const chips = page.locator(".payment-filters .filter-chip");
      for (let index = 0; index < (await chips.count()); index += 1) {
        const chipBox = await box(chips.nth(index));
        expect(chipBox.height).toBeGreaterThanOrEqual(44);
        expect(chipBox.width).toBeLessThanOrEqual(221);
      }
    });
  });
}
