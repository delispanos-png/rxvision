"use client";

/* Adminpanel → «Εμπορικά προγράμματα»: ο κατάλογος των προγραμμάτων που μπορεί να έχει ένα φαρμακείο
   (SoftOne/PharmacyOne, Ιλύδα, CSA, …). ΟΛΑ συνδέονται μέσω Partner API· το SoftOne έχει επιπλέον
   γέφυρα. Νέο πρόγραμμα = νέα γραμμή εδώ, όχι κώδικας. Η επιλογή ανά φαρμακείο γίνεται στην καρτέλα του.
   Backend: api/v1/routers/admin.py (commercial_system*) · services/commercial_systems.py */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Store } from "lucide-react";
import Link from "next/link";
import { adminApi } from "@/lib/adminClient";
import { appAlert } from "@/store/dialogStore";

type Sys = { id: string; name: string; method: string; free_sales: string; scopes: string[]; instructions: string;
  active: boolean; order: number; tenants?: number };
type Data = { items: Sys[]; scopes: Record<string, string>; default_scopes: string[] };

const ERR: Record<string, string> = {
  bad_id: "Ο κωδικός: λατινικά πεζά, αριθμοί, - ή _ (2–31 χαρακτήρες).", exists: "Υπάρχει ήδη πρόγραμμα με αυτόν τον κωδικό.",
  bad_method: "Η γέφυρα υπάρχει μόνο για το SoftOne· τα υπόλοιπα συνδέονται μέσω API.",
  bad_billing: "Άκυρη χρέωση.", bad_scope: "Μη επιτρεπτό δικαίωμα (τα δεδομένα υγείας δεν δίνονται ποτέ εδώ).",
  missing_name: "Συμπλήρωσε όνομα.",
};

