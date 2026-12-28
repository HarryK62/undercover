// Every page needs a signed-in handler, so each test starts signed in as Dana.
import type { Page } from "@playwright/test";
import { test as base } from "@playwright/test";
import { API_KEY } from "./agent";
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
  // The tests play the agent's side with this. The browser never has the key.
  request: async ({ playwright, baseURL }, use) => {
    const agent = await playwright.request.newContext({
      baseURL,
      extraHTTPHeaders: { "X-API-Key": API_KEY },
    });
    await use(agent);
    await agent.dispose();
  },
});
