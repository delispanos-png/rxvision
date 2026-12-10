"use client";

/* Adminpanel → καρτέλα ΕΛΛΗΝΙΚΟΥ φαρμακείου (μέσα στο «Εμπορικό πρόγραμμα» όταν είναι SoftOne).
   Ο admin ΜΟΝΟ αναθέτει ποια εγκατάσταση ERP ανήκει στο φαρμακείο. Εταιρεία/υποκατάστημα, αποθήκες (μία ή
   περισσότερες) και τι συγχρονίζεται τα ρυθμίζει ο ΦΑΡΜΑΚΟΠΟΙΟΣ από τις Ρυθμίσεις → Εμπορικό πρόγραμμα
   (απόφαση ιδιοκτήτη 10/12/2026). Εδώ: κατάσταση, συγχρονισμός, παύση, αποσύνδεση.
   Backend: api/v1/routers/admin.py (erp_tenant_*) · services/softone_erp.py */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { adminApi } from "@/lib/adminClient";
import { appAlert, appConfirm } from "@/store/dialogStore";
import { fmtDateTime, fmtNum } from "@/lib/formatters";

export const ERP_ERR: Record<string, string> = {
  login: "Το ERP απέρριψε την είσοδο (χρήστης, κωδικός, appId ή REFID).",
  setup_company: "Η εταιρεία ή το υποκατάστημα δεν υπάρχει ή είναι ανενεργό στο ERP — ο φαρμακοποιός πρέπει να ξανακάνει τη ρύθμιση.",
  setup_whouse: "Κάποια αποθήκη δεν υπάρχει ή είναι ανενεργή στο ERP — ο φαρμακοποιός πρέπει να ξανακάνει τη ρύθμιση.",
  bad_timestamp: "Λάθος μορφή ημερομηνίας προς το ERP.", erp: "Σφάλμα του ERP — ξαναδοκιμάζει μόνο του.",
  network: "Δεν απαντά το ERP (δίκτυο) — ξαναδοκιμάζει μόνο του.", server: "Σφάλμα διακομιστή του ERP — ξαναδοκιμάζει μόνο του.",
  not_configured: "Η σύνδεση ERP δεν υπάρχει.", not_linked: "Το φαρμακείο δεν είναι συνδεδεμένο.",
  not_set_up: "Ο φαρμακοποιός δεν έχει κάνει ακόμη τη ρύθμιση (Ρυθμίσεις → Εμπορικό πρόγραμμα).",
  busy: "Τρέχει ήδη συγχρονισμός σε αυτό το ERP.",
  bad_domain: "Το domain είναι μόνο το πρώτο κομμάτι (π.χ. «dokoshome» για dokoshome.oncloud.gr).",
  missing_fields: "Συμπλήρωσε όλα τα πεδία (και κωδικό στη νέα σύνδεση).",
  in_use: "Η σύνδεση χρησιμοποιείται από φαρμακεία — αποσύνδεσέ τα πρώτα.", not_greece: "Μόνο για ελληνικά φαρμακεία.",
};
export const erpErr = (e: unknown): string => {
  const p = (e as { problem?: { detail?: unknown } })?.problem?.detail;
  const code = typeof p === "string" ? p : (p as { error?: string } | undefined)?.error;
  return (code && ERP_ERR[code]) || code || "Αποτυχία.";
};

type Res = { ok?: boolean; error?: string; detail?: string;
  items?: { fetched?: number; added?: number; updated?: number; conflicts?: number; deactivated?: number; full?: boolean };
  stocks?: { fetched?: number; matched?: number; full?: boolean };
  sales?: { ok?: boolean; error?: string; detail?: string; fetched?: number; accepted?: number; updated?: number; removed?: number; backfill?: string } };
type St = { connection_id?: string; company?: number; company_name?: string; branch?: number; branch_name?: string;
  whouses?: number[]; whouse_names?: string[]; whouse_name?: string; sync_items?: boolean; sync_stock?: boolean; sync_sales?: boolean;
  stock_basis?: string; configured_at?: string | null; enabled?: boolean; last_ok_at?: string | null; last_run_at?: string | null;
  running_since?: string | null; last_result?: Res; items_last_sync?: string | null; stocks_full_at?: string | null };

