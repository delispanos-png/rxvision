"use client";

/* Adminpanel → καρτέλα ΕΛΛΗΝΙΚΟΥ φαρμακείου: σύνδεση με το SoftOne ERP του φαρμακείου.
   Ροή (προδιαγραφή API §3.2): διάλεξε σύνδεση ERP → «Φόρτωση επιλογών» (get_params) → εταιρεία →
   υποκατάστημα + αποθήκη → Αποθήκευση (ελέγχεται με το ίδιο το ERP) → πλήρης πρώτη λήψη στο παρασκήνιο.
   Backend: api/v1/routers/admin.py (erp_tenant_*) · services/softone_erp.py */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { adminApi } from "@/lib/adminClient";
import { appAlert, appConfirm } from "@/store/dialogStore";
import { fmtDateTime, fmtNum } from "@/lib/formatters";

export const ERP_ERR: Record<string, string> = {
  login: "Το ERP απέρριψε την είσοδο (χρήστης, κωδικός, appId, REFID ή εταιρεία/υποκατάστημα).",
  setup_company: "Η εταιρεία ή το υποκατάστημα δεν υπάρχει ή είναι ανενεργό στο ERP — ξανακάνε την επιλογή.",
  setup_whouse: "Η αποθήκη δεν υπάρχει ή είναι ανενεργή στο ERP — ξανακάνε την επιλογή.",
  bad_timestamp: "Λάθος μορφή ημερομηνίας προς το ERP.", erp: "Σφάλμα του ERP — ξαναδοκιμάζει μόνο του.",
  network: "Δεν απαντά το ERP (δίκτυο) — ξαναδοκιμάζει μόνο του.", server: "Σφάλμα διακομιστή του ERP — ξαναδοκιμάζει μόνο του.",
  not_configured: "Η σύνδεση ERP δεν υπάρχει.", not_linked: "Το φαρμακείο δεν είναι συνδεδεμένο.",
  busy: "Τρέχει ήδη συγχρονισμός σε αυτό το ERP.",
  bad_domain: "Το domain είναι μόνο το πρώτο κομμάτι (π.χ. «dokoshome» για dokoshome.oncloud.gr).",
  bad_setup: "Εταιρεία και υποκατάστημα ρύθμισης πρέπει να είναι αριθμοί.",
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
  whouse?: number; whouse_name?: string; enabled?: boolean; last_ok_at?: string | null; last_run_at?: string | null;
  running_since?: string | null; last_result?: Res; items_last_sync?: string | null; stocks_full_at?: string | null };
type Params = { companies: { company: number; name: string; branches: { branch: number; name: string }[]; whouses: { whouse: number; name: string }[] }[] };

