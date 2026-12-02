import type { MealOrder } from "./types";

export function mealItemSummary(items: MealOrder["items"]) {
  return items.map((item) => {
    const selections = item.selections.map((selection) => `${selection.group_name}：${selection.option_name}`).join("，");
    return `${item.meal_name}${selections ? `（${selections}）` : ""} × ${item.quantity}`;
  }).join("、");
}
