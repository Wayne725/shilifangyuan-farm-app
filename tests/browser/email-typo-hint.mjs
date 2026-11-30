import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import test from 'node:test';

const { chromium } = createRequire(import.meta.url)('playwright');
const target = new URL(process.env.BROWSER_TEST_URL || 'http://127.0.0.1:4192');
if (!['localhost', '127.0.0.1'].includes(target.hostname) || target.pathname !== '/') throw new Error('Only isolated local checkout is allowed');
const base = target.origin;
const product = { id: 'typo-product', slug: 'typo-product', name: '隔離測試白米', unit: '包', description: '', category: 'processed',
  member_price: 120, nonmember_price: 120, stock_quantity: 50, is_active: true, daily_sales_enabled: true, can_ship: false, allowed_shipping_channels: [], tax_type: 'taxable' };
const event = { id: 'typo-meal', title: '隔離便當場次', location: '合作社', status: 'published', service_date: '2030-01-03', meal_period: 'lunch',
  ordering_starts_at: '2030-01-02T00:00:00+08:00', ordering_ends_at: '2030-01-03T00:00:00+08:00',
  pickup_starts_at: '2030-01-03T11:00:00+08:00', pickup_ends_at: '2030-01-03T13:30:00+08:00',
  offerings: [{ id: 'typo-dish', meal_id: 'typo-dish', meal_name: '隔離便當', price: 120, description: '', capacity: 50, available_quantity: 50, reserved_quantity: 0, paid_quantity: 0, is_active: true, position: 0, option_groups: [] }] };

for (const width of [1440, 390]) for (const channel of ['regular', 'meal']) {
  test(`${width}px ${channel === 'meal' ? '便當' : '一般'}結帳 Email 網域打錯時提醒，一鍵改正後送出正確信箱`, async (t) => {
    const browser = await chromium.launch({ headless: true, executablePath: process.env.BROWSER_EXECUTABLE });
    t.after(() => browser.close());
    const context = await browser.newContext({ viewport: { width, height: 1000 }, timezoneId: 'Asia/Taipei', serviceWorkers: 'block' });
    if (channel === 'regular') await context.addInitScript((item) => localStorage.setItem('slf_cart_v2:user:typo-buyer', JSON.stringify({ items: [{ product: item, quantity: 1 }] })), product);
    const writes = [], unknown = [], errors = [];
    const orderPath = channel === 'regular' ? '/v1/orders' : '/v1/meal-events/typo-meal/orders';
    await context.route('**/*', (route) => {
      const request = route.request(), url = new URL(request.url()), path = url.pathname;
      if (url.origin !== base) return route.abort();
      if (path === '/isolated-typo-payment') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: '<h1>隔離線上付款</h1>' });
      if (!path.startsWith('/v1/')) return request.method() === 'GET' ? route.continue() : route.abort();
      if (path === '/v1/auth/refresh') return route.fulfill({ json: { access_token: 'isolated', user: { id: 'typo-buyer', display_name: 'LINE顧客', email: null,
        notification_email: channel === 'regular' ? 'buyer01@gmail.con' : null, membership_type: 'member', user_role: 'customer' } } });
      if (request.method() === 'GET') {
        if (path === '/v1/meal-checkout/contact') return route.fulfill({ json: { phone: '0912345678' } });
        if (path === '/v1/meal-announcements') return route.fulfill({ json: [] });
        if (path === '/v1/platform') return route.fulfill({ json: { orders_open: true } });
        if (path === `/v1/products/${product.id}`) return route.fulfill({ json: product });
        if (path === '/v1/orders') return route.fulfill({ json: [] });
        if (path === '/v1/pickup-locations') return route.fulfill({ json: [{ id: 'pickup', name: '合作社', address: '測試取貨點', is_active: true }] });
        if (path === '/v1/meal-events/typo-meal') return route.fulfill({ json: event });
        if (path === '/v1/orders/typo-order' || path === '/v1/meal-orders/typo-order') return route.fulfill({ status: 404, json: { detail: 'not needed' } });
      }
      if (path.endsWith('/quote')) return route.fulfill({ json: { amount_total: 120, membership_type: 'nonmember', quantity: 1, unit_price: 120, product_subtotal: 120, shipping_fee: 0,
        items: [{ product_id: product.id, product_name: product.name, offering_id: 'typo-dish', meal_name: '隔離便當', quantity: 1, base_price: 120, option_price: 0, unit_price: 120, subtotal: 120, selections: [], tax_type: 'taxable' }],
        pickup: { location: '合作社', starts_at: event.pickup_starts_at, ends_at: event.pickup_ends_at } } });
      if (request.method() === 'POST' && path === orderPath) {
        writes.push({ path, body: request.postDataJSON() });
        return route.fulfill({ status: 201, json: { id: 'typo-order', order_number: 'SLF-TYPO-ISOLATED', payment_status: 'pending', amount_total: 120 } });
      }
      if (request.method() === 'POST' && path === '/v1/orders/typo-order/payment-attempts') {
        writes.push({ path });
        return route.fulfill({ status: 201, json: { id: 'isolated-attempt', status: 'pending', payment_url: `${base}/isolated-typo-payment` } });
      }
      unknown.push(`${request.method()} ${path}`);
      return route.fulfill({ status: 404, json: { detail: 'Undefined local route' } });
    });
    const page = await context.newPage();
    page.setDefaultTimeout(6000);
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.install({ time: new Date('2030-01-02T01:00:00Z') });
    await page.goto(`${base}${channel === 'regular' ? '/checkout' : '/meals/typo-meal?pickup_at=2030-01-03T11%3A30'}`);
    if (channel === 'meal') await page.getByRole('button', { name: '增加隔離便當', exact: true }).click();
    const email = page.getByRole('textbox', { name: channel === 'meal' ? '聯絡 Email' : '發票通知 Email', exact: true });
    const typed = channel === 'meal' ? 'amy.lin@gmial.com' : 'buyer01@gmail.con';
    const fixed = channel === 'meal' ? 'amy.lin@gmail.com' : 'buyer01@gmail.com';
    if (channel === 'meal') {
      await email.fill(typed);
      if (width === 1440) await email.blur();
    }
    else await page.waitForFunction((value) => document.querySelector('input[type=email]')?.value === value, typed);
    const hint = page.locator('.email-typo-hint').filter({ hasText: fixed }).first();
    await hint.waitFor();
    assert.match(await hint.innerText(), /Email 可能打錯了，是不是/);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    await hint.getByRole('button', { name: '改成這個', exact: true }).click();
    assert.equal(await email.inputValue(), fixed);
    if (channel === 'meal') await email.blur();
    await page.waitForFunction((value) => [...document.querySelectorAll('input[type=email]')].every(input => input.value === value), fixed);
    await page.locator('.email-typo-hint').first().waitFor({ state: 'detached' });
    await page.getByRole('button', { name: /^(前往線上付款|預訂並前往線上付款)$/ }).click();
    await page.waitForURL(`${base}/isolated-typo-payment`);
    assert.equal(writes[0].path, orderPath);
    assert.equal(writes[0].body.contact_email, fixed);
    assert.equal(writes[0].body.invoice_buyer_email, fixed);
    assert.deepEqual(unknown, []);
    assert.deepEqual(errors, []);
  });
}
