import { ArrowClockwise, CaretRight } from "@phosphor-icons/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useState } from "react";

import { useAuth } from "../context/AuthContext";
import { useAdminPanelAccess } from "../lib/admin-panel-access";
import { financePeriodPreset } from "../lib/meal-finance";
import { shiftMealDate, taipeiDate } from "../lib/meal-time";
import {
  orderSummaryChannelLabels,
  orderSummaryStatusLabels,
  orderSummaryStatusOptions,
  orderSummaryParameters,
  type OrderSummaryDetailKind,
  type OrderSummaryFilters,
  type OrderSummaryReport,
} from "../lib/order-summary";
import { channelMatchesCategory, orderCategoryLabels } from "../lib/order-category";
import { DataState, LoadingLines } from "./Shared";
import { OrderSummaryPrint } from "./OrderSummaryPrint";
import { OrderSummaryRowDetail } from "./OrderSummaryRowDetail";
import "./AdminOrderSummary.css";

const pageSize = 25;
const privateQueryKeys = [["admin-order-summary"]] as const;
const periodLabels = { today: "今天", week: "本週", month: "本月" } as const;
const weekdays = ["週日", "週一", "週二", "週三", "週四", "週五", "週六"];
const formatCount = (value: number) => new Intl.NumberFormat("zh-TW").format(value);
const expandKey = (kind: OrderSummaryDetailKind, key: string) => `${kind}:${key}`;

