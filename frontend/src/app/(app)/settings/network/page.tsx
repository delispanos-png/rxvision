"use client";

/* Δίκτυο φαρμακείων — κονσόλα του owner (Φάση 1, 01/12/2026).
   Η εγγραφή πλήρωσε για N φαρμακεία· εδώ ο owner ενεργοποιεί ένα-ένα τα υπόλοιπα (όνομα/διεύθυνση) και
   μετά μπαίνει σε καθένα για κωδικούς ΗΔΥΚΑ και χρήστες, από τις ΙΔΙΕΣ σελίδες που έχει κάθε φαρμακείο.
   Η απομόνωση δεν αλλάζει: ένα token = ένα φαρμακείο (εναλλαγή μέσω /auth/select-tenant). */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, CheckCircle2, Clock, KeyRound, Loader2, Plus, Users } from "lucide-react";
import { api, ApiError } from "@/lib/apiClient";
import { appAlert, appConfirm } from "@/store/dialogStore";
import { useT } from "@/store/prefStore";
import { fmtDate } from "@/lib/formatters";

type Declared = { afm?: string; name?: string; title?: string; address?: string; city?: string; postal_code?: string };
type Slot = { n: number; tenant_id: string | null; status: string; name?: string | null; address?: string; afm?: string | null; declared?: Declared | null;
  hdika_connected: boolean; users: number; head: boolean };
type Net = { id: string; count: number; active: number; afm_mode?: string; billing_mode?: string; pending_count?: number | null; pending_removals?: string[]; slots: Slot[]; manage: boolean; member: boolean;
  plan_name?: string; billing_cycle?: string; current_period_end?: string; current_tenant_id?: string; head?: boolean };

const inp = "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-brand-500 focus:outline-none dark:border-slate-600 dark:bg-slate-800";

