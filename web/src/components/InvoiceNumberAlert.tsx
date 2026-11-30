import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";

import { apiFetch, formatDateTime } from "../lib/api";
import "./InvoiceNumberAlert.css";

interface InvoiceNumberStatus {
  exhausted_orders: number;
  period: string;
  remaining: number | null;
  threshold: number;
  low: boolean;
  checked_at: string | null;
}

export const invoiceNumbersExhaustedCopy = "本期發票號碼已用完，請聯絡負責配號的人（合作社／汎宇）補號，補好後系統會自動重試，或在問題回報按重試。";

function periodLabel(period: string) {
  const endMonth = Number(period.slice(4));
  return `${Number(period.slice(0, 4)) - 1911} 年 ${endMonth - 1}–${endMonth} 月`;
}

const issuesLink = <Link to="/admin" search={{ section: "issues" }}>到問題回報</Link>;

export function InvoiceNumberAlert({ adminId }: { adminId: string }) {
  // The backend caches the Fanyu lookup for 30 minutes; this only avoids refetching on every visit.
  const status = useQuery({
    queryKey: ["admin-invoice-number-status", adminId],
    queryFn: ({ signal }) => apiFetch<InvoiceNumberStatus>("/v1/admin/invoice-number-status", { signal }),
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const data = status.data;
  if (!data || (!data.exhausted_orders && !data.low)) return null;
  const checked = data.remaining !== null && data.checked_at && <small>{formatDateTime(data.checked_at)} 查詢汎宇</small>;

  if (data.exhausted_orders > 0 && data.remaining !== null && data.remaining > 0) {
    return <section className="invoice-number-alert" role="status" aria-label="發票號碼提醒">
      <strong>發票號碼已補上</strong>
      <p>汎宇目前有 {data.remaining} 個空白號碼。先前因號碼用完而沒開出的 {data.exhausted_orders} 筆發票，系統會自動重試；已停止重試的，請到問題回報按重試。</p>
      {checked}{issuesLink}
    </section>;
  }
  if (data.exhausted_orders > 0) {
    return <section className="invoice-number-alert is-exhausted" role="alert" aria-label="發票號碼提醒">
      <strong>發票號碼已用完</strong>
      <p>{invoiceNumbersExhaustedCopy}</p>
      <p>目前有 {data.exhausted_orders} 筆已付款訂單還沒開出發票。</p>
      {issuesLink}
    </section>;
  }
  const period = periodLabel(data.period);
  return <section className={`invoice-number-alert${data.remaining ? "" : " is-exhausted"}`} role={data.remaining ? "status" : "alert"} aria-label="發票號碼提醒">
    <strong>{data.remaining ? "發票號碼快用完了" : "發票號碼已用完"}</strong>
    <p>{data.remaining
      ? `本期（${period}）只剩 ${data.remaining} 個發票號碼，低於 ${data.threshold} 個。請提早聯絡負責配號的人（合作社／汎宇）補號，避免用完後開不出發票。`
      : `本期（${period}）的發票號碼已用完。請聯絡負責配號的人（合作社／汎宇）補號，否則之後付款的訂單會開不出發票。`}</p>
    {checked}
  </section>;
}
