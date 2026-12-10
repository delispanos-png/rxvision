"use client";

/* «Ελεύθερες πωλήσεις» — ό,τι πουλά το φαρμακείο στον πάγκο, όπως έρχεται από το εμπορικό πρόγραμμα
   (Partner API `POST /v1/sales` ή γέφυρα SoftOne `get_sales`). Ακυρωμένες δεν μετρούν πουθενά.
   Backend: api/v1/routers/commercial_system.py (free_sales_*) · repositories/pos_sales.py */

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Receipt } from "lucide-react";
import { api } from "@/lib/apiClient";
import { fmtDateTime, fmtEur, fmtNum } from "@/lib/formatters";
import { useT } from "@/store/prefStore";
import { DateInput } from "@/components/ui/DateInput";

type Line = { barcode: string; quantity: number; unit_price_cents: number; line_total_cents: number; kind: string };
type Sale = { _id: string; external_id: string; doc_no?: string | null; sold_at: string; total_cents: number;
  payment_method?: string | null; cancelled?: boolean; doc_kind?: string | null; source?: string; lines: Line[] };
type Summary = { sales: number; cents: number; returns: number;
  by_kind: { kind: string; cents: number; units: number }[];
  by_day: { day: string; sales: number; cents: number }[];
  by_hour: { hour: number; sales: number; cents: number }[];
  top: { barcode: string; name?: string | null; cents: number; units: number }[];
  access: { billing: string; system: string } };

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

