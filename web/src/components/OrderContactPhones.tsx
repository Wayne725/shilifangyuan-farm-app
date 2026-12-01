import { Phone } from "@phosphor-icons/react";

import { useStorefrontStatus } from "./StorefrontStatus";
import "./OrderCancellation.css";

function dialable(phone?: string) {
  const shown = phone?.trim() || "";
  const dial = shown.replace(/[\s()-]/g, "");
  return /^\+?\d{7,15}$/.test(dial) ? { shown, dial } : null;
}

export function OrderContactPhones() {
  const platform = useStorefrontStatus();
  const phones = [
    { label: "訂餐、發票問題", phone: dialable(platform.data?.support_phone) },
    { label: "送餐進度", phone: dialable(platform.data?.delivery_phone) },
  ].filter((entry) => entry.phone);
  if (phones.length === 0) return null;
  return <section className="order-contact-phones" aria-label="聯絡合作社">
    <h3>有問題請來電</h3>
    <ul>{phones.map(({ label, phone }) => <li key={label}>
      <a href={`tel:${phone!.dial}`}><Phone size={18} aria-hidden="true" /><span>{label}</span><strong>{phone!.shown}</strong></a>
    </li>)}</ul>
  </section>;
}
