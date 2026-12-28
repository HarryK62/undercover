// Every page needs a signed-in handler, so each test starts signed in as Dana.
import type { Page } from "@playwright/test";
import { test as base } from "@playwright/test";
import { DANA, PASSWORD } from "./auth";

export { expect } from "@playwright/test";

export async function signIn(page: Page, email: string) {
  await page.goto("/");
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("button", { name: "Sign out" }).waitFor();
}

export const test = base.extend({
  page: async ({ page }, use) => {
    await signIn(page, DANA);
    await use(page);
  },
});
