"use client";

/* Loyalty v3 — Προσφορές (Φάση 2, 03/12/2026). Λειτουργούν ΜΟΝΟ σε «Εκτελέσεις + ελεύθερες πωλήσεις»
   (backend: services/loyalty_program.py · μηχανή: services/loyalty_engine.py). Ο προσομοιωτής δείχνει, χωρίς να
   γράψει τίποτα, ποιες προσφορές «πιάνουν» σε ένα καλάθι και γιατί όχι οι υπόλοιπες. */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Copy, FlaskConical, Pencil, Plus, Star, Trash2 } from "lucide-react";
import { api, ApiError } from "@/lib/apiClient";
import { appAlert, appConfirm } from "@/store/dialogStore";
import { useT } from "@/store/prefStore";
import { DateInput } from "@/components/ui/DateInput";
import { demoMask } from "@/lib/formatters";

type Rule = { field: "category" | "brand" | "barcode" | "kind"; values: string[] };
export type Offer = {
  _id?: string; type: string; name: string; short_desc?: string; long_desc?: string; terms?: string;
  status: "active" | "inactive"; is_featured?: boolean; valid_from?: string | null; valid_to?: string | null;
  conditions: { product_rules: Rule[]; channels: string[]; include_rx: boolean; min_purchase_cents: number };
  award: { type: string; value: number; applied_on: "whole" | "targeted"; free_product_barcode?: string | null };
  limits: { max_per_transaction_cents: number; times_per_contact: number; contact_cap?: { period: string; cents: number } | null };
  excluded: Rule[]; redemption: { expiry_months: number }; sort_order?: number;
};

