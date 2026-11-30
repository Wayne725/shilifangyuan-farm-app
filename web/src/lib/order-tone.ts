export type OrderTone = "business" | "business-paid";

type ToneOrder = { meal_booking_type?: string | null; payment_status: string };

export const orderToneLegend: Record<OrderTone, string> = {
  business: "會餐（未付款）",
  "business-paid": "會餐已付款",
};

export function orderTone(order: ToneOrder): OrderTone | null {
  if (order.meal_booking_type !== "business") return null;
  return order.payment_status === "paid" ? "business-paid" : "business";
}

export function orderToneLabel(order: ToneOrder): string | null {
  const tone = orderTone(order);
  if (tone !== "business") return tone && orderToneLegend[tone];
  return ["pending", "failed", "expired"].includes(order.payment_status) ? "會餐未付款" : "會餐";
}
