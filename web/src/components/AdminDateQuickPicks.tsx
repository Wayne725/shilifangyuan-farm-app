import { shiftMealDate, taipeiDate } from "../lib/meal-time";
import "./AdminDateQuickPicks.css";

const weekdays = ["週日", "週一", "週二", "週三", "週四", "週五", "週六"];

export type DateRange = { start: string; end: string };

export function MealDateCards({ label, selected, onPick, onAll }: {
  label: string; selected: DateRange; onPick: (date: string) => void; onAll?: () => void;
}) {
  const today = taipeiDate();
  const dates = Array.from({ length: 7 }, (_, index) => shiftMealDate(today, index));
  return <div className="meal-date-strip admin-date-cards" role="group" aria-label={label}>
    {onAll && <button className="meal-date-button" type="button" aria-pressed={!selected.start && !selected.end} onClick={onAll}>
      <strong>全部</strong><span className="meal-date-status">日期</span>
    </button>}
    {dates.map((date, index) => {
      const monthDay = `${Number(date.slice(5, 7))}/${Number(date.slice(8, 10))}`;
      const weekday = weekdays[new Date(`${date}T12:00:00+08:00`).getUTCDay()];
      const relative = ["今天", "明天"][index] ?? "";
      return <button key={date} className="meal-date-button" type="button" onClick={() => onPick(date)}
        aria-pressed={selected.start === date && selected.end === date}
        aria-label={`${monthDay} ${weekday}${relative && `，${relative}`}`}>
        <strong>{monthDay}</strong><span className="meal-date-weekday">{weekday}</span><span className="meal-date-status">{relative}</span>
      </button>;
    })}
  </div>;
}

export function orderPeriodRanges(today = taipeiDate()): Array<{ key: string; label: string; range: DateRange }> {
  return [
    { key: "today", label: "今天", range: { start: today, end: today } },
    { key: "week", label: "近 7 天", range: { start: shiftMealDate(today, -6), end: today } },
    { key: "month", label: "本月", range: { start: `${today.slice(0, 8)}01`, end: today } },
    { key: "all", label: "全部", range: { start: "", end: "" } },
  ];
}

export function OrderPeriodButtons({ label, selected, onPick }: { label: string; selected: DateRange; onPick: (range: DateRange) => void }) {
  return <div className="admin-period-buttons" role="group" aria-label={label}>
    {orderPeriodRanges().map(({ key, label: text, range }) =>
      <button key={key} className="button button-quiet" type="button" onClick={() => onPick(range)}
        aria-pressed={selected.start === range.start && selected.end === range.end}>{text}</button>)}
  </div>;
}
