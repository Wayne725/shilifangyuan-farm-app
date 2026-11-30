import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import test from 'node:test';
import vm from 'node:vm';

const ts = createRequire(new URL('../web/package.json', import.meta.url))('typescript');
const compile = source => ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
const helper = {};
vm.runInNewContext(compile(await readFile(new URL('../web/src/lib/business-meals.ts', import.meta.url), 'utf8')), { exports: helper });
const order = { meal_booking_type: 'business', payment_status: 'pending', available_actions: ['pay'], payment_opens_at: '2030-01-01T16:00:00Z', payment_closes_at: '2030-01-02T16:00:00Z' };

test('會餐付款同時核對台北日界與 API 權限，缺時段不得付款', () => {
  assert.equal(helper.businessMealPaymentState(order, Date.parse('2030-01-01T15:59:59Z')), 'not_open');
  assert.equal(helper.businessMealPaymentState(order, Date.parse(order.payment_opens_at)), 'open');
  assert.equal(helper.businessMealPaymentState(order, Date.parse(order.payment_closes_at)), 'overdue');
  assert.equal(helper.businessMealPaymentState({ ...order, available_actions: [] }, Date.parse(order.payment_opens_at)), 'unavailable');
  assert.equal(helper.businessMealPaymentState({ ...order, payment_opens_at: null }, Date.parse(order.payment_opens_at)), 'unavailable');
  assert.equal(helper.businessMealPaymentState({ ...order, cancelled_at: '2030-01-01T00:00:00Z' }, Date.parse(order.payment_opens_at)), null);
  assert.equal(helper.businessMealPaymentState({ ...order, payment_status: 'paid' }, Date.parse(order.payment_opens_at)), null);
  assert.equal(helper.businessMealPaymentState({ ...order, meal_booking_type: 'standard' }, Date.parse(order.payment_opens_at)), null);
});

test('會餐建單依付款方式：線上立即建立付款，現金只保留訂單，開票方式交由後端決定', async () => {
  const source = await readFile(new URL('../web/src/lib/commerce.ts', import.meta.url), 'utf8');
  for (const [requestedMethod, storedMethod, storedType, kind] of [
    [undefined, undefined, 'business', 'redirect'],
    ['online', 'online', 'business', 'redirect'],
    ['cash_on_pickup', 'cash_on_pickup', 'business', 'reserved'],
    ['cash_on_pickup', 'online', 'business', 'resume'],
    ['online', 'online', undefined, 'resume'],
  ]) {
    const calls = [], module = {};
    const apiFetch = async (path, options) => {
      calls.push({ path, body: options?.body && JSON.parse(options.body) });
      if (path.endsWith('/payment-attempts')) return { id: 'synthetic-attempt', payment_url: 'https://pay.example.test/checkout' };
      return { id: 'synthetic-business-order', meal_booking_type: storedType, payment_method: storedMethod };
    };
    vm.runInNewContext(compile(source), { exports: module, require: () => ({ apiFetch }) });
    const outcome = await module.beginMealCheckout({ eventId: 'event', mealBookingType: 'business', paymentMethod: requestedMethod, invoiceHandling: 'on_payment',
      pickupAt: '2030-01-02T03:00:00Z', items: [{ offering_id: 'meal', quantity: 2, option_ids: [] }], contactEmail: 'buyer@example.test',
      invoicePreference: { buyerType: 'company', buyerTaxId: '15989995', buyerName: '隔離單位', buyerEmail: 'buyer@example.test', carrierType: 'cloud' } });
    assert.equal(calls[0].path, '/v1/meal-events/event/orders');
    assert.equal(calls[0].body.meal_booking_type, 'business');
    assert.equal(calls[0].body.payment_method, requestedMethod ?? 'online');
    assert.equal(Object.hasOwn(calls[0].body, 'invoice_handling'), false, '會餐開票方式由後端依付款方式決定');
    assert.equal(calls[0].body.invoice_buyer_tax_id, '15989995', '現金會餐的紙本發票也需要統編');
    assert.equal(outcome.kind, kind);
    assert.equal(calls.length, kind === 'redirect' ? 2 : 1);
    if (kind === 'redirect') assert.equal(calls[1].path, '/v1/orders/synthetic-business-order/payment-attempts');
  }
});

test('彙總查詢保留通路篩選，由列印 API 決定便當是否含未付款會餐', async () => {
  const module = {};
  vm.runInNewContext(compile(await readFile(new URL('../web/src/lib/order-summary.ts', import.meta.url), 'utf8')), { exports: module });
  const filters = { startsOn: '2030-01-01', endsOn: '2030-01-02', dateBasis: 'pickup', salesChannel: 'all', status: 'active', category: '', search: '' };
  for (const orderCategory of ['meal', 'general', 'all']) {
    const parameters = module.orderSummaryParameters({ ...filters, orderCategory });
    assert.equal(parameters.order_category, orderCategory);
    assert.equal(Object.hasOwn(parameters, 'include_unpaid_business'), false);
  }
});
