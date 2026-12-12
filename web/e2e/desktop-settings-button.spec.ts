import { expect, test } from "@playwright/test";
import { paintedContrast } from "./painted-contrast";

test.describe("1440 Settings primary button", () => {
  test("paints its label at least 4.5:1 in every state", async ({ page }) => {
    await page.goto("/?data=one#/settings");
    await page.getByRole("button", { name: "Add Category" }).first().click();
    const create = page.getByRole("button", { name: "Create Category" });
    await expect(create).toBeDisabled();
    expect(await paintedContrast(create)).toBeGreaterThanOrEqual(4.5);

    await page.getByPlaceholder("Family, Pets, Home").fill("Pets");
    await expect(create).toBeEnabled();
    // The fill eases in; wait for it to settle before sampling.
    await expect
      .poll(async () => paintedContrast(create))
      .toBeGreaterThanOrEqual(4.5);

    await create.hover();
    await expect
      .poll(async () => paintedContrast(create))
      .toBeGreaterThanOrEqual(4.5);
  });
});
