import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import test from 'node:test';

const { chromium } = createRequire(import.meta.url)('playwright');
const target = new URL(process.env.BROWSER_TEST_URL || 'http://127.0.0.1:4189');
if (!['localhost', '127.0.0.1'].includes(target.hostname) || target.pathname !== '/' || target.username || target.password) throw new Error('Use an isolated local origin');
const base = target.origin;

async function fixture(t, width) {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.BROWSER_EXECUTABLE });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width, height: 900 }, timezoneId: 'Asia/Taipei', serviceWorkers: 'block', reducedMotion: 'reduce' });
  const state = { orderQueries: [], mealQueries: [], errors: [], unknown: [], writes: [] };
  await context.route('**/*', async (route) => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname;
    if (url.origin !== base) return route.abort();
    if (!path.startsWith('/v1/')) return req.method() === 'GET' ? route.continue() : route.abort();
    if (path === '/v1/auth/refresh') return route.fulfill({ json: { access_token: 'isolated', user: { id: 'admin', user_role: 'admin', display_name: '測試管理員', email: 'admin@example.com' } } });
    if (req.method() !== 'GET') { state.writes.push(`${req.method()} ${path}`); return route.fulfill({ status: 405, json: { detail: 'read only' } }); }
    if (path === '/v1/platform') return route.fulfill({ json: { orders_open: true, closed_message: '', sales_scope: 'all' } });
    if (path === '/v1/admin/platform') return route.fulfill({ json: { orders_open: true, closed_message: '', printer_brand: '', printer_model: '', printer_connection: 'unknown', kitchen_sound: false, invoice_provider: 'fanyu' } });
    if (path === '/v1/admin/printers/status') return route.fulfill({ json: { enabled: false, dry_run: true, status: 'disabled', error: null } });
    if (path === '/v1/admin/printers/jobs') return route.fulfill({ json: { items: [], total: 0 } });
    if (path === '/v1/pickup-locations') return route.fulfill({ json: [] });
    if (['/v1/products', '/v1/group-campaigns', '/v1/meal-events', '/v1/admin/meals', '/v1/admin/meal-events'].includes(path)) return route.fulfill({ json: [] });
    if (path === '/v1/admin/meal-calendar') return route.fulfill({ json: { service_date: '2030-01-03', is_workday: true, previous_workday: '2030-01-02', next_workday: '2030-01-04', ordering_starts_at: '2030-01-01T16:00:00Z', ordering_ends_at: '2030-01-02T12:00:00Z' } });
    if (path === '/v1/admin/meal-operations-summary') return route.fulfill({ json: { today: '2030-01-02', pending_cancellation: 0, refund_attention: 0, invoice_attention: 0, today_pickup: 0 } });
    if (path === '/v1/admin/meal-cancellation-summary') return route.fulfill({ json: { requests: 0, orders: 0, pending: 0, approved: 0, rejected: 0, pending_amount: 0, approved_amount: 0, refund_pending: 0, refunded: 0, refund_failed: 0 } });
    if (path === '/v1/admin/meal-orders') { state.mealQueries.push(Object.fromEntries(url.searchParams)); return route.fulfill({ json: { items: [], total: 0, limit: 20, offset: 0 } }); }
    if (path === '/v1/admin/order-search') { state.orderQueries.push(Object.fromEntries(url.searchParams)); return route.fulfill({ json: { items: [], total: 0, limit: 12, offset: 0 } }); }
    state.unknown.push(`${req.method()} ${path}`);
    return route.fulfill({ status: 404, json: { detail: 'Undefined isolated route' } });
  });
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on('pageerror', (error) => state.errors.push(error.message));
  await page.clock.install({ time: new Date('2030-01-02T09:00:00+08:00') });
  return { page, state };
}

async function until(check) {
  for (let attempt = 0; attempt < 100 && !check(); attempt += 1) await new Promise((resolve) => setTimeout(resolve, 50));
  assert.equal(check(), true);
}

for (const width of [1440, 390]) {
  test(`${width}px 訂單營運與便當管理用七日卡與期間按鈕快速查日期，指定日期範圍仍可用`, async (t) => {
    const { page, state } = await fixture(t, width);
    await page.goto(`${base}/admin?section=orders`);
    const periods = page.getByRole('group', { name: '下單日期快速選擇', exact: true });
    await periods.getByRole('button', { name: '今天', exact: true }).waitFor();
    assert.deepEqual(await periods.getByRole('button').allTextContents(), ['今天', '近 7 天', '本月', '全部']);
    assert.equal(await periods.getByRole('button', { name: '全部', exact: true }).getAttribute('aria-pressed'), 'true');
    await periods.getByRole('button', { name: '近 7 天', exact: true }).click();
    await until(() => state.orderQueries.at(-1)?.starts_on === '2029-12-27');
    assert.equal(state.orderQueries.at(-1).ends_on, '2030-01-02');
    assert.equal(state.orderQueries.at(-1).date_basis, 'ordered');
    assert.equal(await page.getByLabel('開始日期', { exact: true }).inputValue(), '2029-12-27');
    assert.equal(await periods.getByRole('button', { name: '近 7 天', exact: true }).getAttribute('aria-pressed'), 'true');

    await page.getByRole('group', { name: '訂單分類', exact: true }).getByRole('button', { name: '便當訂單', exact: true }).click();
    const cards = page.getByRole('group', { name: '取餐日期快速選擇', exact: true });
    await cards.getByRole('button', { name: /，明天$/ }).click();
    await until(() => state.orderQueries.at(-1)?.starts_on === '2030-01-03');
    assert.equal(state.orderQueries.at(-1).ends_on, '2030-01-03');
    assert.equal(state.orderQueries.at(-1).date_basis, 'pickup');
    assert.equal(state.orderQueries.at(-1).order_category, 'meal');
    assert.equal(await page.getByLabel('日期類型', { exact: true }).inputValue(), 'pickup');
    assert.equal(await cards.getByRole('button').count(), 8);
    assert.equal(await page.getByRole('group', { name: '下單日期快速選擇', exact: true }).count(), 0);

    await page.getByLabel('開始日期', { exact: true }).fill('2029-11-01');
    await page.getByLabel('結束日期', { exact: true }).fill('2029-11-30');
    await page.getByRole('button', { name: '搜尋', exact: true }).click();
    await until(() => state.orderQueries.at(-1)?.starts_on === '2029-11-01');
    assert.equal(state.orderQueries.at(-1).ends_on, '2029-11-30');
    assert.equal(await cards.locator('button[aria-pressed="true"]').count(), 0, '指定範圍時不標示任何日期卡');
    await cards.getByRole('button', { name: '全部 日期', exact: true }).click();
    await until(() => state.orderQueries.at(-1)?.starts_on === undefined);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);

    await page.goto(`${base}/admin/meals`);
    const mealCards = page.getByRole('group', { name: '快速取餐日期', exact: true });
    await mealCards.getByRole('button', { name: /，今天$/ }).click();
    await until(() => state.mealQueries.at(-1)?.date_from === '2030-01-02');
    assert.equal(state.mealQueries.at(-1).date_to, '2030-01-02');
    assert.equal(await mealCards.getByRole('button', { name: /，今天$/ }).getAttribute('aria-pressed'), 'true');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unknown, []);
    assert.deepEqual(state.writes, []);
  });
}
