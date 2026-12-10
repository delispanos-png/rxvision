"use client";

/* Ρυθμίσεις → «Εμπορικό πρόγραμμα». Το πρόγραμμα το ορίζει η RxVision (adminpanel)· εδώ ο φαρμακοποιός
   βλέπει τι ισχύει για το δικό του και εκδίδει το κλειδί σύνδεσης (μόνο τα δικαιώματα του προγράμματος,
   ΠΟΤΕ δεδομένα υγείας). Backend: api/v1/routers/commercial_system.py */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Store, KeyRound, ExternalLink } from "lucide-react";
import { api } from "@/lib/apiClient";
import { fmtDateTime, fmtNum } from "@/lib/formatters";
import { appAlert, appConfirm } from "@/store/dialogStore";
import { useT } from "@/store/prefStore";
import { CopyButton } from "@/components/ui/CopyButton";
import { SoftOneBridgeSetup } from "@/components/settings/SoftOneBridgeSetup";

type Key = { id: string; name: string; prefix: string; created_at: string; expires_at: string | null;
  last_used_at: string | null; calls: number; expired: boolean; revoked: boolean };
type Bridge = { enabled: boolean; set_up: boolean; company_name?: string | null; branch_name?: string | null;
  whouse_names: string[]; sync_items: boolean; sync_stock: boolean; sync_sales: boolean; stock_basis: string;
  last_ok_at?: string | null; ok?: boolean | null; running?: boolean };
type Data = { system: null | { id: string; name: string; method: string; instructions: string;
  scopes: Record<string, string>; free_sales: string }; bridge?: Bridge | null; keys?: Key[]; api_docs?: string };

