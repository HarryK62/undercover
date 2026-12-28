import { MARCUS } from "./auth";
import { expect, signIn, test } from "./test";

test("a senior handler changes a setting, and others can only look", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Settings" }).click();
  const limit = page.getByLabel("Spending limit for each round");
  await expect(limit).toHaveValue("0.50");
  await limit.fill("0.75");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(
    page.getByText("Spending limit for each round: $0.50 to $0.75"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Change settings" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.reload();
  await expect(limit).toHaveValue("0.75");
  await expect(
    page.getByRole("row").filter({ hasText: "$0.75" }),
  ).toContainText("Dana Whitfield");

  await page.getByRole("button", { name: "Sign out" }).click();
  await signIn(page, MARCUS);
  await page.goto("/#/settings");
  await expect(page.getByText(/but not change them/)).toBeVisible();
  await expect(limit).not.toBeEditable();
});

test("the appearance stays after a reload", async ({ page }) => {
  await page.goto("/#/settings");
  const background = () =>
    page.evaluate(
      () => getComputedStyle(document.documentElement).backgroundColor,
    );
  await page.getByLabel("Dark").check();
  await expect.poll(background).toBe("rgb(4, 35, 46)");
  await page.reload();
  await expect(page.getByLabel("Dark")).toBeChecked();
  await expect.poll(background).toBe("rgb(4, 35, 46)");
  await page.getByLabel("Light").check();
  await expect.poll(background).toBe("rgb(240, 244, 245)");
});
