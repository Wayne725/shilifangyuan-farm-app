import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import test from 'node:test';

const { chromium } = createRequire(import.meta.url)('playwright');
const target = new URL(process.env.BROWSER_TEST_URL || 'http://127.0.0.1:4192');
if (!['localhost', '127.0.0.1'].includes(target.hostname) || target.pathname !== '/') throw new Error('Only isolated local checkout is allowed');
const base = target.origin;
const meal = (id, number, payment) => ({ id, order_number: number, order_kind: 'regular', sales_channel: 'meal_preorder', fulfillment_method: 'event_pickup',
  membership_type_snapshot: 'nonmember', amount_total: 100, tax_amount: 0, payment_status: payment, payment_method: 'online', invoice_status: 'not_eligible',
  fulfillment_status: 'pending_confirmation', available_actions: [], created_at: '2030-01-02T01:00:00Z', meal_event_id: 'event', meal_event_title: '午餐場次',
  venue_name: '合作社', pickup_start: '2030-01-03T03:00:00Z', pickup_end: '2030-01-03T05:00:00Z', pickup_at: '2030-01-03T04:00:00Z',
  items: [{ offering_id: 'dish', order_item_id: `item-${id}`, meal_id: 'dish', meal_name: '蔬食便當', quantity: 1, base_price: 100, option_price: 0, unit_price: 100, subtotal: 100, tax_type: 'tax_exempt', selections: [] }] });
const orders = [meal('waiting', 'PM20300102A1B2C3D4', 'pending'), meal('paid', 'M2030010201', 'paid')];

for (const width of [1440, 390]) {
  test(`${width}px 線上付款前只顯示「付款後產生編號」，付款後顯示正式訂單編號`, async (t) => {
    const browser = await chromium.launch({ headless: true, executablePath: process.env.BROWSER_EXECUTABLE });
    t.after(() => browser.close());
    const context = await browser.newContext({ viewport: { width, height: 1000 }, timezoneId: 'Asia/Taipei', serviceWorkers: 'block' });
    const unknown = [], errors = [];
    await context.route('**/*', (route) => {
      const request = route.request(), url = new URL(request.url()), path = url.pathname;
      if (url.origin !== base) return route.abort();
      if (!path.startsWith('/v1/')) return request.method() === 'GET' ? route.continue() : route.abort();
      if (path === '/v1/auth/refresh') return route.fulfill({ json: { access_token: 'isolated', user: { id: 'buyer', display_name: '隔離買家', email: 'buyer@example.com', membership_type: 'nonmember', user_role: 'customer' } } });
      if (path === '/v1/platform') return route.fulfill({ json: { orders_open: true } });
      if (path === '/v1/orders') return route.fulfill({ json: [] });
      if (path === '/v1/meal-orders') return route.fulfill({ json: orders });
      const detail = /^\/v1\/meal-orders\/(waiting|paid)$/.exec(path);
      if (detail) return route.fulfill({ json: orders.find((order) => order.id === detail[1]) });
      unknown.push(`${request.method()} ${path}`);
      return route.fulfill({ status: 404, json: { detail: 'Undefined isolated route' } });
    });
    const page = await context.newPage();
    page.setDefaultTimeout(6000);
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(`${base}/meal-orders?order_id=waiting`);
    const head = page.locator('.order-detail-head .order-number');
    await head.filter({ hasText: '訂單編號：付款後產生編號' }).waitFor();
    const index = page.getByLabel('選擇便當訂單', { exact: true });
    await index.getByText('訂單編號：付款後產生編號', { exact: true }).waitFor();
    await index.getByText('訂單編號：M2030010201', { exact: true }).waitFor();
    assert.equal(await page.getByText(/PM20300102A1B2C3D4/).count(), 0, '暫時編號不顯示給客人');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
    assert.deepEqual(unknown, []);
    assert.deepEqual(errors, []);
  });
}
