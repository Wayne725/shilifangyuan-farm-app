import { useMutation, useQueryClient } from "@tanstack/react-query";

import { apiFetch, formatDateTime } from "../lib/api";
import type { MealAdminOrderItem } from "../lib/types";

const statusLabels = {
  reachable: "可通知",
  unconfirmed: "已連結，好友狀態未確認",
  not_friend: "已連結，未加好友",
  unlinked: "未連結",
} as const;
const kindLabels = { payment_reminder: "付款提醒", pickup_reminder: "取餐提醒" } as const;
const resultLabels = { pending: "排隊重送中", sent: "已傳送", failed: "傳送失敗", suppressed: "已取消傳送" } as const;

export function AdminLineReminder({ item }: { item: MealAdminOrderItem }) {
  const { order } = item;
  const status = item.line_status ?? "unlinked";
  const client = useQueryClient();
  const send = useMutation({
    mutationFn: (kind: "payment_reminder" | "pickup_reminder") => apiFetch(`/v1/admin/meal-orders/${order.id}/line-reminders`, { method: "POST", body: JSON.stringify({ kind }) }),
    onSettled: () => Promise.all([client.invalidateQueries({ queryKey: ["admin-meal-orders"] }), client.invalidateQueries({ queryKey: ["admin-orders"] })]),
  });
  if (order.meal_booking_type !== "business") return null;
  const open = !order.cancelled_at && order.fulfillment_status !== "picked_up";
  const canReach = status === "reachable" || status === "unconfirmed";
  const unpaid = ["pending", "failed", "expired"].includes(order.payment_status);
  const last = item.line_last_message;
  return <div className="admin-line-reminder">
    <p>LINE：<strong>{statusLabels[status]}</strong>{!canReach && "（請改用電話或 Email 聯絡）"}</p>
    {last && <p>最近一次：{kindLabels[last.kind]}・{last.trigger === "auto" ? "系統自動" : "手動"}・{resultLabels[last.status]}・{formatDateTime(last.sent_at || last.created_at)}</p>}
    {canReach && open && <div className="form-actions">
      {unpaid && <button className="button button-quiet" type="button" disabled={send.isPending} onClick={() => send.mutate("payment_reminder")}>LINE 催付款</button>}
      <button className="button button-quiet" type="button" disabled={send.isPending} onClick={() => send.mutate("pickup_reminder")}>LINE 提醒取餐</button>
    </div>}
    {send.isSuccess && <p role="status">已送出 LINE 提醒。</p>}
    {send.isError && <p className="form-error" role="alert">{send.error.message}</p>}
  </div>;
}
