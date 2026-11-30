import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { extname, resolve } from 'node:path';
import test from 'node:test';

const { chromium, webkit } = createRequire(import.meta.url)('playwright');
const engine = process.env.BROWSER_ENGINE === 'webkit' ? webkit : chromium;
const base = 'http://127.0.0.1:4263';
const root = resolve(process.env.BROWSER_TEST_DIST || resolve(import.meta.dirname, '../../web/dist'));
const types = { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html', '.svg': 'image/svg+xml', '.png': 'image/png', '.webp': 'image/webp' };
const exhaustedCopy = '本期發票號碼已用完，請聯絡負責配號的人（合作社／汎宇）補號，補好後系統會自動重試，或在問題回報按重試。';
const today = {
  pending_admissions: 0, pending_order_cancellations: 0, unpaid_business_orders: 0, today_business_cash_uncollected: 0,
  pending_activity_refunds: 0, active_activities: 0, active_activity_registrations: 0, active_campaigns: 0,
  pending_campaign_decisions: 0, voting_group_proposals: 0, voting_member_proposals: 0, invoice_followups: 2,
};
const quiet = { exhausted_orders: 0, period: '202612', remaining: 500, threshold: 100, low: false, checked_at: '2026-11-30T02:00:00Z' };
const reconciliation = {
  current: { id: 5, source: 'periodic', status: 'succeeded', started_at: '2030-01-02T01:00:00Z', progress_at: '2030-01-02T01:01:00Z', finished_at: '2030-01-02T01:01:00Z', current_phase: null, deferred_reason: null, phases: {} },
  last_success: null, long_running: false, backlog: [],
};
const order = {
  id: 'paid-order', order_number: 'M2026113007', sales_channel: 'regular', fulfillment_method: 'coop_pickup',
  payment_method: 'online', payment_status: 'paid', invoice_status: 'failed', fulfillment_status: 'pending_confirmation',
  amount_total: 120, tax_amount: 0, created_at: '2026-11-30T03:00:00Z', available_actions: [],
  customer_name: '隔離客人', contact_phone: null, contact_phone_status: 'missing', contact_email: 'buyer@example.test',
  items: [{ id: 'item', product_name: '隔離便當', quantity: 1, unit_label: '份', unit_price: 120, subtotal: 120, tax_type: 'taxable' }],
};

async function fixture(t, width, overrides = {}) {
  const browser = await engine.launch({ headless: true, ...(engine === chromium ? { executablePath: process.env.BROWSER_EXECUTABLE } : {}) });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width, height: 900 }, timezoneId: 'Asia/Taipei', serviceWorkers: 'block' });
  const state = { numberStatus: quiet, numberCode: 200, numberReads: 0, orders: [], exhaustedJobs: 0, unknown: [], errors: [], ...overrides };
  await context.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname;
    if (url.origin !== base) return route.abort();
    if (!path.startsWith('/v1/')) {
      const file = extname(path) ? resolve(root, `.${path}`) : resolve(root, 'index.html');
      assert.ok(file.startsWith(`${root}/`));
      return route.fulfill({ contentType: types[extname(file)] || 'application/octet-stream', body: await readFile(file) });
    }
    if (path === '/v1/auth/refresh') return route.fulfill({ json: { access_token: 'isolated-admin', user: { id: 'isolated-admin', display_name: '隔離管理員', email: 'admin@example.test', user_role: 'admin', membership_type: 'member' } } });
    if (path === '/v1/members/me') return route.fulfill({ json: { membership_type: 'member', membership: { status: 'active' } } });
    if (path === '/v1/platform') return route.fulfill({ json: { orders_open: true } });
    if (path === '/v1/admin/today') return route.fulfill({ json: today });
    if (path === '/v1/admin/invoice-number-status') {
      state.numberReads += 1;
      return route.fulfill(state.numberCode === 200 ? { json: state.numberStatus } : { status: state.numberCode, json: { detail: '隔離查詢失敗' } });
    }
    if (path === '/v1/admin/order-search') return route.fulfill({ json: { items: state.orders, total: state.orders.length, limit: 12, offset: 0 } });
    if (path === '/v1/admin/reconciliation-status') return route.fulfill({ json: reconciliation });
    if (path === '/v1/admin/failed-jobs') return route.fulfill({ json: {
      items: state.exhaustedJobs ? [{ id: 'invoice-job', title: '電子發票開立', event_type: 'invoice.issue_requested', error: exhaustedCopy, attempts: 8,
        retryable: true, retry_blocker: '', order_number: 'M2026113008', order_id: 'other-order', created_at: '2026-11-30T03:10:00Z' }] : [],
      total: state.exhaustedJobs ? 1 : 0, limit: 10, offset: 0,
      ...(state.exhaustedJobs ? { invoice_numbers_exhausted_orders: state.exhaustedJobs } : {}),
    } });
    state.unknown.push(`${request.method()} ${path}`);
    return route.fulfill({ status: 404, json: { detail: 'Undefined isolated request' } });
  });
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  page.on('pageerror', error => state.errors.push(error.message));
  t.after(() => { assert.deepEqual(state.errors, []); assert.deepEqual(state.unknown, []); });
  return { page, state };
}