export function SoftOneErpBox({ tenantId }: { tenantId: string }) {
  const qc = useQueryClient();
  const base = `/admin/tenants/${encodeURIComponent(tenantId)}/softone-erp`;
  const key = ["admin", "softone-erp-tenant", tenantId];
  const q = useQuery({ queryKey: key, queryFn: () => adminApi<{ state: St; connections: { id: string; name: string; domain: string }[] }>(base), refetchInterval: 30_000 });
  const [conn, setConn] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const reload = () => qc.invalidateQueries({ queryKey: key });
  const st = q.data?.state ?? {};
  const linked = !!st.connection_id;
  const setUp = st.company != null;
  const pick = conn ?? st.connection_id ?? q.data?.connections[0]?.id ?? "";

  async function run<T>(fn: () => Promise<T>) {
    setBusy(true);
    try { return await fn(); } catch (e) { appAlert(erpErr(e)); return undefined; } finally { setBusy(false); }
  }
  async function assign() {
    if (linked && pick !== st.connection_id && !(await appConfirm("Αλλαγή εγκατάστασης ERP; Η ρύθμιση του φαρμακοποιού σβήνει και θα πρέπει να την ξανακάνει.", { confirmText: "Αλλαγή" }))) return;
    if (await run(() => adminApi(base, { method: "PUT", body: JSON.stringify({ connection_id: pick }) }))) {
      setConn(null); reload();
      appAlert("Ανατέθηκε. Ο φαρμακοποιός ολοκληρώνει τη ρύθμιση από τις Ρυθμίσεις → Εμπορικό πρόγραμμα → «Ρύθμιση συγχρονισμού».");
    }
  }
  async function sync(full: boolean) {
    if (full && !(await appConfirm("Πλήρης λήψη ΟΛΩΝ των ειδών και του αποθέματος ξανά; Τίποτα δεν διπλασιάζεται."))) return;
    if (await run(() => adminApi(`${base}/sync?full=${full}`, { method: "POST" }))) { appAlert("Ξεκίνησε στο παρασκήνιο."); reload(); }
  }
  async function toggle() {
    if (await run(() => adminApi(base, { method: "PATCH", body: JSON.stringify({ enabled: !st.enabled }) }))) reload();
  }
  async function unlink() {
    if (!(await appConfirm("Αποσύνδεση από το SoftOne; Τα είδη μένουν με τις τελευταίες τιμές και το τελευταίο απόθεμα, και ο φαρμακοποιός μπορεί πλέον να τα αλλάζει ο ίδιος.", { danger: true, confirmText: "Αποσύνδεση" }))) return;
    if (await run(() => adminApi(base, { method: "DELETE" }))) reload();
  }

  const r = st.last_result;
  const sel = "rounded-lg border border-slate-300 px-2 py-1 text-xs";
  const btn = "rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-50";
  return (
    <div className="rounded-lg border border-slate-200 p-3 text-sm">
      <div className="mb-1 font-medium text-slate-700">Γέφυρα SoftOne ERP (είδη · τιμές · απόθεμα · πωλήσεις)</div>
      {!q.data ? <div className="text-slate-400">…</div> : (
        <div className="space-y-2 text-slate-600">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-slate-500">Εγκατάσταση ERP:</span>
            <select value={pick} onChange={(e) => setConn(e.target.value)} className={sel}>
              {q.data.connections.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.domain})</option>)}
            </select>
            <button disabled={busy || !pick || pick === st.connection_id} onClick={assign} className={btn}>{linked ? "Αλλαγή" : "Ανάθεση"}</button>
            {q.data.connections.length === 0 && <span className="text-xs text-slate-400">Πρώτα πρόσθεσε σύνδεση στο «SoftOne ERP φαρμακείων».</span>}
          </div>
          {linked && (setUp ? (
            <div className="text-xs">
              Ρύθμιση φαρμακοποιού: {st.company_name ?? st.company} · {st.branch_name ?? st.branch} · αποθήκες <b>{(st.whouse_names ?? [st.whouse_name]).filter(Boolean).join(", ")}</b>
              {" · "}{[st.sync_items !== false && "είδη/τιμές", st.sync_items !== false && st.sync_stock !== false && (st.stock_basis === "stock" ? "φυσικό απόθεμα" : "διαθέσιμο απόθεμα"), st.sync_sales !== false && "πωλήσεις"].filter(Boolean).join(", ")}
              {" · "}{st.enabled ? <span className="text-emerald-700">ενεργός (κάθε 5′)</span> : <span className="text-amber-700">σε παύση</span>}
            </div>
          ) : <div className="text-xs text-amber-700">Ανατέθηκε — αναμένεται η ρύθμιση από τον φαρμακοποιό (Ρυθμίσεις → Εμπορικό πρόγραμμα).</div>)}
          {linked && (
            <div className="flex flex-wrap gap-2">
              <button disabled={busy || !setUp || !!st.running_since} onClick={() => sync(false)} className={btn}>Συγχρονισμός τώρα</button>
              <button disabled={busy || !setUp || !!st.running_since} onClick={() => sync(true)} className={btn}>Πλήρης λήψη</button>
              <button disabled={busy} onClick={toggle} className={btn}>{st.enabled ? "Παύση" : "Συνέχιση"}</button>
              <button disabled={busy} onClick={unlink} className={`${btn} text-rose-700`}>Αποσύνδεση</button>
            </div>
          )}

          {st.running_since && <div className="text-xs text-indigo-700">⏳ Συγχρονισμός σε εξέλιξη από {fmtDateTime(st.running_since)}</div>}
          {r && st.last_run_at && (
            <div className={`text-xs ${r.ok === false ? "text-rose-700" : "text-slate-500"}`}>
              Τελευταίος: {fmtDateTime(st.last_run_at)} · {r.ok === false ? `✖ ${ERP_ERR[r.error || ""] || r.error}${r.detail ? ` (${r.detail})` : ""}`
                : `είδη: ${fmtNum(r.items?.fetched ?? 0)} ήρθαν · ${fmtNum(r.items?.added ?? 0)} νέα · ${fmtNum(r.items?.updated ?? 0)} ενημερώθηκαν${r.items?.conflicts ? ` · ${fmtNum(r.items.conflicts)} συγκρούσεις barcode` : ""}${r.items?.deactivated ? ` · ${fmtNum(r.items.deactivated)} απενεργοποιήθηκαν` : ""} · απόθεμα: ${fmtNum(r.stocks?.matched ?? 0)}${r.items?.full ? " (πλήρης)" : ""}`}
            </div>
          )}
          {r?.sales && (
            <div className={`text-xs ${r.sales.ok === false ? "text-amber-700" : "text-slate-500"}`}>
              Πωλήσεις (get_sales): {r.sales.ok === false
                ? `δεν λήφθηκαν — ${ERP_ERR[r.sales.error || ""] || r.sales.error}${r.sales.detail ? ` (${r.sales.detail})` : ""}. Αν το ERP δεν έχει ακόμη τη get_sales, είναι αναμενόμενο.`
                : `${fmtNum(r.sales.fetched ?? 0)} ήρθαν · ${fmtNum(r.sales.accepted ?? 0)} νέες · ${fmtNum(r.sales.updated ?? 0)} διορθώσεις${r.sales.removed ? ` · ${fmtNum(r.sales.removed)} διαγράφηκαν στο ERP` : ""}${r.sales.backfill && r.sales.backfill !== "done" ? ` · ιστορικό: συνεχίζει από ${r.sales.backfill}` : ""}`}
            </div>
          )}
          {st.stocks_full_at && <div className="text-[11px] text-slate-400">Τελευταίο πλήρες απόθεμα: {fmtDateTime(st.stocks_full_at)}</div>}
        </div>
      )}
    </div>
  );
}
