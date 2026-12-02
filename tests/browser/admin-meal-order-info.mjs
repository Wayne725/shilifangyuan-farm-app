import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import test from 'node:test';

const { chromium, webkit } = createRequire(import.meta.url)('playwright');
const engine = process.env.BROWSER_ENGINE === 'webkit' ? webkit : chromium;
const target = new URL(process.env.BROWSER_TEST_URL || 'http://127.0.0.1:4191');
if (!['127.0.0.1', 'localhost'].includes(target.hostname)) throw new Error('Use isolated local fixtures only');
const base = target.origin;
const date = '2030-01-03';
const staple = (name, delta) => [{ group_name: '主食', option_name: name, price_delta: delta }];
const mealOrder = {
  id: 'meal-info', order_number: 'M2030010343', sales_channel: 'meal_preorder', fulfillment_method: 'event_pickup',
  meal_booking_type: 'business', payment_method: 'cash_on_pickup', payment_status: 'pending', invoice_status: 'not_eligible',
  fulfillment_status: 'pending_confirmation', invoice_handling: 'external', pickup_number: 43,
  meal_event_id: 'event', meal_event_title: '隔離午餐場次', venue_name: '隔離咖啡廳', pickup_address: '隔離館一樓',
  pickup_start: `${date}T11:30:00+08:00`, pickup_end: `${date}T13:00:00+08:00`, pickup_at: `${date}T12:00:00+08:00`,
  kitchen_note: '需要實體打統編的發票報帳', needs_utensils: true, amount_total: 410, tax_amount: 20,
  contact_phone: '0912345678', invoice_buyer_tax_id: '15989995', invoice_buyer_name: '隔離報帳單位',
  created_at: '2030-01-02T01:00:00Z', available_actions: [],
  items: [
    { order_item_id: 'a', offering_id: 'leg', meal_id: 'leg', meal_name: '能量腿', quantity: 1, base_price: 130, option_price: 0, unit_price: 130, subtotal: 130, tax_type: 'taxable', selections: staple('白飯', 0) },
    { order_item_id: 'b', offering_id: 'leg', meal_id: 'leg', meal_name: '能量腿', quantity: 1, base_price: 130, option_price: 10, unit_price: 140, subtotal: 140, tax_type: 'taxable', selections: staple('紫米飯', 10) },
    { order_item_id: 'c', offering_id: 'beef', meal_id: 'beef', meal_name: '逆襲牛', quantity: 1, base_price: 130, option_price: 10, unit_price: 140, subtotal: 140, tax_type: 'taxable', selections: staple('紫米飯', 10) },
  ],
};
const mealItem = {
  order: mealOrder, customer_name: '隔離訂購人', customer_email: 'meal-info@example.test', meal_period: 'lunch', line_status: 'reachable',
  line_last_message: { kind: 'payment_reminder', trigger: 'auto', status: 'sent', created_at: `${date}T08:00:00+08:00`, sent_at: `${date}T08:00:00+08:00` },
};
const adminOrder = {
  ...mealOrder, items: mealOrder.items.map(item => ({ id: item.order_item_id, product_name: item.meal_name, unit_label: '份', quantity: 1, unit_price: item.unit_price, subtotal: item.subtotal, tax_type: 'taxable' })),
  customer_name: mealItem.customer_name, contact_email: mealItem.customer_email, contact_phone_status: 'available',
  fulfillment: { pickup_at: mealOrder.pickup_at, pickup_starts_at: mealOrder.pickup_start, pickup_ends_at: mealOrder.pickup_end },
  meal: mealItem,
};

function payloads(items) {
  if (!items) return { meal: mealItem, admin: adminOrder };
  const amount_total = items.reduce((sum, item) => sum + item.subtotal, 0);
  const meal = { ...mealItem, order: { ...mealOrder, items, amount_total } };
  return { meal, admin: { ...adminOrder, amount_total, items: items.map(item => ({ id: item.order_item_id, product_name: item.meal_name, unit_label: '份', quantity: item.quantity, unit_price: item.unit_price, subtotal: item.subtotal, tax_type: 'taxable' })), meal } };
}

