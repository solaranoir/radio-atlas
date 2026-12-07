import { expect, test } from "@playwright/test";
import { mockForecasts } from "./helpers/mockAi";

test("forecasts: overview, detail, keyboard and URL", async ({ page }) => {
    const requests = await mockForecasts(page);
    await page.goto("/#/forecasts");

    const grid = page.getByRole("grid");
    await expect(grid.getByRole("rowheader")).toHaveText(["160m FT8", "20m FT8", "17m FT8", "15m FT8", "12m FT8", "10m FT8"]);
    await expect(grid.getByText(/No forecast: No reports for 160m/)).toBeVisible();
    await expect(page.getByRole("heading", { level: 2, name: "20m FT8" })).toBeVisible();
    const detail = page.locator(".forecast-detail");
    await detail.getByRole("img", { name: /expected reports/ }).hover({ position: { x: 300, y: 100 } });

    await grid.getByRole("button", { name: "10m FT8" }).click();
    await expect(page.getByRole("heading", { level: 2, name: "10m FT8" })).toBeVisible();

    await grid.locator("[data-cell]").first().focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("status").filter({ hasText: "chance of opening" })).toBeVisible();

    await page.getByRole("button", { name: "48h" }).click();
    await expect(page).toHaveURL(/#\/forecasts\?horizon=48$/);
    await expect.poll(() => requests.at(-1)?.searchParams.get("horizon_hours")).toBe("48");

    await page.goBack();
    await expect(page).toHaveURL(/#\/forecasts$/);

    await page.setViewportSize({ width: 390, height: 844 });
});