async function noOverflow(page) {
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true, '頁面不能水平溢出');
}

for (const width of [390, 1280]) {
  test(`${width}px 今日待辦在號碼用完時說明原因並導向問題回報`, async t => {
    const { page, state } = await fixture(t, width, { numberStatus: { ...quiet, exhausted_orders: 3, remaining: null, checked_at: null }, exhaustedJobs: 1 });
    await page.goto(`${base}/admin`);
    const alert = page.getByRole('alert', { name: '發票號碼提醒' });
    await alert.getByText('發票號碼已用完', { exact: true }).waitFor();
    await alert.getByText(exhaustedCopy, { exact: true }).waitFor();
    await alert.getByText('目前有 3 筆已付款訂單還沒開出發票。', { exact: true }).waitFor();
    await page.getByRole('list', { name: '今日待辦清單' }).getByRole('link', { name: /發票待合作社處理.*2 筆/ }).waitFor();
    await noOverflow(page);
    await alert.getByRole('link', { name: '到問題回報' }).click();
    await page.waitForURL(/section=issues/);
    const banner = page.getByRole('alert', { name: '發票號碼提醒' });
    await banner.getByText(/目前有 1 筆已付款訂單還沒開出發票；系統還在自動重試的訂單不會列在下方/).waitFor();
    await page.getByText(exhaustedCopy, { exact: true }).nth(1).waitFor();
    await noOverflow(page);
    assert.equal(state.numberReads, 1);
  });
}

test('剩餘號碼低於門檻時提早提醒，並顯示查詢時間', async t => {
  const { page } = await fixture(t, 1280, { numberStatus: { ...quiet, remaining: 37, low: true } });
  await page.goto(`${base}/admin`);
  const notice = page.getByRole('status', { name: '發票號碼提醒' });
  await notice.getByText('發票號碼快用完了', { exact: true }).waitFor();
  await notice.getByText('本期（115 年 11–12 月）只剩 37 個發票號碼，低於 100 個。請提早聯絡負責配號的人（合作社／汎宇）補號，避免用完後開不出發票。', { exact: true }).waitFor();
  await notice.getByText(/查詢汎宇$/).waitFor();
  assert.equal(await page.getByRole('alert', { name: '發票號碼提醒' }).count(), 0);
});

test('汎宇回報剩 0 個時即使還沒有失敗訂單也提醒已用完', async t => {
  const { page } = await fixture(t, 1280, { numberStatus: { ...quiet, remaining: 0, low: true } });
  await page.goto(`${base}/admin`);
  await page.getByRole('alert', { name: '發票號碼提醒' }).getByText('本期（115 年 11–12 月）的發票號碼已用完。請聯絡負責配號的人（合作社／汎宇）補號，否則之後付款的訂單會開不出發票。', { exact: true }).waitFor();
});

test('補號後提醒改為說明自動重試', async t => {
  const { page } = await fixture(t, 1280, { numberStatus: { ...quiet, exhausted_orders: 2, remaining: 50, low: true } });
  await page.goto(`${base}/admin`);
  const notice = page.getByRole('status', { name: '發票號碼提醒' });
  await notice.getByText('發票號碼已補上', { exact: true }).waitFor();
  await notice.getByText('汎宇目前有 50 個空白號碼。先前因號碼用完而沒開出的 2 筆發票，系統會自動重試；已停止重試的，請到問題回報按重試。', { exact: true }).waitFor();
});

for (const [name, overrides] of [['號碼充足', {}], ['查詢失敗', { numberCode: 500 }]]) {
  test(`${name}時今日待辦不顯示提醒也不受影響`, async t => {
    const { page, state } = await fixture(t, 1280, overrides);
    const statusResponse = page.waitForResponse(response => response.url().endsWith('/v1/admin/invoice-number-status'));
    await page.goto(`${base}/admin`);
    await page.getByRole('list', { name: '今日待辦清單' }).getByRole('link', { name: /發票待合作社處理/ }).waitFor();
    await statusResponse;
    await page.waitForTimeout(300);
    assert.equal(await page.getByLabel('發票號碼提醒').count(), 0);
    assert.equal(state.numberReads, 1, '查詢失敗不重試，避免一直打汎宇');
  });
}

test('後台訂單的開立失敗顯示白話原因', async t => {
  const { page } = await fixture(t, 390, { orders: [{ ...order, invoice_failure_hint: exhaustedCopy }, { ...order, id: 'other', order_number: 'M2026113009' }] });
  await page.goto(`${base}/admin?section=orders`);
  const cards = page.locator('.operations-list article');
  await cards.filter({ hasText: 'M2026113007' }).getByText(exhaustedCopy, { exact: true }).waitFor();
  assert.equal(await cards.filter({ hasText: 'M2026113009' }).getByText(exhaustedCopy).count(), 0);
  await noOverflow(page);
});