export default function NetworkPage() {
  const t = useT();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["network"], queryFn: () => api<{ network: Net | null; can_convert?: boolean }>("/network") });
  const [open, setOpen] = useState<number | null>(null);
  const [form, setForm] = useState({ name: "", address: "", city: "", postal_code: "", phone: "" });
  const [busy, setBusy] = useState<string>("");
  const net = q.data?.network;

  async function activate(n: number) {
    setBusy(`a${n}`);
    try {
      await api(`/network/slots/${n}/activate`, { method: "POST", body: JSON.stringify(form) });
      setOpen(null); setForm({ name: "", address: "", city: "", postal_code: "", phone: "" });
      await qc.invalidateQueries({ queryKey: ["network"] });
    } catch (e) {
      const d = ((e as ApiError)?.problem as { detail?: string } | undefined)?.detail;
      appAlert(d === "slot_already_active" ? t("Η θέση έχει ήδη ενεργοποιηθεί.", "This slot is already active.")
        : t("Δεν έγινε η ενεργοποίηση. Δοκιμάστε ξανά.", "Activation failed. Please try again."));
    } finally { setBusy(""); }
  }

  // ενεργό φαρμακείο εκτός δικτύου ΑΠΟ ΤΗΝ ΑΝΑΝΕΩΣΗ (ως τότε είναι πληρωμένο) — ή αναίρεση
  async function removeBranch(tid: string, remove: boolean) {
    if (remove && !(await appConfirm(t("Το φαρμακείο θα βγει από το δίκτυο στην επόμενη ανανέωση: θα σταματήσει να χρεώνεται και θα κλειδώσει, όπως κάθε φαρμακείο που δεν ανανεώνεται. Συνέχεια;",
      "The pharmacy will leave the network at the next renewal: it stops being billed and locks like any non-renewed pharmacy. Continue?"), { danger: true }))) return;
    try { await api(`/network/branches/${tid}/${remove ? "remove" : "keep"}`, { method: "POST" }); await qc.invalidateQueries({ queryKey: ["network"] }); }
    catch { appAlert(t("Δεν αποθηκεύτηκε.", "Not saved.")); }
  }

  // μπες στο φαρμακείο και πήγαινε κατευθείαν στη σελίδα που χρειάζεται (ΗΔΥΚΑ ή χρήστες)
  async function enter(tid: string, to: string) {
    if (tid === net?.current_tenant_id) { window.location.href = to; return; }
    setBusy(`e${tid}`);
    try {
      const r = await api<{ access_token: string; refresh_token: string }>("/auth/select-tenant", {
        method: "POST", body: JSON.stringify({ tenant_id: tid }) });
      window.localStorage.setItem("access_token", r.access_token);
      window.localStorage.setItem("refresh_token", r.refresh_token);
      window.location.href = to;
    } catch (e) {
      const prob = (e as ApiError)?.problem as { detail?: { error?: string } } | undefined;
      appAlert(prob?.detail?.error === "seat_limit"
        ? t("Δεν υπάρχουν διαθέσιμες άδειες στο φαρμακείο αυτή τη στιγμή — είναι όλες κατειλημμένες.", "No free seats in that pharmacy right now.")
        : t("Δεν ήταν δυνατή η είσοδος στο φαρμακείο.", "Could not switch to that pharmacy."));
      setBusy("");
    }
  }

  if (q.isLoading) return <div className="text-sm text-slate-400">{t("Φόρτωση…", "Loading…")}</div>;
  if (!net) return q.data?.can_convert
    ? <div className="w-full space-y-4">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-900">
          <h2 className="text-lg font-bold text-slate-900 dark:text-slate-100">{t("Έχετε κι άλλα φαρμακεία;", "Do you have more pharmacies?")}</h2>
          <p className="mt-1 text-sm text-slate-500">{t("Προσθέστε τα στον λογαριασμό σας χωρίς νέα εγγραφή. Το φαρμακείο σας γίνεται το κεντρικό του δικτύου· πληρώνετε τώρα αναλογικά έως την ανανέωση, με την κάρτα που ήδη έχετε, και από την ανανέωση όλα μαζί.",
            "Add them to your account without a new signup. Your pharmacy becomes the network's head; you pay now pro-rata until renewal with your existing card, and from renewal all together.")}</p>
        </div>
        <ExpandCard convert onDone={() => qc.invalidateQueries({ queryKey: ["network"] })} />
      </div>
    : <p className="text-sm text-slate-500">{t("Το φαρμακείο δεν ανήκει σε δίκτυο φαρμακείων.", "This pharmacy is not part of a pharmacy network.")}</p>;
  if (!net.manage) return (
    <p className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-900">
      {t("Το φαρμακείο ανήκει σε δίκτυο φαρμακείων. Τη συνδρομή και τα φαρμακεία του δικτύου τα διαχειρίζεται ο ιδιοκτήτης από το κεντρικό φαρμακείο.",
         "This pharmacy belongs to a pharmacy network. The owner manages the subscription and the network's pharmacies from the head pharmacy.")}
    </p>);

  return (
    <div className="w-full space-y-4">
      <div className="rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-900">
        <div className="flex items-start gap-3">
          <Building2 className="mt-0.5 h-6 w-6 shrink-0 text-brand-600" />
          <div className="min-w-0">
            <h2 className="text-lg font-bold text-slate-900 dark:text-slate-100">{t("Δίκτυο φαρμακείων", "Pharmacy network")}</h2>
            <p className="mt-0.5 text-sm text-slate-500">
              {t(`Η συνδρομή καλύπτει ${net.count} φαρμακεία · ενεργά ${net.active} από ${net.count}`, `The subscription covers ${net.count} pharmacies · ${net.active} of ${net.count} active`)}
              {net.plan_name ? ` · ${net.plan_name}` : ""}
              {net.current_period_end ? t(` · ανανέωση ${fmtDate(net.current_period_end)}`, ` · renews ${fmtDate(net.current_period_end)}`) : ""}
              {net.billing_mode === "per_pharmacy" ? t(" · ξεχωριστό παραστατικό ανά φαρμακείο", " · separate invoice per pharmacy") : ""}
            </p>
            <p className="mt-2 text-xs text-slate-500">{t("Για κάθε φαρμακείο: 1) ενεργοποίηση με όνομα και διεύθυνση, 2) σύνδεση με την ΗΔΥΚΑ με τους κωδικούς ΤΟΥ φαρμακείου, 3) χρήστες για το προσωπικό του. Οι υπεύθυνοι υποκαταστημάτων καλό είναι να παίρνουν ρόλο διαχειριστή (όχι ιδιοκτήτη), ώστε να βλέπουν μόνο το δικό τους φαρμακείο.",
              "For each pharmacy: 1) activate it with name and address, 2) connect ΗΔΥΚΑ with THAT pharmacy's credentials, 3) add users for its staff. Give branch managers the administrator role (not owner) so they only see their own pharmacy.")}</p>
          </div>
        </div>
      </div>

      <div className="space-y-2">
        {net.slots.map((s) => (
          <div key={s.n} className="rounded-2xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-900">
            <div className="flex flex-wrap items-center gap-3">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-slate-100 text-sm font-bold text-slate-600 dark:bg-slate-800 dark:text-slate-300">{s.n}</span>
              <div className="min-w-0 flex-1">
                {s.tenant_id ? (
                  <>
                    <div className="font-semibold text-slate-900 dark:text-slate-100">{s.name}{s.head && <span className="ml-2 rounded bg-brand-100 px-1.5 py-0.5 text-[10px] font-bold text-brand-700">{t("ΚΕΝΤΡΙΚΟ", "HEAD")}</span>}</div>
                    {(s.address || s.afm) && <div className="text-xs text-slate-500">{[s.address, s.afm ? `ΑΦΜ ${s.afm}` : ""].filter(Boolean).join(" · ")}</div>}
                    <div className="mt-1 flex flex-wrap gap-3 text-xs">
                      <span className={`inline-flex items-center gap-1 ${s.hdika_connected ? "text-emerald-700" : "text-amber-700"}`}>
                        {s.hdika_connected ? <CheckCircle2 className="h-3.5 w-3.5" /> : <Clock className="h-3.5 w-3.5" />}
                        {s.hdika_connected ? t("ΗΔΥΚΑ συνδεδεμένη", "ΗΔΥΚΑ connected") : t("Χωρίς σύνδεση ΗΔΥΚΑ", "ΗΔΥΚΑ not connected")}
                      </span>
                      <span className="inline-flex items-center gap-1 text-slate-500"><Users className="h-3.5 w-3.5" /> {s.users} {t("χρήστες", "users")}</span>
                    </div>
                  </>
                ) : (
                  <div className="text-sm text-slate-500">
                    {s.declared?.title || s.declared?.name ? <span className="font-medium text-slate-700 dark:text-slate-200">{s.declared.title || s.declared.name}</span> : null}
                    {s.declared?.afm ? <span className="ml-1 text-xs">· ΑΦΜ {s.declared.afm}</span> : null}
                    <div className="text-xs">{t("Δεν έχει ενεργοποιηθεί ακόμη", "Not activated yet")}</div>
                  </div>
                )}
              </div>
              {s.tenant_id ? (
                <div className="flex flex-wrap gap-2">
                  <button type="button" disabled={!!busy} onClick={() => enter(s.tenant_id!, "/settings/ingestion")} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-600 dark:text-slate-200">
                    {busy === `e${s.tenant_id}` ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <KeyRound className="h-3.5 w-3.5" />} {t("Σύνδεση ΗΔΥΚΑ", "ΗΔΥΚΑ connection")}
                  </button>
                  <button type="button" disabled={!!busy} onClick={() => enter(s.tenant_id!, "/settings/users")} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-600 dark:text-slate-200">
                    <Users className="h-3.5 w-3.5" /> {t("Χρήστες", "Users")}
                  </button>
                  <button type="button" disabled={!!busy} onClick={() => enter(s.tenant_id!, "/settings/billing")} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-600 dark:text-slate-200">
                    {t("Θέσεις χρηστών", "User seats")}
                  </button>
                  {!s.head && net.current_tenant_id === net.slots[0]?.tenant_id && (
                    (net.pending_removals || []).includes(s.tenant_id!)
                      ? <button type="button" onClick={() => removeBranch(s.tenant_id!, false)} className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-800">{t("Φεύγει στην ανανέωση — Ακύρωση", "Leaves at renewal — Undo")}</button>
                      : <button type="button" onClick={() => removeBranch(s.tenant_id!, true)} className="rounded-lg border border-rose-200 px-3 py-1.5 text-xs font-medium text-rose-600 hover:bg-rose-50">{t("Αφαίρεση", "Remove")}</button>
                  )}
                </div>
              ) : open !== s.n ? (
                <button type="button" onClick={() => { setOpen(s.n); const d = s.declared || {}; setForm({ name: d.title || d.name || "", address: d.address || "", city: d.city || "", postal_code: d.postal_code || "", phone: "" }); }} className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-brand-800">
                  <Plus className="h-3.5 w-3.5" /> {t("Ενεργοποίηση", "Activate")}
                </button>
              ) : null}
            </div>
            {open === s.n && !s.tenant_id && (
              <div className="mt-3 grid gap-2 border-t border-slate-100 pt-3 sm:grid-cols-2 dark:border-slate-800">
                <input className={`${inp} sm:col-span-2`} placeholder={t("Όνομα φαρμακείου (π.χ. Υποκατάστημα Χανίων) *", "Pharmacy name *")} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
                <input className={inp} placeholder={t("Διεύθυνση", "Address")} value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} />
                <input className={inp} placeholder={t("Πόλη", "City")} value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })} />
                <input className={inp} placeholder={t("Τ.Κ.", "Postal code")} value={form.postal_code} onChange={(e) => setForm({ ...form, postal_code: e.target.value })} />
                <input className={inp} placeholder={t("Τηλέφωνο", "Phone")} value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
                <div className="flex gap-2 sm:col-span-2">
                  <button type="button" disabled={form.name.trim().length < 2 || !!busy} onClick={() => activate(s.n)} className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800 disabled:opacity-50">
                    {busy === `a${s.n}` && <Loader2 className="h-4 w-4 animate-spin" />} {t("Ενεργοποίηση φαρμακείου", "Activate pharmacy")}
                  </button>
                  <button type="button" onClick={() => setOpen(null)} className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-600 hover:bg-slate-50 dark:border-slate-600">{t("Άκυρο", "Cancel")}</button>
                </div>
              </div>
            )}
          </div>
        ))}
      </div>
      {net.current_tenant_id === net.slots[0]?.tenant_id && (
        <>
          <ExpandCard afmMode={net.afm_mode} billingMode={net.billing_mode} onDone={() => qc.invalidateQueries({ queryKey: ["network"] })} />
          <ReduceCard net={net} onDone={() => qc.invalidateQueries({ queryKey: ["network"] })} />
        </>
      )}
    </div>
  );
}