export default function CommercialSystemsPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["admin", "commercial-systems"], queryFn: () => adminApi<Data>("/admin/commercial-systems") });
  const [edit, setEdit] = useState<{ isNew: boolean; s: Sys } | null>(null);
  const [busy, setBusy] = useState(false);

  async function save() {
    if (!edit) return;
    setBusy(true);
    try {
      const { isNew, s } = edit;
      await adminApi(isNew ? "/admin/commercial-systems" : `/admin/commercial-systems/${s.id}`, {
        method: isNew ? "POST" : "PUT", body: JSON.stringify(s) });
      setEdit(null);
      qc.invalidateQueries({ queryKey: ["admin", "commercial-systems"] });
    } catch (e) {
      const d = (e as { problem?: { detail?: unknown } })?.problem?.detail;
      appAlert((typeof d === "string" && ERR[d]) || (typeof d === "string" ? d : "Αποτυχία."));
    } finally { setBusy(false); }
  }
  const set = (p: Partial<Sys>) => setEdit((x) => x && { ...x, s: { ...x.s, ...p } });
  const inp = "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm";
  const btn = "rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-50";

  return (
    <div className="w-full space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-800"><Store className="h-6 w-6 text-brand-600" /> Εμπορικά προγράμματα</h1>
          <p className="text-sm text-slate-500">Ποια εμπορικά προγράμματα υποστηρίζουμε. Όλα συνδέονται μέσω του RxVision API: ο φαρμακοποιός εκδίδει το κλειδί από τις Ρυθμίσεις του
            και το δίνει στην εταιρεία. Το SoftOne έχει επιπλέον γέφυρα (<Link href="/admin/softone-erp" className="underline">συνδέσεις SoftOne</Link>).
            Το πρόγραμμα κάθε φαρμακείου ορίζεται στην καρτέλα του.</p>
        </div>
        <button onClick={() => setEdit({ isNew: true, s: { id: "", name: "", method: "partner_api", free_sales: "charged", scopes: q.data?.default_scopes ?? [], instructions: "", active: true, order: 50 } })}
          className="inline-flex items-center gap-1.5 rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"><Plus className="h-4 w-4" /> Νέο πρόγραμμα</button>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs text-slate-500"><tr>
            <th className="px-3 py-2">Πρόγραμμα</th><th className="px-3 py-2">Σύνδεση</th><th className="px-3 py-2">Ελεύθερες πωλήσεις</th>
            <th className="px-3 py-2">Δικαιώματα κλειδιού</th><th className="px-3 py-2">Φαρμακεία</th><th className="px-3 py-2" />
          </tr></thead>
          <tbody>
            {(q.data?.items ?? []).map((s) => (
              <tr key={s.id} className={`border-t border-slate-100 ${s.active ? "" : "opacity-50"}`}>
                <td className="px-3 py-2"><div className="font-medium text-slate-800">{s.name}</div><div className="font-mono text-[11px] text-slate-400">{s.id}{s.active ? "" : " · ανενεργό"}</div></td>
                <td className="px-3 py-2">API{s.method === "softone_bridge" ? " + γέφυρα SoftOne" : ""}</td>
                <td className="px-3 py-2">{s.free_sales === "free" ? <span className="text-emerald-700">δωρεάν</span> : <span className="text-amber-700">με χρέωση</span>}</td>
                <td className="px-3 py-2 text-xs text-slate-500">{s.scopes.join(", ")}</td>
                <td className="px-3 py-2">{s.tenants ?? 0}</td>
                <td className="px-3 py-2 text-right"><button onClick={() => setEdit({ isNew: false, s })} className={btn}>Επεξεργασία</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {edit && q.data && (
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <div className="mb-3 text-sm font-semibold text-slate-700">{edit.isNew ? "Νέο εμπορικό πρόγραμμα" : `Επεξεργασία: ${edit.s.name}`}</div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">Κωδικός (λατινικά, δεν αλλάζει)</span>
              <input disabled={!edit.isNew} value={edit.s.id} onChange={(e) => set({ id: e.target.value.toLowerCase() })} className={`${inp} disabled:bg-slate-100`} placeholder="π.χ. pharmanet" /></label>
            <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">Όνομα</span>
              <input value={edit.s.name} onChange={(e) => set({ name: e.target.value })} className={inp} /></label>
            <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">Ελεύθερες πωλήσεις</span>
              <select value={edit.s.free_sales} onChange={(e) => set({ free_sales: e.target.value })} className={inp}>
                <option value="free">Δωρεάν</option><option value="charged">Με χρέωση (όταν ενεργοποιηθεί)</option>
              </select></label>
            <label className="flex items-center gap-2 pt-6 text-sm"><input type="checkbox" checked={edit.s.active} onChange={(e) => set({ active: e.target.checked })} /> Ενεργό (επιλέξιμο)</label>
          </div>
          <div className="mt-3">
            <div className="mb-1 text-xs text-slate-500">Δικαιώματα του κλειδιού που θα εκδίδει ο φαρμακοποιός για αυτό το πρόγραμμα</div>
            <div className="flex flex-wrap gap-3">
              {Object.entries(q.data.scopes).map(([k, label]) => (
                <label key={k} className="flex items-center gap-1.5 text-xs" title={label}>
                  <input type="checkbox" checked={edit.s.scopes.includes(k)}
                    onChange={(e) => set({ scopes: e.target.checked ? [...edit.s.scopes, k] : edit.s.scopes.filter((x) => x !== k) })} />
                  <span className="font-mono">{k}</span>
                </label>
              ))}
            </div>
          </div>
          <label className="mt-3 block text-sm"><span className="mb-1 block text-xs text-slate-500">Οδηγίες για τον φαρμακοποιό (τι να κάνει με το κλειδί — π.χ. σε ποιον το στέλνει)</span>
            <textarea rows={3} value={edit.s.instructions} onChange={(e) => set({ instructions: e.target.value })} className={inp} /></label>
          <div className="mt-3 flex gap-2">
            <button disabled={busy} onClick={save} className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50">Αποθήκευση</button>
            <button disabled={busy} onClick={() => setEdit(null)} className="rounded-lg border border-slate-300 px-4 py-2 text-sm">Άκυρο</button>
          </div>
        </div>
      )}
    </div>
  );
}
