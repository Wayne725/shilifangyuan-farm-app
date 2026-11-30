import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import test from 'node:test';

const { chromium } = createRequire(import.meta.url)('playwright');
const target = new URL(process.env.BROWSER_TEST_URL || 'http://127.0.0.1:4189');
if (!['localhost', '127.0.0.1'].includes(target.hostname) || target.pathname !== '/' || target.username || target.password) throw new Error('Use an isolated local origin');
const base = target.origin;
const date = '2030-01-03';
const business = { meal_booking_type: 'business', payment_method: 'cash_on_pickup', invoice_buyer_tax_id: '12345678', invoice_buyer_name: '隔離公司' };
function meal(id, payment, extra = {}) {
  return { id, order_number: `TONE-${id}`, sales_channel: 'meal_preorder', fulfillment_method: 'event_pickup', meal_booking_type: 'standard',
    meal_event_id: 'event', meal_event_title: '每日供餐', venue_name: '合作社', pickup_start: `${date}T11:00:00+08:00`,
    pickup_end: `${date}T13:30:00+08:00`, pickup_at: `${date}T11:30:00+08:00`, fulfillment_status: 'pending', payment_status: payment,
    payment_method: 'online', invoice_status: 'not_eligible', amount_total: 120, tax_amount: 0, member_tax_exempt_snapshot: false,
    fulfillment: { pickup_at: `${date}T11:30:00+08:00` }, created_at: '2030-01-02T01:00:00Z', available_actions: [],
    items: [{ offering_id: 'dish', meal_id: 'dish', meal_name: '蔬食便當', product_name: '蔬食便當', quantity: 1, unit_price: 120, subtotal: 120, unit_label: '份', tax_type: 'tax_exempt', selections: [] }],
    ...extra };
}
const meals = [meal('UNPAID', 'pending', business), meal('PAID', 'paid', business), meal('PERSONAL', 'paid')];
const waiting = meal('WAITING', 'pending');
const unpaidStandard = (order) => order.meal_booking_type !== 'business' && ['pending', 'failed', 'expired'].includes(order.payment_status);
const hiddenNote = '線上付款未完成的一般便當訂單不會列出；輸入訂單編號、姓名或 Email 搜尋，或付款狀態選「待付款／未支付」就能查到。';
const retail = { ...meal('RETAIL', 'paid'), sales_channel: 'regular', fulfillment_method: 'cooperative_pickup', fulfillment_status: 'pending_confirmation', meal_event_title: undefined, fulfillment: undefined };
const expected = {
  'TONE-UNPAID': ['business', '會餐未付款'],
  'TONE-PAID': ['business-paid', '會餐已付款'],
  'TONE-PERSONAL': [undefined, undefined],
};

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
    if (path === '/v1/admin/meal-events') return route.fulfill({ json: [] });
    if (['/v1/products', '/v1/group-campaigns', '/v1/meal-events', '/v1/admin/meals'].includes(path)) return route.fulfill({ json: [] });
    if (path === '/v1/admin/meal-calendar') return route.fulfill({ json: { service_date: date, is_workday: true, previous_workday: '2030-01-02', next_workday: '2030-01-04', ordering_starts_at: '2030-01-01T16:00:00Z', ordering_ends_at: '2030-01-02T12:00:00Z' } });
    if (path === '/v1/admin/meal-operations-summary') return route.fulfill({ json: { today: '2030-01-02', pending_cancellation: 0, refund_attention: 0, invoice_attention: 0, today_pickup: 0 } });
    if (path === '/v1/admin/meal-cancellation-summary') return route.fulfill({ json: { requests: 0, orders: 0, pending: 0, approved: 0, rejected: 0, pending_amount: 0, approved_amount: 0, refund_pending: 0, refunded: 0, refund_failed: 0 } });
    if (path === '/v1/admin/meal-orders') {
      const query = Object.fromEntries(url.searchParams);
      state.mealQueries.push(query);
      const rows = [...meals, waiting].filter((order) => (query.hide_unpaid_standard !== 'true' || !unpaidStandard(order)) && (!query.search || order.order_number.includes(query.search)));
      return route.fulfill({ json: { items: rows.map((order) => ({ order, customer_name: '隔離客人', customer_email: 'buyer@example.com', meal_period: 'lunch' })), total: rows.length, limit: 20, offset: 0 } });
    }
    if (path === '/v1/admin/order-search') {
      const query = Object.fromEntries(url.searchParams);
      state.orderQueries.push(query);
      const allMeals = [...meals, waiting];
      const rows = (query.order_category === 'business_meal' ? allMeals.filter((order) => order.meal_booking_type === 'business')
        : query.order_category === 'meal' ? allMeals : query.order_category === 'daily' ? [retail] : [...allMeals, retail])
        .filter((order) => query.hide_unpaid_standard_meals !== 'true' || !unpaidStandard(order));
      return route.fulfill({ json: { items: rows, total: rows.length, limit: 12, offset: 0 } });
    }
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

