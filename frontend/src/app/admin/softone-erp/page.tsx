"use client";

/* Adminpanel → «SoftOne ERP φαρμακείων»: οι εγκαταστάσεις SoftOne (domain + στοιχεία εισόδου) από τις
   οποίες τα ελληνικά φαρμακεία παίρνουν είδη και απόθεμα. Μία σύνδεση εξυπηρετεί όσα φαρμακεία έχει το
   ERP· η επιλογή εταιρείας/υποκαταστήματος/αποθήκης γίνεται στην καρτέλα κάθε φαρμακείου.
   Ο κωδικός γράφεται μόνο (κρυπτογραφημένος) και δεν εμφανίζεται ποτέ ξανά.
   Backend: api/v1/routers/admin.py (erp_connection_*) · services/softone_erp.py */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { PlugZap, Plus } from "lucide-react";
import { adminApi } from "@/lib/adminClient";
import { appAlert, appConfirm } from "@/store/dialogStore";
import { fmtDateTime } from "@/lib/formatters";
import { ERP_ERR, erpErr } from "@/components/admin/SoftOneErpBox";

type Conn = { id: string; name: string; domain: string; username: string; app_id: string; refid: string;
  setup_company: number; setup_branch: number; has_password: boolean; updated_at?: string | null; tenants: number };
type Form = { name: string; domain: string; username: string; password: string; app_id: string; refid: string;
  setup_company: string; setup_branch: string };

