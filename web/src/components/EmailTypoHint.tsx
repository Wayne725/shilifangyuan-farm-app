import { useEffect, useState } from "react";
import { suggestEmailFix } from "../lib/email-typo";

export function EmailTypoHint({ value, onFix }: { value: string; onFix: (email: string) => void }) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), 600);
    return () => window.clearTimeout(timer);
  }, [value]);
  const suggestion = settled === value ? suggestEmailFix(value) : null;
  if (!suggestion) return null;
  return (
    <p className="email-typo-hint" role="status">
      <span>Email 可能打錯了，是不是 <strong>{suggestion}</strong>？</span>
      <button className="button button-quiet" type="button" onMouseDown={event => event.preventDefault()} onClick={() => onFix(suggestion)}>改成這個</button>
    </p>
  );
}