const eur = (c?: number) => demoMask(new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR" }).format((c || 0) / 100));
const inp = "mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800";

const EMPTY: Offer = {
  type: "products_discount", name: "", status: "inactive",
  conditions: { product_rules: [], channels: [], include_rx: false, min_purchase_cents: 0 },
  award: { type: "percentage", value: 4, applied_on: "targeted" },
  limits: { max_per_transaction_cents: 0, times_per_contact: 0, contact_cap: null },
  excluded: [], redemption: { expiry_months: 12 },
};

export function OffersTab({ salesMode, rxEnabled }: { salesMode: boolean; rxEnabled: boolean }) {
  const t = useT();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["loyalty-offers"], queryFn: () => api<{ items: Offer[] }>("/loyalty/offers") });
  const tq = useQuery({ queryKey: ["loyalty-offer-templates"], queryFn: () => api<{ items: { key: string; title: string; offer: Partial<Offer> }[] }>("/loyalty/offer-templates") });
  const [edit, setEdit] = useState<Offer | null>(null);
  const items = q.data?.items ?? [];
  const TYPE_EL: Record<string, string> = {
    sign_up: t("Εγγραφή", "Sign-up"), referral: t("Σύσταση", "Referral"), profile_completion: t("Συμπλήρωση προφίλ", "Profile"),
    monetary_discount: t("Σε όλη την αγορά", "Whole purchase"), products_discount: t("Σε προϊόντα/κατηγορίες", "Products"),
  };
  const refresh = () => qc.invalidateQueries({ queryKey: ["loyalty-offers"] });
  async function act(path: string, method = "POST", body?: unknown) {
    try { await api(path, { method, body: body ? JSON.stringify(body) : undefined }); refresh(); }
    catch { appAlert(t("Δεν ολοκληρώθηκε.", "Not completed.")); }
  }
  async function move(i: number, d: -1 | 1) {
    const ids = items.map((o) => o._id!); const j = i + d;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    await act("/loyalty/offers/reorder", "POST", { ids });
  }
  const award = (o: Offer) => o.award.type === "percentage" ? `${o.award.value}%` : o.award.type === "amount" ? eur(o.award.value)
    : o.award.type === "amount_per_quantity" ? `${eur(o.award.value)} / ${t("τεμάχιο", "unit")}` : t("Δωρεάν προϊόν", "Free product");

  return (
    <div className="space-y-4">
      {!salesMode && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
          {t("Οι προσφορές λειτουργούν όταν η «Πηγή πόντων» είναι «Εκτελέσεις + ελεύθερες πωλήσεις» (Ρυθμίσεις προγράμματος). Μπορείς να τις ετοιμάσεις από τώρα.",
             "Offers work when the «Points source» is «Executions + free sales» (Program settings). You can prepare them now.")}
        </div>
      )}
      <div className="rx-card p-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <div className="text-sm font-semibold text-slate-800 dark:text-slate-200">🎯 {t("Προσφορές", "Offers")} ({items.length})</div>
          <div className="ml-auto flex flex-wrap gap-2">
            {(tq.data?.items ?? []).map((tp) => (
              <button key={tp.key} type="button" onClick={() => setEdit({ ...EMPTY, ...(tp.offer as Offer), conditions: { ...EMPTY.conditions, ...(tp.offer.conditions || {}) }, award: { ...EMPTY.award, ...(tp.offer.award || {}) }, limits: { ...EMPTY.limits }, redemption: { ...EMPTY.redemption, ...(tp.offer.redemption || {}) } })}
                className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300">+ {tp.title}</button>
            ))}
            <button type="button" onClick={() => setEdit({ ...EMPTY })} className="inline-flex items-center gap-1 rounded-lg bg-brand-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-brand-800"><Plus className="h-3.5 w-3.5" /> {t("Νέα προσφορά", "New offer")}</button>
          </div>
        </div>
        {items.length === 0 ? <p className="py-6 text-center text-sm text-slate-400">{t("Δεν υπάρχουν προσφορές. Ξεκίνα από ένα πρότυπο.", "No offers yet. Start from a template.")}</p> : (
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {items.map((o, i) => (
              <div key={o._id} className="flex flex-wrap items-center gap-3 py-2.5">
                <div className="flex flex-col">
                  <button type="button" aria-label="up" onClick={() => move(i, -1)} className="text-slate-400 hover:text-slate-700"><ArrowUp className="h-3.5 w-3.5" /></button>
                  <button type="button" aria-label="down" onClick={() => move(i, 1)} className="text-slate-400 hover:text-slate-700"><ArrowDown className="h-3.5 w-3.5" /></button>
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-800 dark:text-slate-100">
                    {o.is_featured && <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" />}{o.name}
                    <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${o.status === "active" ? "bg-emerald-100 text-emerald-700" : "bg-slate-100 text-slate-500"}`}>{o.status === "active" ? t("ΕΝΕΡΓΗ", "ACTIVE") : t("ΑΝΕΝΕΡΓΗ", "INACTIVE")}</span>
                  </div>
                  <div className="text-xs text-slate-500">{TYPE_EL[o.type] ?? o.type} · {award(o)}{o.redemption.expiry_months ? ` · ${t("λήξη", "expires")} ${o.redemption.expiry_months}${t("μ", "m")}` : ""}{o.conditions.include_rx ? ` · ${t("και φάρμακα", "incl. medicines")}` : ""}</div>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <button type="button" onClick={() => act(`/loyalty/offers/${o._id}/status`, "POST", { status: o.status === "active" ? "inactive" : "active" })} className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs dark:border-slate-600">{o.status === "active" ? t("Απενεργοποίηση", "Deactivate") : t("Ενεργοποίηση", "Activate")}</button>
                  <button type="button" aria-label="edit" onClick={() => setEdit(o)} className="rounded-lg border border-slate-300 p-1.5 dark:border-slate-600"><Pencil className="h-3.5 w-3.5" /></button>
                  <button type="button" aria-label="copy" onClick={() => act(`/loyalty/offers/${o._id}/copy`)} className="rounded-lg border border-slate-300 p-1.5 dark:border-slate-600"><Copy className="h-3.5 w-3.5" /></button>
                  <button type="button" aria-label="delete" onClick={async () => { if (await appConfirm(t(`Διαγραφή της «${o.name}»; Οι απονομές που έχει ήδη δώσει μένουν.`, `Delete «${o.name}»? Awards already given stay.`), { danger: true })) act(`/loyalty/offers/${o._id}`, "DELETE"); }} className="rounded-lg border border-rose-200 p-1.5 text-rose-600"><Trash2 className="h-3.5 w-3.5" /></button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
      <Simulator />
      {edit && <OfferEditor offer={edit} rxEnabled={rxEnabled} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); refresh(); }} />}
    </div>
  );
}

function RulesField({ label, rules, onChange }: { label: string; rules: Rule[]; onChange: (r: Rule[]) => void }) {
  const t = useT();
  const FIELD_EL: Record<Rule["field"], string> = { category: t("Κατηγορία", "Category"), brand: t("Μάρκα", "Brand"), barcode: t("Barcode", "Barcode"), kind: t("Είδος (otc/para/service/rx)", "Kind (otc/para/service/rx)") };
  return (
    <div>
      <div className="text-xs font-medium text-slate-600 dark:text-slate-300">{label}</div>
      {rules.map((r, i) => (
        <div key={i} className="mt-1 flex gap-2">
          <select value={r.field} onChange={(e) => onChange(rules.map((x, j) => (j === i ? { ...x, field: e.target.value as Rule["field"] } : x)))} className="rounded-lg border border-slate-300 px-2 py-1 text-xs dark:border-slate-600 dark:bg-slate-800">
            {(Object.keys(FIELD_EL) as Rule["field"][]).map((f) => <option key={f} value={f}>{FIELD_EL[f]}</option>)}
          </select>
          <input value={r.values.join(", ")} placeholder={t("τιμές χωρισμένες με κόμμα", "comma-separated values")} onChange={(e) => onChange(rules.map((x, j) => (j === i ? { ...x, values: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) } : x)))} className="flex-1 rounded-lg border border-slate-300 px-2 py-1 text-xs dark:border-slate-600 dark:bg-slate-800" />
          <button type="button" onClick={() => onChange(rules.filter((_, j) => j !== i))} className="text-xs text-rose-600">✕</button>
        </div>
      ))}
      <button type="button" onClick={() => onChange([...rules, { field: "category", values: [] }])} className="mt-1 text-xs font-medium text-brand-700">+ {t("γραμμή (Ή)", "row (OR)")}</button>
    </div>
  );
}

function OfferEditor({ offer, rxEnabled, onClose, onSaved }: { offer: Offer; rxEnabled: boolean; onClose: () => void; onSaved: () => void }) {
  const t = useT();
  const [o, setO] = useState<Offer>(offer);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const member = ["sign_up", "referral", "profile_completion"].includes(o.type);
  const cents = (v: number) => Math.round((v || 0) * 100);
  const euros = (c?: number) => ((c || 0) / 100).toString();
  const STEPS = [t("1. Τύπος", "1. Type"), t("2. Συνθήκες", "2. Conditions"), t("3. Απονομή", "3. Award"), t("4. Εξαργύρωση", "4. Redeem")];
  const ERR: Record<string, string> = {
    name_required: t("Δώσε όνομα.", "Name is required."), percentage_range: t("Το ποσοστό πρέπει να είναι 0–100.", "Percentage must be 0–100."),
    amount_required: t("Δώσε ποσό.", "Enter an amount."), products_discount_needs_rules: t("Η έκπτωση σε προϊόντα θέλει τουλάχιστον έναν κανόνα προϊόντων.", "Products discount needs at least one product rule."),
    validity_range: t("Η λήξη είναι πριν από την έναρξη.", "End is before start."), member_event_needs_amount: t("Εγγραφή/σύσταση/προφίλ δίνουν σταθερό ποσό.", "Member events award a fixed amount."),
    free_product_required: t("Δώσε το barcode του δωρεάν προϊόντος.", "Enter the free product barcode."),
  };
  async function save() {
    setBusy(true);
    try {
      await api(o._id ? `/loyalty/offers/${o._id}` : "/loyalty/offers", { method: o._id ? "PUT" : "POST", body: JSON.stringify(o) });
      onSaved();
    } catch (e) {
      const d = ((e as ApiError)?.problem as { detail?: string } | undefined)?.detail ?? "";
      appAlert(ERR[d] ?? t("Δεν αποθηκεύτηκε.", "Not saved."));
    } finally { setBusy(false); }
  }
  const set = (patch: Partial<Offer>) => setO({ ...o, ...patch });
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4" onClick={onClose}>
      <div className="my-8 w-full max-w-2xl rounded-2xl bg-white p-5 shadow-2xl dark:bg-slate-900" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-lg font-bold text-slate-900 dark:text-slate-100">{o._id ? t("Επεξεργασία προσφοράς", "Edit offer") : t("Νέα προσφορά", "New offer")}</h3>
          <button type="button" onClick={onClose} className="text-slate-400">✕</button>
        </div>
        <div className="mb-4 flex gap-1">{STEPS.map((s, i) => <button key={s} type="button" onClick={() => setStep(i)} className={`flex-1 rounded-lg px-2 py-1.5 text-xs font-semibold ${step === i ? "bg-brand-700 text-white" : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"}`}>{s}</button>)}</div>

        {step === 0 && (
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-xs text-slate-600 sm:col-span-2">{t("Τι θέλεις να πετύχεις;", "What do you want to achieve?")}
              <select value={o.type} onChange={(e) => { const ty = e.target.value; set({ type: ty, award: ["sign_up", "referral", "profile_completion"].includes(ty) ? { ...o.award, type: "amount", value: o.award.type === "amount" ? o.award.value : 500 } : o.award }); }} className={inp}>
                <optgroup label={t("Αύξηση αγορών", "Increase spend")}>
                  <option value="products_discount">{t("Επιστροφή/έκπτωση σε προϊόντα ή κατηγορίες", "Cashback on products/categories")}</option>
                  <option value="monetary_discount">{t("Επιστροφή σε όλη την αγορά", "Cashback on the whole purchase")}</option>
                </optgroup>
                <optgroup label={t("Περισσότερα μέλη", "More members")}>
                  <option value="sign_up">{t("Μπόνους εγγραφής", "Sign-up bonus")}</option>
                  <option value="referral">{t("Σύσταση φίλου (στον συστήνοντα)", "Referral (to the referrer)")}</option>
                  <option value="profile_completion">{t("Συμπλήρωση προφίλ", "Profile completion")}</option>
                </optgroup>
              </select></label>
            <label className="text-xs text-slate-600 sm:col-span-2">{t("Όνομα (το βλέπει ο πελάτης)", "Name (customer-facing)")}<input value={o.name} onChange={(e) => set({ name: e.target.value })} className={inp} /></label>
            <label className="text-xs text-slate-600 sm:col-span-2">{t("Σύντομη περιγραφή", "Short description")} ({(o.short_desc || "").length}/512)<input maxLength={512} value={o.short_desc || ""} onChange={(e) => set({ short_desc: e.target.value })} className={inp} /></label>
            <label className="text-xs text-slate-600 sm:col-span-2">{t("Όροι", "Terms")} ({(o.terms || "").length}/2048)<textarea maxLength={2048} rows={2} value={o.terms || ""} onChange={(e) => set({ terms: e.target.value })} className={inp} /></label>
            <label className="text-xs text-slate-600">{t("Ισχύει από", "Valid from")}<DateInput value={(o.valid_from || "").slice(0, 10)} onChange={(v: string) => set({ valid_from: v || null })} className="mt-1" /></label>
            <label className="text-xs text-slate-600">{t("Έως (κενό = χωρίς λήξη)", "Until (empty = never)")}<DateInput value={(o.valid_to || "").slice(0, 10)} onChange={(v: string) => set({ valid_to: v || null })} className="mt-1" /></label>
            <label className="flex items-center gap-2 text-xs text-slate-600"><input type="checkbox" checked={o.status === "active"} onChange={(e) => set({ status: e.target.checked ? "active" : "inactive" })} /> {t("Ενεργή", "Active")}</label>
            <label className="flex items-center gap-2 text-xs text-slate-600"><input type="checkbox" checked={!!o.is_featured} onChange={(e) => set({ is_featured: e.target.checked })} /> {t("Προβεβλημένη (πρώτη στον πελάτη)", "Featured (shown first)")}</label>
          </div>
        )}

        {step === 1 && (member ? <p className="text-sm text-slate-500">{t("Οι προσφορές μέλους δεν έχουν συνθήκες καλαθιού: δίνονται μία φορά, όταν γίνει το γεγονός.", "Member offers have no basket conditions: given once, when the event happens.")}</p> : (
          <div className="space-y-3">
            <RulesField label={t("Ποια προϊόντα μετράνε (κενό = όλα)", "Which products count (empty = all)")} rules={o.conditions.product_rules} onChange={(r) => set({ conditions: { ...o.conditions, product_rules: r } })} />
            <RulesField label={t("Εξαιρούνται πάντα", "Always excluded")} rules={o.excluded} onChange={(r) => set({ excluded: r })} />
            <div className="flex flex-wrap gap-4 text-xs text-slate-600">
              {(["in_store", "eshop"] as const).map((ch) => (
                <label key={ch} className="flex items-center gap-1.5"><input type="checkbox" checked={o.conditions.channels.length === 0 || o.conditions.channels.includes(ch)} onChange={(e) => { const all = o.conditions.channels.length === 0 ? ["in_store", "eshop"] : o.conditions.channels; const next = e.target.checked ? [...new Set([...all, ch])] : all.filter((x) => x !== ch); set({ conditions: { ...o.conditions, channels: next.length === 2 ? [] : next } }); }} /> {ch === "in_store" ? t("Στο φαρμακείο", "In store") : t("e-shop", "e-shop")}</label>
              ))}
              <label>{t("Ελάχιστη αγορά €", "Minimum purchase €")} <input type="number" min={0} step="0.01" value={euros(o.conditions.min_purchase_cents)} onChange={(e) => set({ conditions: { ...o.conditions, min_purchase_cents: cents(+e.target.value) } })} className="ml-1 w-24 rounded border border-slate-300 px-1.5 py-0.5 dark:border-slate-600 dark:bg-slate-800" /></label>
            </div>
            {rxEnabled ? (
              <label className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2 text-xs text-amber-900"><input type="checkbox" className="mt-0.5" checked={o.conditions.include_rx} onChange={(e) => set({ conditions: { ...o.conditions, include_rx: e.target.checked } })} />
                <span>{t("Μετράει ΚΑΙ η αγορά φαρμάκων (βάση: ό,τι πλήρωσε ο πελάτης). Η εξαργύρωση γίνεται πάντα σε άλλο προϊόν — η τιμή του φαρμάκου δεν αλλάζει.", "Medicine purchases also count (base: what the customer paid). Redemption is always on another product — the medicine price never changes.")}</span></label>
            ) : <p className="text-[11px] text-slate-400">{t("Οι αγορές φαρμάκων δεν μετράνε (Ρυθμίσεις προγράμματος → «Απονομή και από φάρμακα»).", "Medicine purchases don't count (Program settings → «Award on medicines too»).")}</p>}
          </div>
        ))}

        {step === 2 && (
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-xs text-slate-600">{t("Τι δίνει", "Award type")}
              <select disabled={member} value={o.award.type} onChange={(e) => set({ award: { ...o.award, type: e.target.value } })} className={inp}>
                <option value="percentage">{t("Ποσοστό %", "Percentage %")}</option>
                <option value="amount">{t("Σταθερό ποσό €", "Fixed amount €")}</option>
                <option value="amount_per_quantity">{t("Ποσό ανά τεμάχιο €", "Amount per unit €")}</option>
                <option value="free_product">{t("Δωρεάν προϊόν", "Free product")}</option>
              </select></label>
            {o.award.type === "free_product" ? (
              <label className="text-xs text-slate-600">{t("Barcode δωρεάν προϊόντος", "Free product barcode")}<input value={o.award.free_product_barcode || ""} onChange={(e) => set({ award: { ...o.award, free_product_barcode: e.target.value } })} className={inp} /></label>
            ) : (
              <label className="text-xs text-slate-600">{o.award.type === "percentage" ? t("Ποσοστό", "Percent") : t("Ποσό €", "Amount €")}
                <input type="number" min={0} step={o.award.type === "percentage" ? "0.5" : "0.01"} value={o.award.type === "percentage" ? o.award.value : euros(o.award.value)} onChange={(e) => set({ award: { ...o.award, value: o.award.type === "percentage" ? +e.target.value : cents(+e.target.value) } })} className={inp} /></label>
            )}
            {!member && (
              <label className="text-xs text-slate-600 sm:col-span-2">{t("Υπολογίζεται πάνω σε", "Applied on")}
                <select value={o.award.applied_on} onChange={(e) => set({ award: { ...o.award, applied_on: e.target.value as "whole" | "targeted" } })} className={inp}>
                  <option value="targeted">{t("μόνο τα προϊόντα που ταιριάζουν", "matching products only")}</option>
                  <option value="whole">{t("όλη την αγορά", "the whole purchase")}</option>
                </select></label>
            )}
            {!member && <label className="text-xs text-slate-600">{t("Μέγιστο ανά αγορά € (0 = χωρίς)", "Max per purchase € (0 = none)")}<input type="number" min={0} step="0.01" value={euros(o.limits.max_per_transaction_cents)} onChange={(e) => set({ limits: { ...o.limits, max_per_transaction_cents: cents(+e.target.value) } })} className={inp} /></label>}
            <label className="text-xs text-slate-600">{t("Φορές ανά πελάτη (0 = απεριόριστα)", "Times per customer (0 = unlimited)")}<input type="number" min={0} value={o.limits.times_per_contact} onChange={(e) => set({ limits: { ...o.limits, times_per_contact: Math.max(0, Math.round(+e.target.value)) } })} className={inp} /></label>
            {!member && (
              <label className="text-xs text-slate-600 sm:col-span-2">{t("Ανώτατο ποσό ανά πελάτη", "Cap per customer")}
                <div className="mt-1 flex gap-2">
                  <select value={o.limits.contact_cap?.period || ""} onChange={(e) => set({ limits: { ...o.limits, contact_cap: e.target.value ? { period: e.target.value, cents: o.limits.contact_cap?.cents || 1000 } : null } })} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800">
                    <option value="">{t("χωρίς όριο", "no cap")}</option><option value="day">{t("ανά ημέρα", "per day")}</option><option value="week">{t("ανά εβδομάδα", "per week")}</option>
                    <option value="month">{t("ανά μήνα", "per month")}</option><option value="year">{t("ανά έτος", "per year")}</option><option value="validity">{t("σε όλη τη διάρκεια", "whole validity")}</option>
                  </select>
                  {o.limits.contact_cap && <input type="number" min={0} step="0.01" value={euros(o.limits.contact_cap.cents)} onChange={(e) => set({ limits: { ...o.limits, contact_cap: { ...o.limits.contact_cap!, cents: cents(+e.target.value) } } })} className="w-28 rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800" />}
                </div></label>
            )}
          </div>
        )}

        {step === 3 && (
          <div className="space-y-3 text-sm">
            <p className="text-slate-600 dark:text-slate-300">{t("Η απονομή πηγαίνει στο πορτοφόλι του πελάτη και εξαργυρώνεται από την επόμενη αγορά — πάντα σε μη συνταγογραφούμενα, παραφάρμακα ή υπηρεσίες.", "The award goes to the customer's wallet, redeemable from the next purchase — always on non-prescription items, parapharmacy or services.")}</p>
            <label className="text-xs text-slate-600">{t("Λήγει μετά από (μήνες, 0 = ποτέ)", "Expires after (months, 0 = never)")}<input type="number" min={0} max={120} value={o.redemption.expiry_months} onChange={(e) => set({ redemption: { expiry_months: Math.max(0, Math.round(+e.target.value)) } })} className={inp} /></label>
          </div>
        )}

        <div className="mt-5 flex justify-between">
          <button type="button" disabled={step === 0} onClick={() => setStep(step - 1)} className="rounded-lg border border-slate-300 px-4 py-2 text-sm disabled:opacity-40 dark:border-slate-600">{t("Πίσω", "Back")}</button>
          {step < 3 ? <button type="button" onClick={() => setStep(step + 1)} className="rounded-lg bg-slate-800 px-4 py-2 text-sm font-semibold text-white">{t("Επόμενο", "Next")}</button>
            : <button type="button" disabled={busy} onClick={save} className="rounded-lg bg-brand-700 px-5 py-2 text-sm font-semibold text-white disabled:opacity-50">{t("Αποθήκευση", "Save")}</button>}
        </div>
      </div>
    </div>
  );
}

type SimRes = { mode: string; total_cents: number; lines: { idx: number; category?: string | null; brand?: string | null; kind: string; amount_cents: number }[];
  awards: { offer_id: string; name: string; cents: number; lines: { idx: number; cents: number }[]; free_product?: string | null }[];
  skipped: { offer_id: string; name: string; reason_el: string }[] };

function Simulator() {
  const t = useT();
  const [rows, setRows] = useState([{ barcode: "", quantity: 1, price: "10", kind: "para" }]);
  const [res, setRes] = useState<SimRes | null>(null);
  async function run() {
    try {
      setRes(await api<SimRes>("/loyalty/simulate", { method: "POST", body: JSON.stringify({ lines: rows.map((r) => ({ barcode: r.barcode, quantity: r.quantity, unit_price_cents: Math.round(parseFloat(r.price.replace(",", ".")) * 100) || 0, kind: r.kind })) }) }));
    } catch { appAlert(t("Ο προσομοιωτής δεν απάντησε.", "The simulator did not respond.")); }
  }
  return (
    <div className="rx-card p-4">
      <div className="mb-1 flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200"><FlaskConical className="h-4 w-4 text-violet-600" /> {t("Προσομοιωτής", "Simulator")}</div>
      <p className="mb-3 text-xs text-slate-500">{t("Φτιάξε ένα δείγμα καλαθιού: βλέπεις ποιες προσφορές «πιάνουν», πόσα δίνει η καθεμία και γιατί όχι οι υπόλοιπες. Δεν γράφεται τίποτα.", "Build a sample basket: see which offers fire, how much each awards and why the others don't. Nothing is saved.")}</p>
      {rows.map((r, i) => (
        <div key={i} className="mb-1.5 flex flex-wrap gap-2">
          <input placeholder="Barcode" value={r.barcode} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, barcode: e.target.value } : x)))} className="w-40 rounded-lg border border-slate-300 px-2 py-1 text-sm dark:border-slate-600 dark:bg-slate-800" />
          <input type="number" min={1} value={r.quantity} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, quantity: Math.max(1, +e.target.value) } : x)))} className="w-16 rounded-lg border border-slate-300 px-2 py-1 text-sm dark:border-slate-600 dark:bg-slate-800" />
          <input value={r.price} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, price: e.target.value } : x)))} className="w-20 rounded-lg border border-slate-300 px-2 py-1 text-sm dark:border-slate-600 dark:bg-slate-800" aria-label="€" />
          <select value={r.kind} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, kind: e.target.value } : x)))} className="rounded-lg border border-slate-300 px-2 py-1 text-sm dark:border-slate-600 dark:bg-slate-800">
            <option value="para">{t("Παραφάρμακο", "Parapharmacy")}</option><option value="otc">{t("ΜΗ.ΣΥ.ΦΑ.", "OTC")}</option><option value="service">{t("Υπηρεσία", "Service")}</option><option value="rx">{t("Φάρμακο (συνταγή)", "Prescription medicine")}</option>
          </select>
          <button type="button" onClick={() => setRows(rows.filter((_, j) => j !== i))} className="text-xs text-rose-600">✕</button>
        </div>
      ))}
      <div className="mt-2 flex gap-2">
        <button type="button" onClick={() => setRows([...rows, { barcode: "", quantity: 1, price: "10", kind: "para" }])} className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs dark:border-slate-600">+ {t("γραμμή", "line")}</button>
        <button type="button" onClick={run} className="rounded-lg bg-violet-600 px-4 py-1.5 text-xs font-semibold text-white">{t("Υπολογισμός", "Calculate")}</button>
      </div>
      {res && (
        <div className="mt-3 rounded-xl bg-slate-50 p-3 text-sm dark:bg-slate-800/60">
          <div className="font-semibold">{t("Σύνολο απονομής", "Total award")}: {eur(res.total_cents)}</div>
          {res.awards.map((a) => <div key={a.offer_id} className="text-emerald-700">✓ {a.name}: {a.free_product ? `${t("δωρεάν προϊόν", "free product")} ${a.free_product}` : eur(a.cents)}</div>)}
          {res.skipped.map((s) => <div key={s.offer_id} className="text-xs text-slate-500">— {s.name}: {s.reason_el}</div>)}
          <div className="mt-2 text-[11px] text-slate-400">{res.lines.map((l) => `#${l.idx + 1} ${l.kind}${l.category ? ` · ${l.category}` : ""}${l.brand ? ` · ${l.brand}` : ""}`).join(" | ")}</div>
        </div>
      )}
    </div>
  );
}
