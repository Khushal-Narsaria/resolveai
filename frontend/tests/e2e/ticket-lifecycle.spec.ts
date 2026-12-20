import { expect, test, type Browser, type Page } from "@playwright/test";

// The acceptance flow from the blueprint, against a live seeded stack (scripts/seed_demo.py, API, worker, beat, web).
// Demo accounts are synthetic; the password is SEED_PASSWORD, as in the seed script.
const PASSWORD = process.env.SEED_PASSWORD ?? "ResolveAI-demo-2026";
const CUSTOMER = "customer@resolveai.demo";
const AGENT = "agent.cards1@resolveai.demo";
const ADMIN = "admin@resolveai.demo";

async function signIn(browser: Browser, email: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  return page;
}

test("customer opens a ticket, agent resolves it with a recommended article, customer rates it, admin sees it", async ({ browser }) => {
  const subject = `E2E card not delivered ${Date.now()}`;

  // Customer: public article search, then a new ticket.
  const customer = await signIn(browser, CUSTOMER);
  await customer.getByLabel("Search help articles").fill("my new card has not arrived");
  await customer.getByRole("button", { name: "Search", exact: true }).click();
  await expect(customer.getByText(/KB-10\d v\d/).first()).toBeVisible();

  await customer.getByLabel("Subject").fill(subject);
  await customer.getByLabel("What happened?").fill("I ordered a new card two weeks ago and it still has not arrived. Where is it?");
  await customer.getByRole("button", { name: "Submit ticket" }).click();
  await expect(customer.getByRole("heading", { name: new RegExp(subject) })).toBeVisible();
  const ticketId = customer.url().split("/").pop();

  // The worker analyses and routes the ticket; the customer's page updates live (no reload).
  await expect(customer.getByText("Open → Assigned")).toBeVisible({ timeout: 45_000 });

  // Agent: the ticket is in the cards queue with ranked, explainable recommendations.
  const agent = await signIn(browser, AGENT);
  await agent.goto(`/tickets/${ticketId}`);
  await expect(agent.getByRole("heading", { name: new RegExp(subject) })).toBeVisible();
  const first = agent.getByRole("listitem").filter({ hasText: /KB-\d+ v\d/ }).first();
  await expect(first).toBeVisible();
  await first.getByRole("button", { name: "Why?" }).click();
  await expect(agent.getByRole("dialog").getByText("Supporting passage")).toBeVisible();
  await agent.keyboard.press("Escape");
  await first.getByRole("button", { name: "Accept" }).click();
  await expect(first.getByText("Accepted")).toBeVisible();

  await agent.getByRole("button", { name: "Start work" }).click();
  await agent.getByRole("button", { name: "Confirm: Start work" }).click();
  await expect(agent.getByText("In progress", { exact: true }).first()).toBeVisible();

  await agent.getByLabel("Reply").fill("Your card is in the post. Please allow one more working day before we send a replacement.");
  await agent.getByRole("button", { name: "Send reply" }).click();
  await expect(agent.getByText("Please allow one more working day")).toBeVisible();

  await first.getByRole("button", { name: "Use in resolution" }).click();
  await agent.getByRole("button", { name: "Resolve", exact: true }).click();
  await agent.getByLabel("Resolution summary (visible to the customer)").fill("Explained delivery times and the replacement policy.");
  await agent.getByRole("button", { name: "Confirm: Resolve" }).click();
  await expect(agent.getByText("Resolved", { exact: true }).first()).toBeVisible();
  await expect(agent.getByRole("button", { name: "Reopen" })).toHaveCount(0);

  // Customer: sees the reply and resolution live, then rates the outcome.
  await expect(customer.getByText("Please allow one more working day")).toBeVisible();
  await expect(customer.getByText("Explained delivery times and the replacement policy.")).toBeVisible();
  await customer.getByRole("radio", { name: "5" }).check({ force: true });
  await customer.getByRole("button", { name: "Send feedback" }).click();
  await expect(customer.getByText("You rated this ticket")).toBeVisible();

  // Admin: the overview dashboard and the offline evaluation are available.
  const admin = await signIn(browser, ADMIN);
  await expect(admin.getByRole("heading", { name: "Support overview" })).toBeVisible();
  await admin.goto("/evaluation");
  await expect(admin.getByText("Ranking quality on the frozen held-out set", { exact: false })).toBeVisible();
});

test("customers cannot open staff pages", async ({ browser }) => {
  const customer = await signIn(browser, CUSTOMER);
  await customer.goto("/admin");
  await expect(customer).toHaveURL(/\/support/);
});