type Quote = { add: number; new_count: number; remaining_days: number; net_now: number; gross_now: number; renewal_gross: number; per_pharmacy_net: number };
type Member = { afm: string; title: string; address: string; city: string; postal_code: string; msg?: string };
const validAfm = (v: string) => { const a = (v || "").replace(/\D/g, ""); if (a.length !== 9 || a === "000000000") return false; let s = 0; for (let i = 0; i < 8; i++) s += Number(a[i]) * 2 ** (8 - i); return (s % 11) % 10 === Number(a[8]); };
const eur2 = (c: number) => new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR" }).format((c || 0) / 100);

/* Φάση 3: προσθήκη φαρμακείων (ή μετατροπή μεμονωμένου σε δίκτυο). Το ποσό φαίνεται ΠΡΙΝ την πληρωμή. */
function ExpandCard({ convert, afmMode, billingMode, onDone }: { convert?: boolean; afmMode?: string; billingMode?: string; onDone: () => void }) {
  const t = useT();
  const [add, setAdd] = useState(1);
  const [afm, setAfm] = useState<"same" | "different">((afmMode as "same" | "different") || "same");
  const [billing, setBilling] = useState<"single" | "per_pharmacy">((billingMode as "single" | "per_pharmacy") || "single");
  const [members, setMembers] = useState<Member[]>([]);
  const [busy, setBusy] = useState(false);
  const fixed = !convert;                                   // υπάρχον δίκτυο: ΑΦΜ/τιμολόγηση δεν αλλάζουν
  const needAfms = afm === "different" && billing === "per_pharmacy";
  const quote = useQuery({ queryKey: ["network-quote", add], queryFn: () => api<Quote>(`/network/quote?add=${add}`), enabled: add >= 1, retry: false });
  const rows = Array.from({ length: add }, (_, i) => members[i] || { afm: "", title: "", address: "", city: "", postal_code: "" });
  const setRow = (i: number, p: Partial<Member>) => setMembers(() => rows.map((m, j) => (j === i ? { ...m, ...p } : m)));
  const ok = add >= 1 && (!needAfms || rows.every((m) => validAfm(m.afm)));
  async function lookup(i: number) {
    const a = rows[i].afm.replace(/\D/g, "");
    if (!validAfm(a)) { setRow(i, { msg: t("Μη έγκυρο ΑΦΜ.", "Invalid tax number.") }); return; }
    try {
      const r = await api<{ ok: boolean; name?: string; title?: string; address?: string; city?: string; postal_code?: string }>(`/onboarding/aade/${a}`);
      if (r.ok) setRow(i, { title: r.title || r.name || "", address: r.address || "", city: r.city || "", postal_code: r.postal_code || "", msg: `✓ ${r.title || r.name}` });
      else setRow(i, { msg: t("Δεν βρέθηκε στην ΑΑΔΕ — αρκεί το ΑΦΜ.", "Not found — the tax number is enough.") });
    } catch { setRow(i, { msg: t("Η αναζήτηση απέτυχε — αρκεί το ΑΦΜ.", "Lookup failed — the tax number is enough.") }); }
  }
  async function submit() {
    const q2 = quote.data;
    if (!q2) return;
    if (!(await appConfirm(t(`Θα χρεωθεί τώρα η κάρτα σας ${eur2(q2.gross_now)} (αναλογικά ${q2.remaining_days} ημέρες). Συνέχεια;`, `Your card will be charged ${eur2(q2.gross_now)} now (pro-rata ${q2.remaining_days} days). Continue?`)))) return;
    setBusy(true);
    try {
      await api("/network/expand", { method: "POST", body: JSON.stringify({ add, afm_mode: afm, billing_mode: afm === "different" ? billing : "single",
        members: afm === "different" ? rows.map(({ msg: _m, ...m }) => m) : [] }) });
      await appAlert(t("Τα φαρμακεία προστέθηκαν. Ενεργοποιήστε τα από τη λίστα.", "Pharmacies added. Activate them from the list."));
      setMembers([]); setAdd(1); onDone();
      if (convert) window.location.reload();
    } catch (e) {
      const d = ((e as ApiError)?.problem as { detail?: string } | undefined)?.detail;
      appAlert(d === "card_required" ? t("Χρειάζεται αποθηκευμένη κάρτα: Ρυθμίσεις → Χρέωση.", "A saved card is required: Settings → Billing.")
        : d === "charge_failed" ? t("Η χρέωση της κάρτας δεν ολοκληρώθηκε. Δεν άλλαξε τίποτα.", "The card charge failed. Nothing changed.")
        : d === "network_afms_required" || d === "network_afm_invalid" ? t("Ελέγξτε τα ΑΦΜ των φαρμακείων.", "Check the pharmacies' tax numbers.")
        : t("Δεν ολοκληρώθηκε. Δοκιμάστε ξανά.", "Not completed. Please try again."));
    } finally { setBusy(false); }
  }
  return (
    <div className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-900">
      <h3 className="font-bold text-slate-900 dark:text-slate-100">{convert ? t("Προσθήκη φαρμακείων — μετατροπή σε δίκτυο", "Add pharmacies — become a network") : t("Προσθήκη φαρμακείων", "Add pharmacies")}</h3>
      <div className="flex flex-wrap items-center gap-3">
        <label className="text-sm text-slate-700 dark:text-slate-300" htmlFor="addN">{t("Πόσα φαρμακεία προσθέτετε;", "How many pharmacies to add?")}</label>
        <input id="addN" type="number" min={1} max={49} value={add} onChange={(e) => setAdd(Math.max(1, Math.min(49, Number(e.target.value) || 1)))} className="w-24 rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" />
      </div>
      {!fixed && (
        <div className="flex flex-wrap gap-2">
          {(["same", "different"] as const).map((v) => (
            <button key={v} type="button" onClick={() => setAfm(v)} className={`rounded-lg border px-3 py-1.5 text-sm ${afm === v ? "border-brand-500 font-semibold text-brand-700" : "border-slate-300 text-slate-600"}`}>{v === "same" ? t("Ίδιο ΑΦΜ", "Same tax number") : t("Διαφορετικά ΑΦΜ", "Different tax numbers")}</button>
          ))}
          {afm === "different" && (["single", "per_pharmacy"] as const).map((v) => (
            <button key={v} type="button" onClick={() => setBilling(v)} className={`rounded-lg border px-3 py-1.5 text-sm ${billing === v ? "border-brand-500 font-semibold text-brand-700" : "border-slate-300 text-slate-600"}`}>{v === "single" ? t("Ένα παραστατικό", "One invoice") : t("Παραστατικό ανά φαρμακείο", "Invoice per pharmacy")}</button>
          ))}
        </div>
      )}
      {needAfms && rows.map((m, i) => (
        <div key={i} className="flex flex-wrap items-center gap-2">
          <span className="w-28 text-xs font-semibold text-slate-500">{t("Νέο φαρμακείο", "New pharmacy")} {i + 1}</span>
          <input inputMode="numeric" maxLength={9} placeholder="ΑΦΜ" value={m.afm} onChange={(e) => setRow(i, { afm: e.target.value.replace(/\D/g, "").slice(0, 9), msg: undefined })} onBlur={() => { if (validAfm(m.afm) && !m.title) lookup(i); }}
            className={`w-32 rounded-lg border px-2.5 py-1.5 text-sm dark:bg-slate-800 ${m.afm && !validAfm(m.afm) ? "border-rose-400" : "border-slate-300 dark:border-slate-600"}`} />
          <span className="min-w-0 truncate text-xs text-slate-600">{m.msg}</span>
        </div>
      ))}
      {quote.data && (
        <div className="rounded-xl bg-slate-50 p-3 text-sm dark:bg-slate-800/60">
          <div className="flex justify-between"><span>{t(`Πληρωμή τώρα (αναλογικά ${quote.data.remaining_days} ημέρες, με ΦΠΑ)`, `Pay now (pro-rata ${quote.data.remaining_days} days, incl. VAT)`)}</span><b>{eur2(quote.data.gross_now)}</b></div>
          <div className="mt-1 flex justify-between text-slate-500"><span>{t(`Από την ανανέωση: ${quote.data.new_count} φαρμακεία μαζί (με ΦΠΑ)`, `From renewal: ${quote.data.new_count} pharmacies together (incl. VAT)`)}</span><span>{eur2(quote.data.renewal_gross)}</span></div>
        </div>
      )}
      {quote.error && <p className="text-xs text-rose-600">{t("Δεν είναι δυνατή η προσθήκη αυτή τη στιγμή (χρειάζεται ενεργή συνδρομή).", "Adding is not possible right now (an active subscription is required).")}</p>}
      <button type="button" disabled={!ok || busy || !quote.data} onClick={submit} className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800 disabled:opacity-50">
        {busy && <Loader2 className="h-4 w-4 animate-spin" />} {t("Πληρωμή και προσθήκη", "Pay and add")}
      </button>
    </div>
  );
}