async function tones(page, cards) {
  return page.locator(cards).evaluateAll((articles) => Object.fromEntries(articles.map((article) => {
    const number = [...article.querySelectorAll('strong, h3')].map((node) => node.textContent.trim()).find((text) => text.startsWith('TONE-'));
    const tag = article.querySelector('.order-tone-tag');
    const style = getComputedStyle(article);
    return [number, { tone: [...article.classList].find((name) => name.startsWith('order-tone-')), tag: tag?.textContent, border: style.borderLeftWidth === '0px' ? 'none' : style.borderLeftColor, tagBackground: tag ? getComputedStyle(tag).backgroundColor : null }];
  })));
}

for (const width of [1440, 390]) {
  test(`${width}px 訂單分類改按鈕含會餐，會餐在訂單營運和便當管理用同一套顏色、一般訂單維持原樣，沒付款的一般便當預設隱藏`, async (t) => {
    const { page, state } = await fixture(t, width);
    await page.goto(`${base}/admin?section=orders`);
    const categories = page.getByRole('group', { name: '訂單分類', exact: true });
    await categories.getByRole('button', { name: '會餐', exact: true }).waitFor();
    assert.deepEqual(await categories.getByRole('button').allTextContents(), ['全部訂單', '日常選品', '共同購買', '便當訂單', '會餐']);
    assert.equal(await page.getByRole('combobox', { name: '訂單分類', exact: true }).count(), 0);
    await page.locator('.operation-title strong').getByText('TONE-RETAIL', { exact: true }).waitFor();
    await page.getByRole('list', { name: '訂單顏色說明', exact: true }).waitFor();
    assert.equal(state.orderQueries.at(-1).hide_unpaid_standard_meals, 'true');
    await page.getByText(hiddenNote, { exact: true }).waitFor();
    assert.equal(await page.locator('.operation-title strong').getByText('TONE-WAITING', { exact: true }).count(), 0);
    assert.deepEqual(await page.getByRole('list', { name: '訂單顏色說明', exact: true }).getByRole('listitem').allTextContents(), ['會餐（未付款）', '會餐已付款']);
    const operations = await tones(page, '.operations-list > article');
    for (const [number, [tone, label]] of Object.entries(expected)) {
      assert.equal(operations[number].tone, tone && `order-tone-${tone}`, number);
      assert.equal(operations[number].tag, label, number);
    }
    assert.notEqual(operations['TONE-UNPAID'].border, operations['TONE-PAID'].border);
    assert.equal(operations['TONE-PERSONAL'].border, 'none', '一般訂單維持原樣');
    assert.equal(operations['TONE-RETAIL'].border, 'none', '日常選品維持原樣');
    assert.equal(operations['TONE-RETAIL'].tag, undefined);

    await categories.getByRole('button', { name: '會餐', exact: true }).click();
    await page.waitForFunction(() => [...document.querySelectorAll('.operation-title strong')].map((node) => node.textContent).join() === 'TONE-UNPAID,TONE-PAID');
    assert.equal(state.orderQueries.at(-1).order_category, 'business_meal');
    assert.equal(await categories.getByRole('button', { name: '會餐', exact: true }).getAttribute('aria-pressed'), 'true');
    assert.deepEqual(await page.locator('.operation-title strong').allTextContents(), ['TONE-UNPAID', 'TONE-PAID']);
    await page.getByLabel('搜尋訂單', { exact: true }).fill('TONE');
    await page.getByRole('button', { name: '搜尋', exact: true }).click();
    await until(() => state.orderQueries.at(-1)?.q === 'TONE');
    assert.equal(state.orderQueries.at(-1).order_category, 'business_meal');
    assert.equal(state.orderQueries.at(-1).hide_unpaid_standard_meals, undefined, '搜尋時不隱藏');
    await categories.getByRole('button', { name: '便當訂單', exact: true }).click();
    const waitingCard = page.locator('.operations-list > article').filter({ hasText: 'TONE-WAITING' });
    await waitingCard.waitFor();
    assert.equal(await waitingCard.evaluate((article) => article.className), '');
    assert.equal(await page.getByText(hiddenNote, { exact: true }).count(), 0);
    await page.getByRole('button', { name: '清除查詢', exact: true }).click();
    await waitingCard.waitFor({ state: 'detached' });
    assert.equal(state.orderQueries.at(-1).hide_unpaid_standard_meals, 'true');
    await page.getByRole('combobox', { name: '付款狀態', exact: true }).selectOption('pending');
    await waitingCard.waitFor();
    assert.equal(state.orderQueries.at(-1).payment_status, 'pending');
    assert.equal(state.orderQueries.at(-1).hide_unpaid_standard_meals, undefined, '選待付款時不隱藏');
    await page.getByRole('combobox', { name: '付款狀態', exact: true }).selectOption('');
    await categories.getByRole('button', { name: '日常選品', exact: true }).click();
    await page.locator('.operation-title strong').getByText('TONE-RETAIL', { exact: true }).waitFor();
    assert.equal(state.orderQueries.at(-1).order_category, 'daily');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);

    await page.goto(`${base}/admin/meals`);
    await page.locator('.meal-operation-order h3').getByText('TONE-PERSONAL', { exact: true }).waitFor();
    await page.getByRole('list', { name: '訂單顏色說明', exact: true }).waitFor();
    assert.equal(state.mealQueries.at(-1).hide_unpaid_standard, 'true');
    await page.getByText(hiddenNote, { exact: true }).waitFor();
    assert.equal(await page.locator('.meal-operation-order h3').getByText('TONE-WAITING', { exact: true }).count(), 0);
    const mealsPage = await tones(page, '.meal-operation-order');
    for (const [number, [tone, label]] of Object.entries(expected)) {
      assert.equal(mealsPage[number].tone, tone && `order-tone-${tone}`, number);
      assert.equal(mealsPage[number].tag, label, number);
      assert.equal(mealsPage[number].border, operations[number].border, `${number} 兩邊顏色相同`);
      assert.equal(mealsPage[number].tagBackground, operations[number].tagBackground, `${number} 標籤顏色相同`);
    }
    await page.getByLabel('訂單編號、姓名或 Email', { exact: true }).fill('TONE-WAITING');
    await page.getByRole('button', { name: '查詢訂單', exact: true }).click();
    await page.locator('.meal-operation-order h3').getByText('TONE-WAITING', { exact: true }).waitFor();
    assert.equal(state.mealQueries.at(-1).hide_unpaid_standard, undefined, '搜尋時不隱藏');
    assert.equal(state.mealQueries.at(-1).search, 'TONE-WAITING');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unknown, []);
    assert.deepEqual(state.writes, []);
  });
}
