import { formatMoney } from "../lib/api";
import { mealPaymentMethodLabel } from "../lib/business-meals";
import type { MealAdminOrderItem, MealOrder } from "../lib/types";
import "./AdminMealOrderInfo.css";

export function AdminMealOrderInfo({ item }: { item: MealAdminOrderItem }) {
  const { order } = item;
  return <div className="admin-meal-order-info">
    <p>{order.meal_event_title} · {item.meal_period === "lunch" ? "午餐" : item.meal_period === "dinner" ? "晚餐" : "特殊場次"} · {order.venue_name}</p>
    {order.pickup_address && <p>取餐地址：{order.pickup_address}</p>}
    {order.kitchen_note && <p>餐點備註：{order.kitchen_note}</p>}
    <p>餐具：{order.needs_utensils ? "需要餐具" : "不需要餐具"}</p>
    <MealOrderLines order={order} />
    <p>付款方式：{mealPaymentMethodLabel(order)}</p>
  </div>;
}

type MealLine = MealOrder["items"][number];
type MealSelection = MealLine["selections"][number];

const ADDON_GROUP_KEYWORD = "加購";
const isAddon = (selection: MealSelection) => selection.group_name.includes(ADDON_GROUP_KEYWORD);
const addonPrice = (meal: MealLine) => meal.selections.filter(isAddon).reduce((sum, selection) => sum + selection.price_delta, 0);

export function MealOrderLines({ order }: { order: MealOrder }) {
  const addons = new Map<string, { name: string; price: number; quantity: number }>();
  for (const meal of order.items) {
    for (const selection of meal.selections.filter(isAddon)) {
      const key = `${selection.option_name}|${selection.price_delta}`;
      const addon = addons.get(key) ?? { name: selection.option_name, price: selection.price_delta, quantity: 0 };
      addon.quantity += meal.quantity;
      addons.set(key, addon);
    }
  }
  return <section className="admin-meal-order-lines" aria-label="餐點金額明細">
    <ul>
      {order.items.map((meal, index) => <li key={meal.order_item_id || `${meal.offering_id}-${index}`}>
        <span><strong>{meal.meal_name} × {meal.quantity}</strong><small>{mealPriceDetail(meal)}</small></span>
        <b>{formatMoney(meal.subtotal - addonPrice(meal) * meal.quantity)}</b>
      </li>)}
      {[...addons.entries()].map(([key, addon]) => <li key={key} className="admin-meal-order-addon">
        <span><strong>加購｜{addon.name} × {addon.quantity}</strong><small>每份 {formatMoney(addon.price)}</small></span>
        <b>{formatMoney(addon.price * addon.quantity)}</b>
      </li>)}
    </ul>
    {order.promotion && <p>{order.promotion.name} 折抵 <b>−{formatMoney(order.promotion.discount)}</b></p>}
    <p className="admin-meal-order-total">合計 <b>{formatMoney(order.amount_total)}</b></p>
  </section>;
}

function mealPriceDetail(meal: MealLine) {
  const options = meal.selections.filter((selection) => !isAddon(selection)).map((selection) => `${selection.group_name}：${selection.option_name}${selection.price_delta ? ` ${selection.price_delta > 0 ? "+" : "−"}${formatMoney(Math.abs(selection.price_delta))}` : ""}`);
  const optionPrice = meal.option_price - addonPrice(meal);
  return [`每份 ${formatMoney(meal.base_price)}`, ...options].join(" · ") + (optionPrice ? ` ＝ ${formatMoney(meal.unit_price - addonPrice(meal))}` : "");
}