async function fixture(t, width, items) {
  const data = payloads(items);
  const browser = await engine.launch({ headless: true, ...(engine === chromium ? { executablePath: process.env.BROWSER_EXECUTABLE } : {}) });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width, height: 900 }, timezoneId: 'Asia/Taipei', serviceWorkers: 'block' });
  const state = { errors: [], unknown: [], reads: [], reminders: [] };
  await context.route('**/*', route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname;
    if (url.origin !== base) return route.abort();
    if (!path.startsWith('/v1/')) return route.continue();
    if (path === '/v1/auth/refresh') return route.fulfill({ json: { access_token: 'isolated', user: { id: 'admin', email: 'admin@example.test', display_name: '隔離管理者', user_role: 'admin', membership_type: 'nonmember' } } });
    if (request.method() === 'POST' && path === `/v1/admin/meal-orders/${mealOrder.id}/line-reminders`) {
      state.reminders.push(request.postDataJSON());
      return route.fulfill({ json: {} });
    }
    if (request.method() === 'GET') {
      state.reads.push(path);
      if (path === '/v1/platform') return route.fulfill({ json: { orders_open: true, closed_message: '', sales_scope: 'all' } });
      if (['/v1/notifications', '/v1/meal-announcements', '/v1/pickup-locations', '/v1/admin/meals', '/v1/admin/meal-events'].includes(path)) return route.fulfill({ json: [] });
      if (path === '/v1/admin/platform') return route.fulfill({ json: { orders_open: true, closed_message: '', invoice_provider: 'fanyu' } });
      if (path === '/v1/admin/printers/status') return route.fulfill({ json: { enabled: false, dry_run: true, status: 'disabled', error: null } });
      if (path === '/v1/admin/printers/jobs') return route.fulfill({ json: { items: [], total: 0 } });
      if (path === '/v1/admin/meal-cancellation-summary') return route.fulfill({ json: { requests: 0, orders: 0, pending: 0, approved: 0, rejected: 0, pending_amount: 0, approved_amount: 0, refund_pending: 0, refunded: 0, refund_failed: 0 } });
      if (path === '/v1/admin/meal-operations-summary') return route.fulfill({ json: { today: '2030-01-02', pending_cancellation: 0, refund_attention: 0, invoice_attention: 0, today_pickup: 0, today_meals: 1, today_meal_portions: 3 } });
      if (path === '/v1/admin/meal-orders') return route.fulfill({ json: { items: [data.meal], total: 1, limit: 20, offset: 0 } });
      if (path === '/v1/admin/order-search') return route.fulfill({ json: { items: [data.admin], total: 1, limit: 12, offset: 0 } });
    }
    state.unknown.push(`${request.method()} ${path}`);
    return route.fulfill({ status: 404, json: { detail: '未定義的隔離 API' } });
  });
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  page.on('pageerror', error => state.errors.push(error.message));
  await page.clock.setFixedTime(new Date('2030-01-02T10:00:00+08:00'));
  return { page, state };
}

async function assertSameMealDetails(page, card) {
  await card.getByText('取餐號碼 43', { exact: true }).waitFor();
  for (const text of ['隔離午餐場次 · 午餐 · 隔離咖啡廳', '取餐地址：隔離館一樓', '餐點備註：需要實體打統編的發票報帳', '餐具：需要餐具', '付款方式：現金・未收', 'LINE 催付款', 'LINE 提醒取餐']) {
    assert.equal(await card.getByText(text, { exact: true }).count(), 1, text);
  }
  const lines = card.getByRole('region', { name: '餐點金額明細' });
  assert.deepEqual(await lines.locator('li strong').allTextContents(), ['能量腿 × 1', '能量腿 × 1', '逆襲牛 × 1']);
  assert.deepEqual(await lines.locator('li small').allTextContents(), ['每份 $130 · 主食：白飯', '每份 $130 · 主食：紫米飯 +$10 ＝ $140', '每份 $130 · 主食：紫米飯 +$10 ＝ $140']);
  assert.deepEqual(await lines.locator('li b').allTextContents(), ['$130', '$140', '$140']);
  assert.equal((await lines.locator('.admin-meal-order-total').innerText()).replace(/\s+/g, ' '), '合計 $410');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
}

