import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";

import { formatMealDateTime } from "../lib/meal-time";
import {
  orderSummaryLineStateLabels,
  orderSummaryParameters,
  type OrderSummaryDetail,
  type OrderSummaryDetailKind,
  type OrderSummaryFilters,
} from "../lib/order-summary";
import { DataState, LoadingLines } from "./Shared";

const formatCount = (value: number) => new Intl.NumberFormat("zh-TW").format(value);

export function OrderSummaryRowDetail({ access, filters, userId, kind, rowKey, name, unit, id }: {
  access: { request: <T>(path: string, options?: RequestInit) => Promise<T>; isDenied: () => boolean };
  filters: OrderSummaryFilters;
  userId: string;
  kind: OrderSummaryDetailKind;
  rowKey: string;
  name: string;
  unit: string;
  id: string;
}) {
  const parameters = new URLSearchParams({ ...orderSummaryParameters(filters), kind, key: rowKey });
  const detail = useQuery({
    queryKey: ["admin-order-summary", userId, "details", filters, kind, rowKey],
    queryFn: ({ signal }) => access.request<OrderSummaryDetail>(`/v1/admin/order-summary/details?${parameters}`, { signal }),
    retry: (count) => !access.isDenied() && count < 3,
  });

  return <div className="order-summary-detail" id={id} role="region" aria-label={`${name}訂單明細`} aria-busy={detail.isFetching}>
    {detail.isPending ? <LoadingLines count={3} /> : detail.isError ? <DataState kind="error" title="訂單明細無法讀取" detail={detail.error.message} onAction={() => void detail.refetch()} /> : <>
      <p className="order-summary-detail-total">共 {formatCount(detail.data.order_count)} 筆訂單 · {formatCount(detail.data.quantity)} {unit}</p>
      {detail.data.option_stats.length > 0 && <dl className="order-summary-option-stats" aria-label="選項統計">
        {detail.data.option_stats.map((group) => <div key={group.group_name}>
          <dt>{group.group_name}</dt>
          <dd>{group.options.map((option) => `${option.name} ${formatCount(option.quantity)} ${unit}`).join("｜")}</dd>
        </div>)}
      </dl>}
      <ul className="order-summary-detail-orders" aria-label="組成訂單">
        {detail.data.lines.map((line) => <li key={line.item_id}>
          <div className="order-summary-detail-head">
            <Link to="/admin" search={{ section: "orders", q: line.order_number, order_id: line.order_id }}>{line.order_number}</Link>
            <span>{line.customer_name}</span>
            <strong>{formatCount(line.quantity)} {line.unit}</strong>
          </div>
          {kind === "addon" && <p>搭配：{line.name}</p>}
          <p>{line.options.length ? line.options.map((option) => `${option.group_name}：${option.name}`).join("、") : "無選項"}</p>
          <p className="order-summary-detail-tags">
            <span data-kind={line.meal_booking_type === "business" ? "business" : "standard"}>{line.meal_booking_type === "business" ? "會餐" : "一般"}</span>
            <span data-state={line.state}>{orderSummaryLineStateLabels[line.state]}</span>
          </p>
          <dl className="order-summary-detail-meta">
            <div><dt>取餐時間</dt><dd>{line.pickup_at ? formatMealDateTime(line.pickup_at) : line.pickup_slot_label || "—"}</dd></div>
            <div><dt>取餐點</dt><dd>{line.pickup_location || "—"}</dd></div>
            <div><dt>聯絡電話</dt><dd>{line.contact_phone ? <a href={`tel:${line.contact_phone}`}>{line.contact_phone}</a> : "—"}</dd></div>
          </dl>
        </li>)}
      </ul>
    </>}
  </div>;
}