export function AdminOrderSummary() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const isAdmin = user?.user_role === "admin";
  const access = useAdminPanelAccess(privateQueryKeys);
  const [draft, setDraft] = useState<OrderSummaryFilters>(() => ({
    ...financePeriodPreset("today"), dateBasis: "pickup", salesChannel: "all", orderCategory: "meal", status: "kitchen", category: "", search: "",
  }));
  const [filters, setFilters] = useState(draft);
  const [preset, setPreset] = useState<keyof typeof periodLabels | "">("today");
  const [offset, setOffset] = useState(0);
  const [formError, setFormError] = useState("");
  const [expanded, setExpanded] = useState<string[]>([]);
  const parameters = new URLSearchParams({
    ...orderSummaryParameters(filters),
    limit: String(pageSize),
    offset: String(offset),
  });
  const report = useQuery({
    queryKey: ["admin-order-summary", user?.id, filters, offset],
    queryFn: ({ signal }) => access.request<OrderSummaryReport>(`/v1/admin/order-summary?${parameters}`, { signal }),
    enabled: isAdmin && !access.denied,
    retry: (count) => !access.isDenied() && count < 3,
  });
  useEffect(() => {
    if (report.data && offset > 0 && offset >= report.data.products.total) {
      setOffset(Math.max(0, Math.floor((report.data.products.total - 1) / pageSize) * pageSize));
    }
  }, [offset, report.data]);

  if (!isAdmin) return null;
  if (access.denied) return <section className="admin-gate"><p role="alert">管理權限已失效或已變更，請重新驗證後再操作。</p><button className="button button-system" type="button" onClick={() => window.location.reload()}>重新驗證管理權限</button></section>;

  const categoryOptions = [...new Set([draft.category, ...(report.data?.category_options || [])].filter(Boolean))];
  const showChannelFilter = filters.orderCategory !== "meal";
  const showCategoryFilter = categoryOptions.length > 1 || Boolean(draft.category || filters.category);
  const showCategoryBreakdown = (report.data?.categories.length || 0) > 1;
  const showChannelBreakdown = (report.data?.channels.length || 0) > 1;
  const compactProducts = !showCategoryBreakdown && !showChannelBreakdown;
  const columnCount = 3 + Number(showCategoryBreakdown) + Number(showChannelBreakdown);
  const applyPreset = (mode: keyof typeof periodLabels) => {
    const next = { ...draft, ...financePeriodPreset(mode), search: draft.search.trim() };
    setDraft(next); setFilters(next); setPreset(mode); setOffset(0); setFormError("");
  };
  const pickDate = (date: string) => {
    const next = { ...draft, dateBasis: "pickup" as const, startsOn: date, endsOn: date, search: draft.search.trim() };
    setDraft(next); setFilters(next); setPreset(""); setOffset(0); setFormError("");
  };
  const pickupDates = Array.from({ length: 7 }, (_, index) => shiftMealDate(taipeiDate(), index));
  const dateError = formError ? "order-summary-date-error" : undefined;
  const draftDateLabel = draft.dateBasis === "pickup" ? "取餐日期" : "下單日期";

  return <section className="admin-order-summary" aria-label="訂單品項彙整">
    <div className="tab-list order-summary-category-tabs" role="group" aria-label="訂單分類">
      {(["meal", "general"] as const).map((orderCategory) => <button key={orderCategory} type="button"
        aria-pressed={filters.orderCategory === orderCategory}
        data-state={filters.orderCategory === orderCategory ? "active" : "inactive"}
        onClick={() => {
          if (filters.orderCategory === orderCategory) return;
          const period = orderCategory === "meal" ? "today" : "month";
          const status = ["kitchen", "active"].includes(filters.status) || !orderSummaryStatusOptions(orderCategory).includes(filters.status) ? orderSummaryStatusOptions(orderCategory)[0] : filters.status;
          const next = { ...filters, ...financePeriodPreset(period), orderCategory, status, dateBasis: orderCategory === "meal" ? "pickup" as const : "order" as const, salesChannel: "all" as const, category: "" };
          setDraft(next); setFilters(next); setPreset(period); setOffset(0); setFormError("");
        }}>{orderCategoryLabels[orderCategory]}</button>)}
    </div>
    {filters.orderCategory === "meal" ? <div className="meal-date-strip admin-order-summary-dates" role="group" aria-label="取餐日期快速選擇">
      {pickupDates.map((date, index) => {
        const monthDay = `${Number(date.slice(5, 7))}/${Number(date.slice(8, 10))}`;
        const weekday = weekdays[new Date(`${date}T12:00:00+08:00`).getUTCDay()];
        const relative = ["今天", "明天"][index] ?? "";
        return <button key={date} className="meal-date-button" type="button" onClick={() => pickDate(date)}
          aria-pressed={filters.dateBasis === "pickup" && filters.startsOn === date && filters.endsOn === date}
          aria-label={`${monthDay} ${weekday}${relative && `，${relative}`}`}>
          <strong>{monthDay}</strong><span className="meal-date-weekday">{weekday}</span><span className="meal-date-status">{relative}</span>
        </button>;
      })}
    </div> : <div className="admin-order-summary-presets" role="group" aria-label={`${draftDateLabel}快速選擇`}>
      {(Object.keys(periodLabels) as Array<keyof typeof periodLabels>).map((mode) => <button key={mode} className="button button-quiet" type="button" aria-pressed={preset === mode} onClick={() => applyPreset(mode)}>{periodLabels[mode]}</button>)}
    </div>}
    <form className="admin-order-summary-filters" onSubmit={(event) => {
      event.preventDefault();
      if (!draft.startsOn || !draft.endsOn || draft.startsOn > draft.endsOn) {
        setFormError(`請確認${draftDateLabel}，結束日期不能早於開始日期。`);
        return;
      }
      const next = { ...draft, search: draft.search.trim() };
      setDraft(next); setFilters(next); setOffset(0); setFormError("");
    }}>
      {filters.orderCategory === "meal" && <label className="field"><span id="order-summary-date-basis-label">日期類型</span><select aria-labelledby="order-summary-date-basis-label" value={draft.dateBasis} onChange={(event) => setDraft({ ...draft, dateBasis: event.target.value as OrderSummaryFilters["dateBasis"] })}><option value="pickup">取餐日期</option><option value="order">下單日期</option></select></label>}
      <label className="field"><span>{draftDateLabel}起（台灣）</span><input type="date" required value={draft.startsOn} aria-invalid={Boolean(formError)} aria-describedby={dateError} onChange={(event) => { setDraft({ ...draft, startsOn: event.target.value }); setPreset(""); }} /></label>
      <label className="field"><span>{draftDateLabel}迄（台灣）</span><input type="date" required value={draft.endsOn} aria-invalid={Boolean(formError)} aria-describedby={dateError} onChange={(event) => { setDraft({ ...draft, endsOn: event.target.value }); setPreset(""); }} /></label>
      {showChannelFilter && <label className="field"><span id="order-summary-channel-label">銷售類型</span><select aria-labelledby="order-summary-channel-label" value={draft.salesChannel} onChange={(event) => setDraft({ ...draft, salesChannel: event.target.value as OrderSummaryFilters["salesChannel"] })}>{Object.entries(orderSummaryChannelLabels).filter(([value]) => channelMatchesCategory(value, filters.orderCategory)).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>}
      <label className="field"><span id="order-summary-status-label">訂單狀態</span><select aria-labelledby="order-summary-status-label" value={draft.status} onChange={(event) => setDraft({ ...draft, status: event.target.value as OrderSummaryFilters["status"] })}>{orderSummaryStatusOptions(filters.orderCategory).map((value) => <option key={value} value={value}>{orderSummaryStatusLabels[value]}</option>)}</select></label>
      {showCategoryFilter && <label className="field"><span id="order-summary-category-label">品類</span><select aria-labelledby="order-summary-category-label" value={draft.category} onChange={(event) => setDraft({ ...draft, category: event.target.value })}><option value="">全部品類</option>{categoryOptions.map((category) => <option key={category} value={category}>{category}</option>)}</select></label>}
      <label className="field admin-order-summary-search"><span>品項名稱</span><input type="search" maxLength={100} value={draft.search} onChange={(event) => setDraft({ ...draft, search: event.target.value })} /></label>
      <button className="button button-primary" type="submit">查詢</button>
    </form>
    {formError && <p className="form-error" id="order-summary-date-error" role="alert">{formError}</p>}
    <div className="admin-order-summary-result-heading">
      <div><p>{filters.dateBasis === "pickup" ? "取餐日期" : "下單日期"}：{filters.startsOn} 至 {filters.endsOn}</p><p>{[orderCategoryLabels[filters.orderCategory], filters.salesChannel !== "all" && orderSummaryChannelLabels[filters.salesChannel], orderSummaryStatusLabels[filters.status], filters.category, filters.search].filter(Boolean).join(" · ")}</p></div>
      <button className="button button-quiet" type="button" disabled={report.isFetching} onClick={() => { void report.refetch(); void queryClient.invalidateQueries({ queryKey: ["admin-order-summary", user.id, "details"] }); }}><ArrowClockwise size={18} />{report.isFetching && !report.isPending ? "更新中…" : "更新"}</button>
    </div>
    <OrderSummaryPrint key={user.id} access={access} filters={filters} userId={user.id} disabled={report.isFetching || report.isError || !report.data} />
    <div aria-busy={report.isFetching}>
      {report.isPending ? <LoadingLines count={5} /> : report.isError ? <DataState kind="error" title="訂單彙整無法讀取" detail={report.error.message} onAction={() => void report.refetch()} /> : report.data && <>
        <dl className={`admin-order-summary-metrics${report.data.summary.addon_quantity ? " has-addons" : ""}`} aria-label="查詢結果統計">
          <div><dt>訂單數</dt><dd>{formatCount(report.data.summary.order_count)}<span>筆</span></dd></div>
          <div><dt>品項數量</dt><dd>{formatCount(report.data.summary.quantity)}</dd></div>
          <div><dt>品項種類</dt><dd>{formatCount(report.data.summary.product_count)}<span>種</span></dd></div>
          {Boolean(report.data.summary.addon_quantity) && <div><dt>加購份數</dt><dd>{formatCount(report.data.summary.addon_quantity ?? 0)}<span>份</span></dd></div>}
        </dl>
        {filters.orderCategory === "meal" && report.data.summary.business_order_count !== undefined && <dl className="admin-order-summary-statuses admin-order-summary-booking-types" aria-label="有效訂單分類">
          <div><dt>會餐</dt><dd>{formatCount(report.data.summary.business_order_count)} 筆</dd></div>
          <div><dt>個人訂單（已付款）</dt><dd>{formatCount(report.data.summary.personal_paid_order_count ?? 0)} 筆</dd></div>
        </dl>}
        <dl className="admin-order-summary-statuses" aria-label="查詢結果訂單狀態">
          <div><dt>已付款</dt><dd>{formatCount(report.data.summary.paid_order_count)} 筆</dd></div>
          <div><dt>待付款</dt><dd>{formatCount(report.data.summary.pending_order_count)} 筆</dd></div>
          {report.data.summary.pending_business_order_count !== undefined && <div><dt>會餐未付款</dt><dd>{formatCount(report.data.summary.pending_business_order_count)} 筆</dd></div>}
          <div><dt>取消／失效／退款</dt><dd>{formatCount(report.data.summary.inactive_order_count)} 筆</dd></div>
        </dl>
        {report.data.summary.order_count === 0 ? <DataState title="沒有符合條件的訂單" detail="查詢結果為 0 筆。" /> : <>
          {(showCategoryBreakdown || showChannelBreakdown) && <div className={`admin-order-summary-breakdowns${showCategoryBreakdown && showChannelBreakdown ? "" : " single"}`}>
            {showCategoryBreakdown && <section aria-labelledby="order-summary-categories"><h2 id="order-summary-categories">品類匯總</h2><div className="admin-order-summary-table-wrap" role="region" tabIndex={0} aria-label="品類匯總表格"><table><thead><tr><th scope="col">品類</th><th scope="col">訂單數</th><th scope="col">品項數量</th></tr></thead><tbody>{report.data.categories.map((row) => <tr key={row.category}><th scope="row">{row.category}</th><td>{formatCount(row.order_count)}</td><td>{formatCount(row.quantity)}</td></tr>)}</tbody></table></div></section>}
            {showChannelBreakdown && <section aria-labelledby="order-summary-channels"><h2 id="order-summary-channels">銷售類型匯總</h2><div className="admin-order-summary-table-wrap" role="region" tabIndex={0} aria-label="銷售類型匯總表格"><table><thead><tr><th scope="col">銷售類型</th><th scope="col">訂單數</th><th scope="col">品項數量</th></tr></thead><tbody>{report.data.channels.map((row) => <tr key={row.sales_channel}><th scope="row">{orderSummaryChannelLabels[row.sales_channel]}</th><td>{formatCount(row.order_count)}</td><td>{formatCount(row.quantity)}</td></tr>)}</tbody></table></div></section>}
          </div>}
          <section className="admin-order-summary-products" aria-labelledby="order-summary-products-heading">
            <div className="admin-order-summary-result-heading"><h2 id="order-summary-products-heading">商品明細</h2><p role="status">共 {formatCount(report.data.products.total)} 種品項</p></div>
            {report.data.products.total === 0 ? <DataState title="沒有符合條件的品項" detail="查詢結果為 0 種品項。" /> : <>
              <div className="admin-order-summary-table-wrap" role="region" tabIndex={0} aria-label="商品明細表格"><table className={`admin-order-summary-product-table${compactProducts ? " compact" : ""}`}><thead><tr>{showChannelBreakdown && <th scope="col">銷售類型</th>}{showCategoryBreakdown && <th scope="col">品類</th>}<th scope="col">品項</th><th scope="col">訂單數</th><th scope="col" aria-sort="descending">數量／單位</th></tr></thead><tbody>{[
                ...report.data.products.items.map((row) => ({ kind: "product" as const, key: row.key, name: row.name, unit: row.unit, quantity: row.quantity, order_count: row.order_count, channel: orderSummaryChannelLabels[row.sales_channel], category: row.category })),
                ...(report.data.addons ?? []).map((row) => ({ kind: "addon" as const, key: row.key, name: row.name, unit: "份", quantity: row.quantity, order_count: row.order_count, channel: "—", category: "加購" })),
              ].map((row) => {
                const id = expandKey(row.kind, row.key);
                const open = expanded.includes(id);
                const detailId = `order-summary-detail-${row.kind}-${encodeURIComponent(row.key).replace(/%/g, "")}`;
                return <Fragment key={id}>
                  <tr className={[row.kind === "addon" && "order-summary-addon-row", open && "is-expanded"].filter(Boolean).join(" ") || undefined}>{showChannelBreakdown && <td>{row.channel}</td>}{showCategoryBreakdown && <td>{row.category}</td>}<th scope="row"><button className="order-summary-row-toggle" type="button" aria-expanded={open} aria-controls={open ? detailId : undefined} onClick={() => setExpanded(open ? expanded.filter((value) => value !== id) : [...expanded, id])}><CaretRight size={16} aria-hidden="true" /><span>{row.name}</span>{row.kind === "addon" && <span className="order-summary-addon-badge">加購</span>}</button></th><td>{formatCount(row.order_count)}</td><td>{formatCount(row.quantity)} {row.unit}</td></tr>
                  {open && <tr className="order-summary-detail-row"><td colSpan={columnCount}><OrderSummaryRowDetail access={access} filters={filters} userId={user.id} kind={row.kind} rowKey={row.key} name={row.name} unit={row.unit} id={detailId} /></td></tr>}
                </Fragment>;
              })}</tbody></table></div>
              <nav className="admin-pagination" aria-label="商品明細分頁"><button className="button button-quiet" type="button" disabled={offset === 0 || report.isFetching} onClick={() => setOffset(Math.max(0, offset - pageSize))}>上一頁</button><span>第 {Math.floor(offset / pageSize) + 1}／{Math.ceil(report.data.products.total / pageSize)} 頁 · 共 {formatCount(report.data.products.total)} 種</span><button className="button button-quiet" type="button" disabled={offset + pageSize >= report.data.products.total || report.isFetching} onClick={() => setOffset(offset + pageSize)}>下一頁</button></nav>
            </>}
          </section>
        </>}
      </>}
    </div>
  </section>;
}