const EMPTY: Form = { name: "", domain: "", username: "", password: "", app_id: "", refid: "", setup_company: "", setup_branch: "" };
export default function SoftOneErpPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["admin", "softone-erp"], queryFn: () => adminApi<{ items: Conn[] }>("/admin/softone-erp/connections") });
  const [edit, setEdit] = useState<{ id: string | null; f: Form } | null>(null);
  const [busy, setBusy] = useState(false);
  const reload = () => qc.invalidateQueries({ queryKey: ["admin", "softone-erp"] });

  async function save() {
    if (!edit) return;
    setBusy(true);
    try {
      const { id, f } = edit;
      await adminApi(id ? `/admin/softone-erp/connections/${id}` : "/admin/softone-erp/connections", {
        method: id ? "PUT" : "POST",
        body: JSON.stringify({ ...f, password: f.password || null, setup_company: Number(f.setup_company), setup_branch: Number(f.setup_branch) }) });
      setEdit(null); reload();
    } catch (e) { appAlert(erpErr(e)); }
    finally { setBusy(false); }
  }
  async function test(c: Conn) {
    setBusy(true);
    try {
      const r = await adminApi<{ ok: boolean; error?: string; detail?: string; companies?: number; whouses?: number }>(`/admin/softone-erp/connections/${c.id}/test`, { method: "POST" });
      appAlert(r.ok ? `✓ Συνδέθηκε: ${r.companies} εταιρείες, ${r.whouses} αποθήκες.` : `✖ ${ERP_ERR[r.error || ""] || r.error}${r.detail ? `\n${r.detail}` : ""}`);
    } finally { setBusy(false); }
  }
  async function del(c: Conn) {
    if (!(await appConfirm(`Διαγραφή της σύνδεσης «${c.name}»;`, { danger: true, confirmText: "Διαγραφή" }))) return;
    try { await adminApi(`/admin/softone-erp/connections/${c.id}`, { method: "DELETE" }); reload(); }
    catch (e) { appAlert(erpErr(e)); }
  }

  const inp = "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm";
  const btn = "rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-50";
  const F = (k: keyof Form, label: string, props: Record<string, unknown> = {}) => (
    <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{label}</span>
      <input value={edit!.f[k]} onChange={(e) => setEdit((s) => s && { ...s, f: { ...s.f, [k]: e.target.value } })}
        autoComplete="off" spellCheck={false} className={inp} {...props} /></label>
  );
  return (
    <div className="w-full space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-800"><PlugZap className="h-6 w-6 text-brand-600" /> SoftOne ERP φαρμακείων</h1>
          <p className="text-sm text-slate-500">Τα φαρμακεία με SoftOne παίρνουν από εκεί είδη, τιμές και απόθεμα (μόνο ανάγνωση, κάθε 5′· πλήρες απόθεμα τη νύχτα).
            Εδώ καταχωρείς την εγκατάσταση ERP· η επιλογή εταιρείας/αποθήκης γίνεται στην καρτέλα του φαρμακείου.</p>
        </div>
        <button onClick={() => setEdit({ id: null, f: EMPTY })} className="inline-flex items-center gap-1.5 rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"><Plus className="h-4 w-4" /> Νέα σύνδεση</button>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs text-slate-500"><tr>
            <th className="px-3 py-2">Όνομα</th><th className="px-3 py-2">Domain</th><th className="px-3 py-2">Χρήστης</th>
            <th className="px-3 py-2">Ρύθμιση (εταιρεία/υποκ.)</th><th className="px-3 py-2">Φαρμακεία</th><th className="px-3 py-2">Ενημέρωση</th><th className="px-3 py-2" />
          </tr></thead>
          <tbody>
            {(q.data?.items ?? []).map((c) => (
              <tr key={c.id} className="border-t border-slate-100">
                <td className="px-3 py-2 font-medium text-slate-800">{c.name}</td>
                <td className="px-3 py-2 font-mono text-xs">{c.domain}.oncloud.gr</td>
                <td className="px-3 py-2">{c.username}{!c.has_password && <span className="ml-1 text-rose-600">(χωρίς κωδικό)</span>}</td>
                <td className="px-3 py-2">{c.setup_company} / {c.setup_branch}</td>
                <td className="px-3 py-2">{c.tenants}</td>
                <td className="px-3 py-2 text-xs text-slate-500">{c.updated_at ? fmtDateTime(c.updated_at) : "—"}</td>
                <td className="px-3 py-2"><div className="flex justify-end gap-2">
                  <button disabled={busy} onClick={() => test(c)} className={btn}>Δοκιμή</button>
                  <button disabled={busy} onClick={() => setEdit({ id: c.id, f: { name: c.name, domain: c.domain, username: c.username, password: "", app_id: c.app_id, refid: c.refid, setup_company: String(c.setup_company), setup_branch: String(c.setup_branch) } })} className={btn}>Επεξεργασία</button>
                  <button disabled={busy || c.tenants > 0} onClick={() => del(c)} className={`${btn} text-rose-700`}>Διαγραφή</button>
                </div></td>
              </tr>
            ))}
            {q.data && q.data.items.length === 0 && <tr><td colSpan={7} className="px-3 py-6 text-center text-slate-400">Καμία σύνδεση ακόμη.</td></tr>}
          </tbody>
        </table>
      </div>

      {edit && (
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <div className="mb-3 text-sm font-semibold text-slate-700">{edit.id ? "Επεξεργασία σύνδεσης" : "Νέα σύνδεση ERP"}</div>
          <p className="mb-3 text-xs text-slate-500">Τα στοιχεία τα δίνει ο διαχειριστής του ERP και είναι ίδια για όλα τα φαρμακεία του. Η «εταιρεία/υποκατάστημα ρύθμισης» είναι μία στην οποία μπορεί να μπει ο χρήστης (συνήθως η κύρια) — χρησιμοποιείται μόνο για τη λίστα επιλογών.</p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {F("name", "Όνομα (για εμάς)")}
            {F("domain", "Domain (…oncloud.gr)", { placeholder: "π.χ. dokoshome" })}
            {F("username", "Χρήστης")}
            {F("password", edit.id ? "Κωδικός (κενό = ίδιος)" : "Κωδικός", { type: "password" })}
            {F("app_id", "appId")}
            {F("refid", "REFID")}
            {F("setup_company", "Εταιρεία ρύθμισης", { inputMode: "numeric" })}
            {F("setup_branch", "Υποκατάστημα ρύθμισης", { inputMode: "numeric" })}
          </div>
          <div className="mt-3 flex gap-2">
            <button disabled={busy} onClick={save} className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50">Αποθήκευση</button>
            <button disabled={busy} onClick={() => setEdit(null)} className="rounded-lg border border-slate-300 px-4 py-2 text-sm">Άκυρο</button>
          </div>
        </div>
      )}
    </div>
  );
}
