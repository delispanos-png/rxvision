"use client";

/* Loyalty v3 — Κινήσεις (Φάση 2, 03/12/2026): κάθε αξιολογημένη πώληση/γεγονός μέλους με το «γιατί»:
   ποια προσφορά έδωσε πόσα, σε ποιες γραμμές, και ποιες δεν έπιασαν. Οι γραμμές φαρμάκων δείχνουν
   μόνο «Φάρμακο» — κανένα όνομα ή κωδικός (backend: loyalty_program._safe_lines). */

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/apiClient";
import { useT } from "@/store/prefStore";
import { demoMask } from "@/lib/formatters";

type Ev = {
  _id: string; type: string; channel: string; status: string; performed_at: string; external_id?: string | null;
  patient_ref: string; patient_name?: string | null; spend_cents: number; award_cents: number;
  lines: { idx: number; kind: string; qty: number; amount_cents: number; barcode?: string | null; category?: string | null; brand?: string | null }[];
  breakdown: { offer_id: string; name: string; cents: number; lines: { idx: number; cents: number }[] }[];
  skipped: { offer_id: string; name: string; reason: string; reason_el?: string }[];
};

const eur = (c?: number) => demoMask(new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR" }).format((c || 0) / 100));
const dt = (s: string) => { const d = new Date(s); return isNaN(+d) ? "—" : `${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")}/${d.getFullYear()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };

export function EventsTab() {
  const t = useT();
  const q = useQuery({ queryKey: ["loyalty-events"], queryFn: () => api<{ items: Ev[] }>("/loyalty/events") });
  const [open, setOpen] = useState<Ev | null>(null);
  const items = q.data?.items ?? [];
  const TYPE_EL: Record<string, string> = { purchase: t("Αγορά", "Purchase"), sign_up: t("Εγγραφή", "Sign-up"), referral: t("Σύσταση", "Referral"), profile_completion: t("Προφίλ", "Profile") };
  const KIND_EL: Record<string, string> = { rx: t("Φάρμακο", "Medicine"), otc: t("ΜΗ.ΣΥ.ΦΑ.", "OTC"), para: t("Παραφάρμακο", "Parapharmacy"), service: t("Υπηρεσία", "Service") };
  return (
    <div className="rx-card p-4">
      <div className="mb-1 text-sm font-semibold text-slate-800 dark:text-slate-200">🧾 {t("Κινήσεις πιστότητας", "Loyalty activity")}</div>
      <p className="mb-3 text-xs text-slate-500">{t("Κάθε πώληση και γεγονός μέλους που πέρασε από τις προσφορές: τι δόθηκε και γιατί. Πάτησε μια γραμμή για λεπτομέρειες.", "Every sale and member event evaluated by the offers: what was awarded and why. Click a row for details.")}</p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="border-b border-slate-200 text-left text-xs text-slate-500 dark:border-slate-700">
            <tr><th className="px-2 py-2">{t("Ημερομηνία", "Date")}</th><th className="px-2 py-2">{t("Πελάτης", "Customer")}</th><th className="px-2 py-2">{t("Είδος", "Type")}</th><th className="px-2 py-2">{t("Κανάλι", "Channel")}</th><th className="px-2 py-2 text-right">{t("Αγορά", "Spend")}</th><th className="px-2 py-2 text-right">{t("Απονομή", "Award")}</th></tr>
          </thead>
          <tbody>
            {items.map((e) => (
              <tr key={e._id} onClick={() => setOpen(e)} className="cursor-pointer border-b border-slate-100 last:border-0 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/40">
                <td className="px-2 py-2 tabular-nums">{dt(e.performed_at)}</td>
                <td className="px-2 py-2">{e.patient_name || "—"}</td>
                <td className="px-2 py-2">{TYPE_EL[e.type] ?? e.type}</td>
                <td className="px-2 py-2 text-xs text-slate-500">{e.channel === "eshop" ? "e-shop" : e.channel === "member" ? t("μέλος", "member") : t("φαρμακείο", "in store")}</td>
                <td className="px-2 py-2 text-right tabular-nums">{e.spend_cents ? eur(e.spend_cents) : "—"}</td>
                <td className={`px-2 py-2 text-right font-semibold tabular-nums ${e.award_cents > 0 ? "text-emerald-700" : "text-slate-400"}`}>{eur(e.award_cents)}</td>
              </tr>
            ))}
            {items.length === 0 && <tr><td colSpan={6} className="px-2 py-6 text-center text-sm text-slate-400">{t("Καμία κίνηση ακόμη. Οι κινήσεις γράφονται όταν η «Πηγή πόντων» είναι «Εκτελέσεις + ελεύθερες πωλήσεις».", "No activity yet. Activity is recorded when «Points source» is «Executions + free sales».")}</td></tr>}
          </tbody>
        </table>
      </div>
      {open && (
        <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4" onClick={() => setOpen(null)}>
          <div className="my-8 w-full max-w-xl rounded-2xl bg-white p-5 shadow-2xl dark:bg-slate-900" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-base font-bold text-slate-900 dark:text-slate-100">{TYPE_EL[open.type] ?? open.type} · {dt(open.performed_at)}</h3>
              <button type="button" onClick={() => setOpen(null)} className="text-slate-400">✕</button>
            </div>
            <div className="mb-2 text-sm text-slate-600 dark:text-slate-300">{open.patient_name || "—"}{open.external_id ? ` · ${t("απόδειξη", "receipt")} ${open.external_id}` : ""}</div>
            {open.lines.length > 0 && (
              <table className="mb-3 w-full text-xs">
                <thead className="text-left text-slate-500"><tr><th className="py-1">#</th><th>{t("Είδος", "Kind")}</th><th>{t("Κατηγορία / μάρκα", "Category / brand")}</th><th className="text-right">{t("Τεμ.", "Qty")}</th><th className="text-right">{t("Ποσό", "Amount")}</th><th className="text-right">{t("Απονομή", "Award")}</th></tr></thead>
                <tbody>
                  {open.lines.map((l) => {
                    const got = open.breakdown.reduce((s, b) => s + (b.lines.find((x) => x.idx === l.idx)?.cents || 0), 0);
                    return (
                      <tr key={l.idx} className="border-t border-slate-100 dark:border-slate-800">
                        <td className="py-1">{l.idx + 1}</td><td>{KIND_EL[l.kind] ?? l.kind}</td>
                        <td>{l.kind === "rx" ? "—" : [l.category, l.brand].filter(Boolean).join(" · ") || "—"}</td>
                        <td className="text-right tabular-nums">{l.qty}</td><td className="text-right tabular-nums">{eur(l.amount_cents)}</td>
                        <td className="text-right tabular-nums text-emerald-700">{got ? eur(got) : ""}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
            {open.breakdown.map((b) => <div key={b.offer_id} className="text-sm text-emerald-700">✓ {b.name}: {eur(b.cents)}</div>)}
            {open.skipped.map((s) => <div key={s.offer_id} className="text-xs text-slate-500">— {s.name}: {s.reason_el || s.reason}</div>)}
            <div className="mt-3 border-t border-slate-100 pt-2 text-sm font-semibold dark:border-slate-800">{t("Σύνολο απονομής", "Total award")}: {eur(open.award_cents)}</div>
          </div>
        </div>
      )}
    </div>
  );
}