export default function CommercialSystemPage() {
  const t = useT();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["commercial-system"], queryFn: () => api<Data>("/commercial-system") });
  const [fresh, setFresh] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [setup, setSetup] = useState(false);
  const s = q.data?.system;
  const b = q.data?.bridge;
  const live = (q.data?.keys ?? []).filter((k) => !k.revoked && !k.expired);

  async function issue() {
    if (live.length && !(await appConfirm(t("Υπάρχει ήδη ενεργό κλειδί για το πρόγραμμα. Νέο κλειδί; Το παλιό μένει ενεργό μέχρι να το ανακαλέσεις.", "There is already an active key. Issue a new one? The old one stays active until you revoke it.")))) return;
    setBusy(true);
    try {
      const r = await api<{ key: string }>("/commercial-system/key", { method: "POST" });
      setFresh(r.key);
      qc.invalidateQueries({ queryKey: ["commercial-system"] });
    } catch { appAlert(t("Δεν εκδόθηκε κλειδί. Δοκίμασε ξανά.", "The key was not issued. Try again.")); }
    finally { setBusy(false); }
  }
  async function revoke(k: Key) {
    if (!(await appConfirm(t(`Ανάκληση του κλειδιού ${k.prefix}…; Το πρόγραμμα σταματά αμέσως να επικοινωνεί.`, `Revoke key ${k.prefix}…? The system stops syncing immediately.`), { danger: true }))) return;
    await api(`/api-keys/${k.id}`, { method: "DELETE" }).catch(() => null);
    qc.invalidateQueries({ queryKey: ["commercial-system"] });
  }

  if (!q.data) return <div className="text-sm text-slate-400">…</div>;
  return (
    <div className="w-full max-w-3xl space-y-4">
      <div>
        <h2 className="flex items-center gap-2 text-lg font-semibold text-slate-800 dark:text-slate-100"><Store className="h-5 w-5 text-brand-600" /> {t("Εμπορικό πρόγραμμα", "Commercial system")}</h2>
        <p className="text-sm text-slate-500">{t("Η σύνδεση με το εμπορικό σου πρόγραμμα φέρνει στο RxVision τα είδη, τις τιμές, το απόθεμα και τις ελεύθερες πωλήσεις σου.", "Connecting your commercial system brings your products, prices, stock and free sales into RxVision.")}</p>
      </div>

      {!s ? (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-800/50 dark:text-slate-300">
          {t("Δεν έχει οριστεί ακόμη εμπορικό πρόγραμμα για το φαρμακείο σου. Πες μας ποιο χρησιμοποιείς (από τη Ζωντανή υποστήριξη ή στο τηλέφωνο) και θα το ενεργοποιήσουμε.", "No commercial system is set for your pharmacy yet. Tell us which one you use (Live support or phone) and we will enable it.")}
        </div>
      ) : (
        <>
          <div className="rounded-xl border border-slate-200 p-4 text-sm dark:border-slate-700">
            <div className="text-base font-semibold text-slate-800 dark:text-slate-100">{s.name}</div>
            <div className="mt-1 text-slate-500">{t("Ελεύθερες πωλήσεις", "Free sales")}: {s.free_sales === "free"
              ? <b className="text-emerald-700">{t("περιλαμβάνονται δωρεάν", "included free")}</b>
              : <b className="text-amber-700">{t("πρόσθετη υπηρεσία", "add-on service")}</b>}</div>
            {s.instructions && <p className="mt-2 whitespace-pre-line rounded-lg bg-slate-50 p-2 text-slate-700 dark:bg-slate-800 dark:text-slate-200">{s.instructions}</p>}
          </div>

          {s.method === "softone_bridge" && (
            <div className="rounded-xl border border-indigo-200 bg-indigo-50 p-4 text-sm text-indigo-900 dark:border-indigo-900/50 dark:bg-indigo-950/30 dark:text-indigo-100">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <b>{t("Άμεση σύνδεση με το SoftOne", "Direct SoftOne connection")}</b>
                {b && <button onClick={() => setSetup(true)} className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700">
                  {b.set_up ? t("Αλλαγή ρυθμίσεων", "Change settings") : t("Ρύθμιση συγχρονισμού", "Set up sync")}</button>}
              </div>
              {!b ? <div className="mt-1 text-xs">{t("Η σύνδεση ενεργοποιείται από την RxVision — θα ενημερωθείς μόλις είναι έτοιμη.", "RxVision enables the connection — you will be notified when it is ready.")}</div>
                : !b.set_up ? <div className="mt-1 text-xs">{t("Η σύνδεση είναι έτοιμη. Πάτα «Ρύθμιση συγχρονισμού» και διάλεξε από ποια αποθήκη και τι θέλεις να ενημερώνεται.", "The connection is ready. Press «Set up sync» and choose which warehouse and what to update.")}</div>
                : (
                <div className="mt-1 space-y-0.5 text-xs">
                  <div>{[b.company_name, b.branch_name].filter(Boolean).join(" · ")} · {t("αποθήκες", "warehouses")}: <b>{b.whouse_names.join(", ")}</b></div>
                  <div>{t("Ενημερώνω", "Updating")}: {[b.sync_items && t("είδη και τιμές", "items and prices"),
                    b.sync_items && b.sync_stock && (b.stock_basis === "stock" ? t("φυσικό απόθεμα", "physical stock") : t("διαθέσιμο απόθεμα", "available stock")),
                    b.sync_sales && t("πωλήσεις", "sales")].filter(Boolean).join(" · ")}</div>
                  <div>{b.running ? t("⏳ Συγχρονισμός σε εξέλιξη…", "⏳ Sync in progress…") : b.last_ok_at ? `${t("Τελευταία ενημέρωση", "Last update")}: ${fmtDateTime(b.last_ok_at)}` : t("Η πρώτη λήψη είναι σε εξέλιξη…", "First download in progress…")}
                    {!b.enabled && ` · ${t("σε παύση", "paused")}`}{b.ok === false && ` · ${t("η τελευταία προσπάθεια απέτυχε — ξαναδοκιμάζει μόνη της", "last attempt failed — retrying automatically")}`}</div>
                  <div className="opacity-80">{t("Από εδώ και πέρα το RxVision ενημερώνεται μόνο του, κάθε λίγα λεπτά. Το κλειδί παρακάτω χρειάζεται μόνο αν σου το ζητήσει η εταιρεία του SoftOne.", "From now on RxVision updates by itself every few minutes. The key below is only needed if your SoftOne provider asks for it.")}</div>
                </div>
              )}
            </div>
          )}
          <SoftOneBridgeSetup open={setup} onClose={() => setSetup(false)} onSaved={() => { setSetup(false); qc.invalidateQueries({ queryKey: ["commercial-system"] }); }} />

          <div className="rounded-xl border border-slate-200 p-4 text-sm dark:border-slate-700">
            <div className="mb-1 flex items-center gap-2 font-semibold text-slate-800 dark:text-slate-100"><KeyRound className="h-4 w-4" /> {t(`Κλειδί σύνδεσης για ${s.name}`, `Connection key for ${s.name}`)}</div>
            <p className="text-xs text-slate-500">{t("Δημιούργησε το κλειδί και δώσ' το στην εταιρεία του προγράμματός σου. Το κλειδί επιτρέπει μόνο:", "Create the key and give it to your system provider. The key only allows:")}</p>
            <ul className="mb-2 mt-1 list-disc pl-5 text-xs text-slate-600 dark:text-slate-300">
              {Object.entries(s.scopes).map(([k, label]) => <li key={k}>{label}</li>)}
            </ul>
            <p className="mb-2 text-xs text-slate-500">{t("Δεν δίνει πρόσβαση σε στοιχεία ασθενών ή συνταγών.", "It gives no access to patient or prescription data.")}</p>

            {fresh && (
              <div className="mb-3 rounded-lg border border-emerald-300 bg-emerald-50 p-3 dark:border-emerald-800 dark:bg-emerald-950/30">
                <div className="text-xs font-semibold text-emerald-800 dark:text-emerald-200">{t("Αντέγραψέ το τώρα — δεν θα ξαναεμφανιστεί.", "Copy it now — it will not be shown again.")}</div>
                <div className="mt-1 flex items-center gap-2"><code className="break-all rounded bg-white px-2 py-1 font-mono text-xs dark:bg-slate-900">{fresh}</code><CopyButton value={fresh} /></div>
              </div>
            )}

            <button disabled={busy} onClick={issue} className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50">
              {live.length ? t("Νέο κλειδί", "New key") : t("Δημιουργία κλειδιού", "Create key")}
            </button>
            {q.data.api_docs && <a href={q.data.api_docs} target="_blank" rel="noreferrer" className="ml-3 inline-flex items-center gap-1 text-xs text-brand-700 underline">{t("Τεκμηρίωση για την εταιρεία", "Documentation for the provider")} <ExternalLink className="h-3 w-3" /></a>}

            {(q.data.keys ?? []).length > 0 && (
              <div className="mt-3 divide-y divide-slate-100 rounded-lg border border-slate-100 text-xs dark:divide-slate-800 dark:border-slate-800">
                {(q.data.keys ?? []).map((k) => (
                  <div key={k.id} className={`flex flex-wrap items-center gap-2 px-3 py-2 ${k.revoked || k.expired ? "opacity-50" : ""}`}>
                    <span className="font-mono">{k.prefix}…</span>
                    <span className="text-slate-500">{k.revoked ? t("ανακλήθηκε", "revoked") : k.expired ? t("έληξε", "expired")
                      : k.last_used_at ? `${t("τελευταία επικοινωνία", "last contact")} ${fmtDateTime(k.last_used_at)} · ${fmtNum(k.calls)} ${t("κλήσεις", "calls")}` : t("δεν έχει επικοινωνήσει ακόμη", "no contact yet")}</span>
                    {k.expires_at && !k.revoked && <span className="text-slate-400">{t("λήγει", "expires")} {fmtDateTime(k.expires_at)}</span>}
                    {!k.revoked && !k.expired && <button onClick={() => revoke(k)} className="ml-auto text-rose-700 hover:underline">{t("Ανάκληση", "Revoke")}</button>}
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
