import { orderTone, orderToneLabel, orderToneLegend, type OrderTone } from "../lib/order-tone";
import "./OrderTone.css";

type ToneOrder = Parameters<typeof orderTone>[0];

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
