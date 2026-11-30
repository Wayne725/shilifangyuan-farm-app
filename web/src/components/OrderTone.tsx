import { orderTone, orderToneLabel, orderToneLegend, type OrderTone } from "../lib/order-tone";
import "./OrderTone.css";

type ToneOrder = Parameters<typeof orderTone>[0];

export const hiddenUnpaidMealsNote = "線上付款未完成的一般便當訂單不會列出；輸入訂單編號、姓名或 Email 搜尋，或付款狀態選「待付款／未支付」就能查到。";

export function orderToneClass(order: ToneOrder) {
  const tone = orderTone(order);
  return tone ? `order-tone order-tone-${tone}` : "";
}

export function OrderToneTag({ order }: { order: ToneOrder }) {
  const tone = orderTone(order);
  return tone && <span className={`order-tone-tag order-tone-tag-${tone}`}>{orderToneLabel(order)}</span>;
}

export function OrderToneLegend() {
  return <ul className="order-tone-legend" aria-label="訂單顏色說明">
    {(Object.entries(orderToneLegend) as Array<[OrderTone, string]>).map(([tone, label]) =>
      <li key={tone}><span className={`order-tone-swatch order-tone-swatch-${tone}`} aria-hidden="true" />{label}</li>)}
  </ul>;
}