export function SoftOneErpBox({ tenantId }: { tenantId: string }) {
  const qc = useQueryClient();
  const base = `/admin/tenants/${encodeURIComponent(tenantId)}/softone-erp`;
  const key = ["admin", "softone-erp-tenant", tenantId];
  const q = useQuery({ queryKey: key, queryFn: () => adminApi<{ state: St; connections: { id: string; name: string; domain: string }[] }>(base), refetchInterval: 30_000 });
  const [setup, setSetup] = useState(false);
  const [conn, setConn] = useState("");
  const [params, setParams] = useState<Params | null>(null);
  const [company, setCompany] = useState<number | "">("");
  const [branch, setBranch] = useState<number | "">("");
  const [whouse, setWhouse] = useState<number | "">("");
  const [busy, setBusy] = useState(false);
  const reload = () => qc.invalidateQueries({ queryKey: key });
  const st = q.data?.state ?? {};
  const linked = !!st.connection_id;
  const comp = params?.companies.find((c) => c.company === company);

  async function run<T>(fn: () => Promise<T>) {
    setBusy(true);
    try { return await fn(); } catch (e) { appAlert(erpErr(e)); return undefined; } finally { setBusy(false); }
  }
  async function loadParams() {
    const p = await run(() => adminApi<Params>(`${base}/params`, { method: "POST", body: JSON.stringify({ connection_id: conn }) }));
    if (p) { setParams(p); setCompany(""); setBranch(""); setWhouse(""); }
  }
  async function saveLink() {
    const r = await run(() => adminApi(base, { method: "PUT", body: JSON.stringify({ connection_id: conn, company, branch, whouse }) }));
    if (r) { setSetup(false); setParams(null); reload(); appAlert("Αποθηκεύτηκε. Η πρώτη πλήρης λήψη ειδών και αποθέματος ξεκίνησε στο παρασκήνιο."); }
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
  function startSetup() {
    setConn(st.connection_id ?? q.data?.connections[0]?.id ?? ""); setParams(null); setSetup(true);
  }

  const r = st.last_result;
  const sel = "rounded-lg border border-slate-300 px-2 py-1 text-xs";
  const btn = "rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 disabled:opacity-50";
  return (
    <div className="rounded-lg border border-slate-200 p-3 text-sm">
      <div className="mb-1 font-medium text-slate-700">Γέφυρα SoftOne ERP (είδη · τιμές · απόθεμα · πωλήσεις)</div>
      {!q.data ? <div className="text-slate-400">…</div> : (
        <div className="space-y-2 text-slate-600">
          {linked ? (
            <div>
              {st.company_name ?? st.company} · {st.branch_name ?? st.branch} · αποθήκη <b>{st.whouse_name ?? st.whouse}</b>
              {" · "}{st.enabled ? <span className="text-emerald-700">ενεργός συγχρονισμός (κάθε 5′)</span> : <span className="text-amber-700">σε παύση</span>}
            </div>
          ) : <div className="text-slate-400">Δεν έχει συνδεθεί.</div>}

          {!setup && (
            <div className="flex flex-wrap gap-2">
              <button disabled={busy || (q.data.connections.length === 0)} onClick={startSetup} className={btn}>{linked ? "Αλλαγή επιλογής" : "Σύνδεση με SoftOne"}</button>
              {linked && <>
                <button disabled={busy || !!st.running_since} onClick={() => sync(false)} className={btn}>Συγχρονισμός τώρα</button>
                <button disabled={busy || !!st.running_since} onClick={() => sync(true)} className={btn}>Πλήρης λήψη</button>
                <button disabled={busy} onClick={toggle} className={btn}>{st.enabled ? "Παύση" : "Συνέχιση"}</button>
                <button disabled={busy} onClick={unlink} className={`${btn} text-rose-700`}>Αποσύνδεση</button>
              </>}
              {q.data.connections.length === 0 && <span className="text-xs text-slate-400">Πρώτα πρόσθεσε σύνδεση στο «SoftOne ERP φαρμακείων».</span>}
            </div>
          )}

          {setup && (
            <div className="space-y-2 rounded-lg bg-slate-50 p-2">
              <div className="flex flex-wrap items-center gap-2">
                <select value={conn} onChange={(e) => { setConn(e.target.value); setParams(null); }} className={sel}>
                  {q.data.connections.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.domain})</option>)}
                </select>
                <button disabled={busy || !conn} onClick={loadParams} className={btn}>Φόρτωση επιλογών</button>
                <button disabled={busy} onClick={() => setSetup(false)} className={btn}>Άκυρο</button>
              </div>
              {params && (
                <div className="flex flex-wrap items-center gap-2">
                  <select value={company} onChange={(e) => { setCompany(e.target.value ? +e.target.value : ""); setBranch(""); setWhouse(""); }} className={sel}>
                    <option value="">— εταιρεία —</option>
                    {params.companies.map((c) => <option key={c.company} value={c.company}>{c.name} ({c.company})</option>)}
                  </select>
                  <select disabled={!comp} value={branch} onChange={(e) => setBranch(e.target.value ? +e.target.value : "")} className={sel}>
                    <option value="">— υποκατάστημα —</option>
                    {(comp?.branches ?? []).map((b) => <option key={b.branch} value={b.branch}>{b.name} ({b.branch})</option>)}
                  </select>
                  <select disabled={!comp} value={whouse} onChange={(e) => setWhouse(e.target.value ? +e.target.value : "")} className={sel}>
                    <option value="">— αποθήκη —</option>
                    {(comp?.whouses ?? []).map((w) => <option key={w.whouse} value={w.whouse}>{w.name} ({w.whouse})</option>)}
                  </select>
                  <button disabled={busy || company === "" || branch === "" || whouse === ""} onClick={saveLink}
                    className="rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50">Αποθήκευση</button>
                </div>
              )}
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