/* Φάση 3: λιγότερα φαρμακεία ΑΠΟ ΤΗΝ ΑΝΑΝΕΩΣΗ — μόνο όσα δεν έχουν ενεργοποιηθεί. */
function ReduceCard({ net, onDone }: { net: Net; onDone: () => void }) {
  const t = useT();
  const min = Math.max(1, net.active);
  const [n, setN] = useState(min);
  if (net.count <= min) return null;
  async function save() {
    if (!(await appConfirm(t(`Από την επόμενη ανανέωση το δίκτυο θα έχει ${n} φαρμακεία. Συνέχεια;`, `From the next renewal the network will have ${n} pharmacies. Continue?`)))) return;
    try { await api("/network/reduce", { method: "POST", body: JSON.stringify({ count: n }) }); onDone(); }
    catch { appAlert(t("Δεν αποθηκεύτηκε.", "Not saved.")); }
  }
  return (
    <div className="space-y-2 rounded-2xl border border-slate-200 bg-white p-5 text-sm dark:border-slate-700 dark:bg-slate-900">
      <h3 className="font-bold text-slate-900 dark:text-slate-100">{t("Λιγότερα φαρμακεία", "Fewer pharmacies")}</h3>
      <p className="text-slate-500">{t("Μειώνονται μόνο θέσεις που δεν έχουν ενεργοποιηθεί, από την επόμενη ανανέωση. Για ενεργό φαρμακείο επικοινωνήστε μαζί μας.", "Only non-activated slots, from the next renewal. For an active pharmacy please contact us.")}</p>
      {net.pending_count ? <p className="text-amber-700">{t(`Προγραμματισμένο: ${net.pending_count} φαρμακεία από την ανανέωση.`, `Scheduled: ${net.pending_count} pharmacies from renewal.`)}</p> : null}
      <div className="flex items-center gap-2">
        <input type="number" min={min} max={net.count - 1} value={n} onChange={(e) => setN(Math.max(min, Math.min(net.count - 1, Number(e.target.value) || min)))} className="w-24 rounded-lg border border-slate-300 px-3 py-2 dark:border-slate-600 dark:bg-slate-800" />
        <button type="button" onClick={save} className="rounded-lg border border-slate-300 px-4 py-2 font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-200">{t("Από την ανανέωση", "From renewal")}</button>
      </div>
    </div>
  );
}
