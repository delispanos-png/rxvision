"use client";

/* Adminpanel → καρτέλα ΕΛΛΗΝΙΚΟΥ φαρμακείου: «Εμπορικό πρόγραμμα».
   Εδώ ο admin διαλέγει ποιο πρόγραμμα έχει το φαρμακείο (κατάλογος: /admin/commercial-systems).
   ΟΛΑ συνδέονται μέσω Partner API — το κλειδί το εκδίδει ο φαρμακοποιός (Ρυθμίσεις → Εμπορικό πρόγραμμα).
   Το SoftOne έχει ΕΠΙΠΛΕΟΝ τη γέφυρα (SoftOneErpBox).
   Backend: api/v1/routers/admin.py (tenant_commercial_system*) · services/commercial_systems.py */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { adminApi } from "@/lib/adminClient";
import { appAlert, appConfirm } from "@/store/dialogStore";
import { fmtDateTime, fmtNum } from "@/lib/formatters";
import { SoftOneErpBox } from "@/components/admin/SoftOneErpBox";

type Sys = { id: string; name: string; method: string; free_sales: string; active: boolean };
type Key = { name: string; prefix: string; last_used_at: string | null; calls: number; revoked: boolean; expired: boolean };
type Data = { system_id: string | null; systems: Sys[]; keys: Key[] };

const ERR: Record<string, string> = {
  softone_linked: "Το φαρμακείο είναι συνδεδεμένο με τη γέφυρα SoftOne. Κάνε πρώτα «Αποσύνδεση» στη γέφυρα και μετά άλλαξε πρόγραμμα.",
  unknown_system: "Άγνωστο πρόγραμμα.", not_greece: "Μόνο για ελληνικά φαρμακεία.",
};

export function CommercialSystemBox({ tenantId }: { tenantId: string }) {
  const qc = useQueryClient();
  const base = `/admin/tenants/${encodeURIComponent(tenantId)}/commercial-system`;
  const key = ["admin", "commercial-system-tenant", tenantId];
  const q = useQuery({ queryKey: key, queryFn: () => adminApi<Data>(base) });
  const [pick, setPick] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const cur = q.data?.system_id ?? null;
  const sys = q.data?.systems.find((s) => s.id === cur);
  const value = pick ?? cur ?? "";

  async function save() {
    const next = value || null;
    if (cur && next !== cur && !(await appConfirm("Αλλαγή εμπορικού προγράμματος; Τα είδη που είχε στείλει το προηγούμενο πρόγραμμα μένουν με τις τελευταίες τιμές και ξεκλειδώνουν για τον φαρμακοποιό.", { confirmText: "Αλλαγή" }))) return;
    setBusy(true);
    try {
      await adminApi(base, { method: "PUT", body: JSON.stringify({ system_id: next }) });
      setPick(null);
      await qc.invalidateQueries({ queryKey: key });
    } catch (e) {
      const d = (e as { problem?: { detail?: unknown } })?.problem?.detail;
      appAlert((typeof d === "string" && ERR[d]) || (typeof d === "string" ? d : "Αποτυχία."));
    } finally { setBusy(false); }
  }

  const sel = "rounded-lg border border-slate-300 px-2 py-1 text-xs";
  return (
    <div className="space-y-2 rounded-lg border border-slate-200 p-3 text-sm">
      <div className="font-medium text-slate-700">Εμπορικό πρόγραμμα</div>
      {!q.data ? <div className="text-slate-400">…</div> : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <select value={value} onChange={(e) => setPick(e.target.value)} className={sel}>
              <option value="">— κανένα —</option>
              {q.data.systems.filter((s) => s.active || s.id === cur).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
            <button disabled={busy || value === (cur ?? "")} onClick={save}
              className="rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50">Αποθήκευση</button>
            {sys && <span className="text-xs text-slate-500">
              σύνδεση μέσω API{sys.method === "softone_bridge" ? " + γέφυρα SoftOne" : ""} · ελεύθερες πωλήσεις: {sys.free_sales === "free" ? <b className="text-emerald-700">δωρεάν</b> : <b className="text-amber-700">με χρέωση</b>}
            </span>}
          </div>
          {sys && (
            <div className="text-xs text-slate-500">
              {q.data.keys.length === 0
                ? "Ο φαρμακοποιός δεν έχει εκδώσει ακόμη κλειδί για το πρόγραμμα (Ρυθμίσεις → Εμπορικό πρόγραμμα)."
                : q.data.keys.map((k) => (
                  <div key={k.prefix}>🔑 {k.name} · <span className="font-mono">{k.prefix}…</span> · {k.revoked ? "ανακλήθηκε" : k.expired ? "έληξε" : k.last_used_at ? `τελευταία χρήση ${fmtDateTime(k.last_used_at)} (${fmtNum(k.calls)} κλήσεις)` : "δεν έχει χρησιμοποιηθεί"}</div>
                ))}
            </div>
          )}
          {sys?.method === "softone_bridge" && <SoftOneErpBox tenantId={tenantId} />}
        </>
      )}
    </div>
  );
}