for (const width of [390, 1280]) {
  test(`${width}px 訂單營運與便當管理顯示相同的便當資料與金額明細`, async t => {
    const { page, state } = await fixture(t, width);
    await page.goto(`${base}/admin?section=orders`);
    const operations = page.locator('.operations-list > article').first();
    await assertSameMealDetails(page, operations);
    assert.equal(await operations.locator('.admin-order-contact').getByText('15989995', { exact: true }).count(), 1);

    const reread = page.waitForResponse(response => new URL(response.url()).pathname === '/v1/admin/order-search');
    await operations.getByRole('button', { name: 'LINE 催付款', exact: true }).click();
    await operations.getByText('已送出 LINE 提醒。', { exact: true }).waitFor();
    await reread;
    assert.deepEqual(state.reminders, [{ kind: 'payment_reminder' }]);

    await page.goto(`${base}/admin/meals?tab=orders`);
    const meals = page.locator('.meal-operation-order').first();
    await assertSameMealDetails(page, meals);
    await meals.getByText('統一編號：15989995 · 公司名稱：隔離報帳單位', { exact: true }).waitFor();
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unknown, []);
  });
}

test('390px 加購掛在該份便當下並列總數，兩頁金額都對得上合計', async t => {
  const tea = { group_name: '飲品加購', option_name: '經典檸檬茶冷泡瓶', price_delta: 50 };
  const leg = (id, staple, delta, extra = []) => ({ order_item_id: id, offering_id: 'leg', meal_id: 'leg', meal_name: '能量腿', quantity: 1, base_price: 130, option_price: delta + extra.reduce((sum, item) => sum + item.price_delta, 0), unit_price: 130 + delta + extra.reduce((sum, item) => sum + item.price_delta, 0), subtotal: 130 + delta + extra.reduce((sum, item) => sum + item.price_delta, 0), tax_type: 'taxable', selections: [{ group_name: '主食選擇', option_name: staple, price_delta: delta }, ...extra] });
  const { page, state } = await fixture(t, 390, [
    leg('purple', '紫米飯', 10),
    leg('sushi', '壽司卷', 0),
    leg('sushi-tea', '壽司卷', 0, [tea]),
    { order_item_id: 'beef', offering_id: 'beef', meal_id: 'beef', meal_name: '逆襲牛', quantity: 2, base_price: 120, option_price: 60, unit_price: 180, subtotal: 360, tax_type: 'taxable', selections: [{ group_name: '主食選擇', option_name: '紫米飯換壽司卷', price_delta: 10 }, tea] },
  ]);
  for (const [path, selector] of [['/admin?section=orders', '.operations-list > article'], ['/admin/meals?tab=orders', '.meal-operation-order']]) {
    await page.goto(`${base}${path}`);
    const lines = page.locator(selector).first().getByRole('region', { name: '餐點金額明細' });
    await lines.locator('.admin-meal-order-addon').first().waitFor();
    assert.deepEqual(await lines.locator('li strong').allTextContents(), ['能量腿 × 1', '能量腿 × 1', '能量腿 × 1', '＋加購 經典檸檬茶冷泡瓶 × 1', '逆襲牛 × 2', '＋加購 經典檸檬茶冷泡瓶 × 2'], path);
    assert.deepEqual(await lines.locator('li small').allTextContents(), ['每份 $130 · 主食選擇：紫米飯 +$10 ＝ $140', '每份 $130 · 主食選擇：壽司卷', '每份 $130 · 主食選擇：壽司卷', '每份 $50', '每份 $120 · 主食選擇：紫米飯換壽司卷 +$10 ＝ $130', '每份 $50'], path);
    assert.deepEqual(await lines.locator('li b').allTextContents(), ['$140', '$130', '$130', '$50', '$260', '$100'], path);
    assert.deepEqual(await lines.locator('.admin-meal-order-addon-total').allTextContents(), ['加購總數：經典檸檬茶冷泡瓶 × 3'], path);
    assert.equal((await lines.locator('.admin-meal-order-total').innerText()).replace(/\s+/g, ' '), '合計 $810');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
  }
  assert.deepEqual(state.errors, []);
  assert.deepEqual(state.unknown, []);
});
