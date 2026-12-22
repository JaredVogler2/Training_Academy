import { expect, screenFit, test, worldSettled, type Page } from './fixtures';

/**
 * The game opened from a family's own home screen, and the way back to it.
 *
 * The home screen here is a page the test answers for itself, at an address that does not exist. Going to it is
 * the one time the game leaves its own site, and only ever because a child tapped the house, or because nobody has
 * been there for a while.
 */

const HOUSE = 'https://home.example/wall';
const TRIP = '0b6f3c1e-9d52-4f0e-8a51-3f0c2d1b7a90';
const ARRIVING = `/#${new URLSearchParams({ back: HOUSE, trip: TRIP }).toString()}`;

/** A home screen that says what it was opened with. */
async function aHomeScreen(page: Page, guard: { allow(pattern: RegExp): void }): Promise<void> {
  guard.allow(/home\.example/);
  await page.route('https://home.example/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<title>Home</title><h1>Our house</h1>' }),
  );
}

test.describe('opened from the family’s home screen', () => {
  test('asks who is playing, shows the house, and goes back to it @layout', async ({
    page,
    press,
    guard,
  }) => {
    await aHomeScreen(page, guard);
    // Somebody has played in this tab already (the fixtures' ordinary visit): it asks again all the same.
    await page.goto(ARRIVING);
    await expect(page.getByTestId('front-door')).toBeVisible();
    expect(new URL(page.url()).hash, 'nothing is left standing in the address').toBe('');

    const house = page.getByRole('button', { name: 'Back to our house' });
    await expect(house).toBeInViewport({ ratio: 1 });
    const box = await house.boundingBox();
    expect(Math.min(box?.width ?? 0, box?.height ?? 0)).toBeGreaterThanOrEqual(48);
    expect((await screenFit(page)).sideways).toEqual([]);

    // It is on a world's page too, and still there after a refresh.
    await page.goto('/world/robot-ridge');
    await worldSettled(page);
    await page.reload();
    await worldSettled(page);
    await expect(house).toBeInViewport({ ratio: 1 });
    expect((await screenFit(page)).sideways).toEqual([]);

    await press(house);
    await expect(page.getByRole('heading', { name: 'Our house' })).toBeVisible();
    const back = new URL(page.url());
    expect(back.origin + back.pathname).toBe(HOUSE);
    expect(Object.fromEntries(new URLSearchParams(back.hash.slice(1)))).toEqual({ trip: TRIP });
    expect(back.search).toBe('');
  });

  test('goes back by itself when nobody has touched it for five minutes', async ({
    page,
    press,
    guard,
  }) => {
    await aHomeScreen(page, guard);
    await page.clock.install();
    await page.goto(ARRIVING);
    await expect(page.getByTestId('front-door')).toBeVisible();
    await page.clock.runFor(4 * 60_000);
    // A touch, on nothing in particular: somebody is here.
    await press(page.getByRole('heading', { name: 'Choose your picture' }));
    await page.clock.runFor(4 * 60_000);
    await expect(page.getByTestId('front-door')).toBeVisible();
    await page.clock.runFor(70_000);
    await expect(page.getByRole('heading', { name: 'Our house' })).toBeVisible();
  });
});

test('opened any other way there is no house, and it stays where it is', async ({ page }) => {
  await page.clock.install();
  await page.goto('/world/robot-ridge');
  await worldSettled(page);
  await expect(page.getByTestId('to-house')).toHaveCount(0);
  await page.clock.runFor(12 * 60_000);
  await expect(page).toHaveURL(/\/world\/robot-ridge$/);

  // Nor for an address that is not one to send a child to.
  await page.goto(
    `/#${new URLSearchParams({ back: 'http://elsewhere.example/', trip: TRIP }).toString()}`,
  );
  await expect(page.getByRole('navigation', { name: 'Worlds' })).toBeVisible();
  await expect(page.getByTestId('to-house')).toHaveCount(0);
});
