import { expect, test, type Page } from "@playwright/test";

async function clickMove(page: Page, from: string, to: string) {
  await page.locator(`[data-square="${from}"].sq`).click();
  await page.locator(`[data-square="${to}"].sq`).click();
}

test("play a game against Pip: moves, bot replies, hint, resign, review link", async ({ page }) => {
  await page.goto("/play");
  await expect(page.getByTestId("botpicker")).toBeVisible();
  await page.getByTestId("bot-pip").click();
  await page.getByTestId("start-game").click();
  await expect(page).toHaveURL(/\/play\/[a-z0-9]+$/);
  await expect(page.getByTestId("gameview")).toBeVisible();
  await expect(page.locator(".piece")).toHaveCount(32);

  const wasmErrors: string[] = [];
  page.on("pageerror", (err) => wasmErrors.push(err.message));
  await clickMove(page, "e2", "e4");
  // the bot answers within a couple of seconds; the move list then has two plies
  await expect(page.locator(".movelist-move")).toHaveCount(2, { timeout: 15_000 });
  // the browser engine evaluates the live position for the eval bar
  await expect(page.getByTestId("evalbar")).toHaveAttribute("title", /[+-]\d|M\d/, { timeout: 15_000 });
  await clickMove(page, "d2", "d4");
  await expect(page.locator(".movelist-move")).toHaveCount(4, { timeout: 15_000 });

  await page.getByTestId("hint-btn").click();
  await expect(page.getByTestId("hint")).toBeVisible();

  // navigation through the move list does not break the live game
  await page.keyboard.press("ArrowLeft");
  await expect(page.locator(".chip-warn", { hasText: "viewing move" })).toBeVisible();
  await page.keyboard.press("ArrowDown");

  page.once("dialog", (d) => d.accept());
  await page.getByTestId("resign-btn").click();
  await expect(page.getByTestId("result")).toContainText("Pip won");
  await expect(page.getByTestId("review-btn")).toBeVisible();
  await page.screenshot({ path: "test-results/play-finished.png", fullPage: true });
  expect(wasmErrors, "no uncaught errors from the engine worker").toEqual([]);
});

test("the Ladder: empty for a new guest, a game against Mei rates it, a hint cannot erase a loss, coach mode is unrated", async ({ page }) => {
  await page.goto("/ladder");
  await expect(page.getByText("Finish a game against a rated bot to get a Ladder rating.")).toBeVisible();
  await expect(page.getByTestId("ladder-rungs").locator("li").first()).toBeVisible();
  await expect(page.getByTestId("ladder-rival")).toBeVisible();

  await page.goto("/play?bot=mei");
  await page.getByTestId("start-game").click();
  await expect(page.getByTestId("gameview")).toBeVisible();
  page.on("dialog", (d) => d.accept());
  await page.getByTestId("resign-btn").click();
  await expect(page.getByTestId("ladder-result")).toContainText("Ladder rating");

  await page.goto("/play?bot=mei");
  await page.getByTestId("start-game").click();
  await expect(page.getByTestId("gameview")).toBeVisible();
  await page.getByTestId("hint-btn").click();
  await expect(page.getByTestId("hint")).toBeVisible();
  await page.getByTestId("resign-btn").click();
  await expect(page.getByTestId("ladder-result")).toContainText("Ladder rating");

  await page.goto("/play?bot=mei");
  await page.getByText("Coach mode:").click();
  await expect(page.getByTestId("bot-rated")).toHaveText("Unrated in coach mode");
  await page.getByTestId("start-game").click();
  await expect(page.getByTestId("gameview")).toBeVisible();
  await page.getByTestId("resign-btn").click();
  await expect(page.getByTestId("ladder-result")).toHaveText("Unrated: coach mode");

  await page.goto("/ladder");
  await expect(page.getByTestId("ladder-rating")).toContainText("Ladder rating");
  await expect(page.getByTestId("ladder-season")).toContainText("2 rated games");
});

test("takeback undoes the player's move and the bot's reply", async ({ page }) => {
  await page.goto("/play");
  await page.getByTestId("bot-luna").click();
  await page.getByTestId("start-game").click();
  await expect(page.getByTestId("gameview")).toBeVisible();
  await clickMove(page, "g1", "f3");
  await expect(page.locator(".movelist-move")).toHaveCount(2, { timeout: 15_000 });
  await page.getByTestId("takeback-btn").click();
  await expect(page.locator(".movelist-move")).toHaveCount(0, { timeout: 10_000 });
  await expect(page.locator(".piece")).toHaveCount(32);
});

test("a game from a position: castling onto the rook, move numbers, list navigation", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  const fen = "r3k2r/pppq1ppp/2npbn2/2b1p3/2B1P3/2NPBN2/PPPQ1PPP/R3K2R w KQkq - 0 8";
  const res = await page.request.post("/api/play/games", { data: { bot_id: "pip", player_color: "white", fen } });
  const game = await res.json();
  await page.goto(`/play/${game.id}`);
  await expect(page.getByTestId("gameview")).toBeVisible();
  await expect(page.getByTestId("takeback-btn")).toBeDisabled();
  await clickMove(page, "e1", "h1");
  await expect(page.locator(".movelist-move")).toHaveCount(2, { timeout: 15_000 });
  await expect(page.locator(".movelist-move").first()).toHaveText("O-O");
  await expect(page.locator(".movelist-num").first()).toHaveText("8.");
  await page.locator(".movelist-move").first().click();
  await expect(page.locator(".chip-warn", { hasText: "viewing move 1" })).toBeVisible();
  await expect(page.locator(".piece")).toHaveCount(32);
  expect(errors).toEqual([]);
});
