"use client";

/* Δίκτυο φαρμακείων — κονσόλα του owner (Φάση 1, 01/12/2026).
   Η εγγραφή πλήρωσε για N φαρμακεία· εδώ ο owner ενεργοποιεί ένα-ένα τα υπόλοιπα (όνομα/διεύθυνση) και
   μετά μπαίνει σε καθένα για κωδικούς ΗΔΥΚΑ και χρήστες, από τις ΙΔΙΕΣ σελίδες που έχει κάθε φαρμακείο.
   Η απομόνωση δεν αλλάζει: ένα token = ένα φαρμακείο (εναλλαγή μέσω /auth/select-tenant). */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, CheckCircle2, Clock, KeyRound, Loader2, Plus, Users } from "lucide-react";
import { api, ApiError } from "@/lib/apiClient";
import { appAlert } from "@/store/dialogStore";
import { useT } from "@/store/prefStore";
import { fmtDate } from "@/lib/formatters";

type Declared = { afm?: string; name?: string; title?: string; address?: string; city?: string; postal_code?: string };
type Slot = { n: number; tenant_id: string | null; status: string; name?: string | null; address?: string; afm?: string | null; declared?: Declared | null;
  hdika_connected: boolean; users: number; head: boolean };
type Net = { id: string; count: number; active: number; afm_mode?: string; billing_mode?: string; slots: Slot[]; manage: boolean; member: boolean;
  plan_name?: string; billing_cycle?: string; current_period_end?: string; current_tenant_id?: string; head?: boolean };

const inp = "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-brand-500 focus:outline-none dark:border-slate-600 dark:bg-slate-800";

export default function NetworkPage() {
  const t = useT();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["network"], queryFn: () => api<{ network: Net | null }>("/network") });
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
  if (!net) return <p className="text-sm text-slate-500">{t("Το φαρμακείο δεν ανήκει σε δίκτυο φαρμακείων.", "This pharmacy is not part of a pharmacy network.")}</p>;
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
    </div>
  );
}