export default function FreeSalesPage() {
  const t = useT();
  const now = new Date();
  const [from, setFrom] = useState(iso(new Date(now.getFullYear(), now.getMonth(), 1)));
  const [to, setTo] = useState(iso(now));
  const [kind, setKind] = useState("");
  const [page, setPage] = useState(1);
  const KIND: Record<string, string> = { rx: t("Συνταγογραφούμενα", "Prescription"), otc: t("Μη συνταγογραφούμενα", "OTC"),
    para: t("Παραφάρμακα", "Parapharmacy"), service: t("Υπηρεσίες", "Services") };

  const range = `date_from=${from}&date_to=${to}`;
  const sum = useQuery({ queryKey: ["free-sales-sum", from, to], queryFn: () => api<Summary>(`/free-sales/summary?${range}`), retry: false });
  const list = useQuery({ queryKey: ["free-sales", from, to, kind, page],
    queryFn: () => api<{ items: Sale[]; total: number; size: number }>(`/free-sales?${range}&page=${page}&size=50${kind ? `&kind=${kind}` : ""}`), retry: false });

  const s = sum.data;
  const maxHour = Math.max(1, ...(s?.by_hour ?? []).map((h) => h.cents));
  const kindTotal = Math.max(1, (s?.by_kind ?? []).reduce((a, k) => a + Math.max(0, k.cents), 0));
  const pages = Math.max(1, Math.ceil((list.data?.total ?? 0) / 50));
  const blocked = sum.isError;

  return (
    <div className="w-full space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-800 dark:text-slate-100"><Receipt className="h-6 w-6 text-brand-600" /> {t("Ελεύθερες πωλήσεις", "Free sales")}</h1>
          <p className="text-sm text-slate-500">{t("Ό,τι πουλάς στον πάγκο, όπως το στέλνει το εμπορικό σου πρόγραμμα", "What you sell at the counter, as sent by your commercial system")}{s?.access?.system ? ` (${s.access.system})` : ""}.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <DateInput value={from} onChange={(v) => { setFrom(v); setPage(1); }} />
          <span className="text-slate-400">—</span>
          <DateInput value={to} onChange={(v) => { setTo(v); setPage(1); }} />
        </div>
      </div>

      {blocked ? (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600">
          {t("Οι ελεύθερες πωλήσεις έρχονται από το εμπορικό σου πρόγραμμα. Πες μας ποιο χρησιμοποιείς και θα το συνδέσουμε.", "Free sales come from your commercial system. Tell us which one you use and we will connect it.")}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {[
              [t("Τζίρος", "Turnover"), s ? fmtEur(s.cents) : "…"],
              [t("Αποδείξεις", "Receipts"), s ? fmtNum(s.sales) : "…"],
              [t("Μέση απόδειξη", "Average receipt"), s && s.sales ? fmtEur(Math.round(s.cents / s.sales)) : "—"],
              [t("Επιστροφές", "Returns"), s ? fmtNum(s.returns) : "…"],
            ].map(([k, v]) => (
              <div key={k} className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
                <div className="text-xs text-slate-500">{k}</div><div className="text-lg font-semibold text-slate-800 dark:text-slate-100">{v}</div>
              </div>
            ))}
          </div>

          <div className="grid gap-3 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
              <div className="mb-2 text-sm font-semibold text-slate-700 dark:text-slate-200">{t("Ανά κατηγορία", "By category")}</div>
              {(s?.by_kind ?? []).map((k) => (
                <div key={k.kind} className="mb-1.5 text-xs">
                  <div className="flex justify-between"><span>{KIND[k.kind] ?? k.kind}</span><span className="font-medium">{fmtEur(k.cents)} · {fmtNum(k.units)} {t("τεμ.", "units")}</span></div>
                  <div className="h-1.5 rounded bg-slate-100 dark:bg-slate-800"><div className="h-1.5 rounded bg-brand-500" style={{ width: `${Math.max(0, k.cents) / kindTotal * 100}%` }} /></div>
                </div>
              ))}
              {s && s.by_kind.length === 0 && <div className="text-xs text-slate-400">{t("Καμία πώληση στο διάστημα.", "No sales in this period.")}</div>}
            </div>
            <div className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
              <div className="mb-2 text-sm font-semibold text-slate-700 dark:text-slate-200">{t("Ώρες αιχμής", "Peak hours")}</div>
              <div className="flex h-28 items-end gap-1">
                {Array.from({ length: 24 }, (_, h) => s?.by_hour.find((x) => x.hour === h)).map((x, h) => (
                  <div key={h} className="flex flex-1 flex-col items-center gap-0.5" title={x ? `${h}:00 · ${fmtEur(x.cents)} · ${fmtNum(x.sales)}` : `${h}:00`}>
                    <div className="w-full rounded-t bg-brand-400" style={{ height: `${x ? Math.max(2, x.cents / maxHour * 96) : 0}px` }} />
                    <span className="text-[9px] text-slate-400">{h % 3 === 0 ? h : ""}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
            <div className="mb-2 text-sm font-semibold text-slate-700 dark:text-slate-200">{t("Κορυφαία είδη (εκτός συνταγής)", "Top items (non-prescription)")}</div>
            <table className="w-full text-xs">
              <tbody>
                {(s?.top ?? []).map((x) => (
                  <tr key={x.barcode} className="border-t border-slate-100 dark:border-slate-800">
                    <td className="py-1">{x.name || <span className="font-mono text-slate-500">{x.barcode}</span>}</td>
                    <td className="py-1 text-right">{fmtNum(x.units)} {t("τεμ.", "units")}</td>
                    <td className="py-1 text-right font-medium">{fmtEur(x.cents)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div className="text-sm font-semibold text-slate-700 dark:text-slate-200">{t("Αποδείξεις", "Receipts")}</div>
              <select value={kind} onChange={(e) => { setKind(e.target.value); setPage(1); }} className="rounded-lg border border-slate-300 px-2 py-1 text-xs dark:border-slate-600 dark:bg-slate-800">
                <option value="">{t("Όλες οι κατηγορίες", "All categories")}</option>
                {Object.entries(KIND).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="text-left text-slate-500"><tr><th className="py-1">{t("Ημ/νία", "Date")}</th><th>{t("Παραστατικό", "Document")}</th><th>{t("Είδη", "Items")}</th><th>{t("Πληρωμή", "Payment")}</th><th className="text-right">{t("Ποσό", "Amount")}</th></tr></thead>
                <tbody>
                  {(list.data?.items ?? []).map((r) => (
                    <tr key={r._id} className={`border-t border-slate-100 dark:border-slate-800 ${r.cancelled ? "text-slate-400 line-through" : ""}`}>
                      <td className="py-1 whitespace-nowrap">{fmtDateTime(r.sold_at)}</td>
                      <td>{r.doc_no || r.external_id}{r.doc_kind === "return" && <span className="ml-1 rounded bg-amber-100 px-1 text-amber-700">{t("επιστροφή", "return")}</span>}{r.cancelled && <span className="ml-1 no-underline">({t("ακυρώθηκε", "cancelled")})</span>}</td>
                      <td>{fmtNum(r.lines.length)}</td>
                      <td>{r.payment_method || "—"}</td>
                      <td className="text-right font-medium">{fmtEur(r.total_cents)}</td>
                    </tr>
                  ))}
                  {list.data && list.data.items.length === 0 && <tr><td colSpan={5} className="py-4 text-center text-slate-400">{t("Καμία απόδειξη στο διάστημα.", "No receipts in this period.")}</td></tr>}
                </tbody>
              </table>
            </div>
            {pages > 1 && (
              <div className="mt-2 flex items-center justify-end gap-2 text-xs">
                <button disabled={page <= 1} onClick={() => setPage(page - 1)} className="rounded border px-2 py-1 disabled:opacity-40">‹</button>
                <span>{page} / {pages}</span>
                <button disabled={page >= pages} onClick={() => setPage(page + 1)} className="rounded border px-2 py-1 disabled:opacity-40">›</button>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
