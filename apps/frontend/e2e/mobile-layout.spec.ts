import { expect, test } from '@playwright/test';
import { selectCalendarDate } from './selectCalendarDate';

test('Today, Schedule and Subjects fit narrow mobile viewports', async ({ page }) => {
  for (const width of [320, 360, 375, 390, 430]) {
    await page.setViewportSize({ width, height: 780 });
    for (const route of ['/today', '/schedule', '/subjects', '/tasks', '/profile']) {
      await page.goto(route);
      await expect(page.locator('.view')).toBeVisible();
      await expect.poll(() => page.evaluate(() => {
        const overflow = [...document.querySelectorAll('.scroll, .view, .top, .nav')]
          .filter(el => el.scrollWidth > el.clientWidth + 1)
          .map(el => ({ element: el.className, width: el.clientWidth, content: el.scrollWidth }));
        if (document.documentElement.scrollWidth > innerWidth) {
          overflow.push({ element: 'document', width: innerWidth, content: document.documentElement.scrollWidth });
        }
        return overflow;
      }), { message: `Horizontal overflow at ${width}px on ${route}` }).toEqual([]);
    }
  }
});


// Outer scroll width alone misses overlapping child columns.
test('Lesson time and title never overlap at mobile widths', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const day = new Date();
  day.setUTCDate(day.getUTCDate() + 1);
  while (day.getUTCDay() === 0 || day.getUTCDay() === 6) day.setUTCDate(day.getUTCDate() + 1);
  const date = day.toISOString().slice(0, 10);
  await page.goto(`/today?date=${date}`);
  const rows = page.locator('.task.lrow');
  await expect(rows.first()).toBeVisible();
  for (const width of [320, 360, 390, 430]) {
    await page.setViewportSize({ width, height: 780 });
    await expect.poll(() => rows.evaluateAll(els => els.map(el => {
      const time = el.querySelector('.tm')!.getBoundingClientRect();
      const body = el.querySelector('.tb')!.getBoundingClientRect();
      return body.left - time.right >= 8 && body.width > 0;
    }))).not.toContain(false);
    expect(await rows.count()).toBeGreaterThan(0);
  }
});


test('Schedule sticky header covers the safe area while the timeline scrolls', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/schedule');
  const header = page.locator('.pinned');
  await expect(header).toBeVisible();
  const day = new Date();
  day.setUTCDate(day.getUTCDate() + 1);
  while (day.getUTCDay() === 0 || day.getUTCDay() === 6) day.setUTCDate(day.getUTCDate() + 1);
  await selectCalendarDate(page, day.toISOString().slice(0, 10));
  await expect(page.locator('.tline .ev').first()).toBeVisible();
  await page.evaluate(() => {
    document.documentElement.style.setProperty('--sg-safe-top', '24px');
    document.querySelector<HTMLElement>('.tline')!.style.minHeight = '1800px';
  });
  await expect.poll(() => page.evaluate(() => {
    const header = document.querySelector<HTMLElement>('.pinned')!;
    const scroll = document.querySelector<HTMLElement>('.scroll')!;
    scroll.scrollTop = 500;
    return {
      scrolled: scroll.scrollTop >= 400,
      aligned: Math.abs(header.getBoundingClientRect().top - scroll.getBoundingClientRect().top) < 2,
    };
  })).toEqual({ scrolled: true, aligned: true });
});


test('Simultaneous timetable cards remain separate on narrow screens', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/schedule?scenario=schedule-overlap');
  const day = new Date();
  day.setUTCDate(day.getUTCDate() + 1);
  while (day.getUTCDay() === 0 || day.getUTCDay() === 6) day.setUTCDate(day.getUTCDate() + 1);
  await selectCalendarDate(page, day.toISOString().slice(0, 10));
  const cards = page.locator('.tline .ev');
  await expect(cards).toHaveCount(5);
  for (const width of [320, 360, 390, 430]) {
    await page.setViewportSize({ width, height: 780 });
    await expect.poll(() => cards.evaluateAll(els => {
      const boxes = els.map(el => el.getBoundingClientRect()).sort((a, b) => a.top - b.top);
      return boxes.slice(1).every((box, i) => box.top >= boxes[i]!.bottom + 2);
    })).toBe(true);
    await expect(cards.filter({ hasText: 'Культура личности и общества' })).toHaveCount(1);
  }
});
