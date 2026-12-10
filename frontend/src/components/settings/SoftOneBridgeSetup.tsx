"use client";

/* Ρυθμίσεις → Εμπορικό πρόγραμμα → γέφυρα SoftOne → «Τι θέλεις να ενημερώνω και πώς» (10/12/2026).
   Ο ΦΑΡΜΑΚΟΠΟΙΟΣ (ή ο εφαρμογέας του) διαλέγει εταιρεία/υποκατάστημα, μία ή περισσότερες αποθήκες και
   τι συγχρονίζεται. Ο admin έχει ορίσει μόνο ΠΟΙΑ εγκατάσταση ERP. Οι επιλογές έρχονται ζωντανά από το ERP.
   Backend: api/v1/routers/commercial_system.py (bridge_*) · services/softone_erp.configure */

import { useEffect, useState } from "react";
import { api } from "@/lib/apiClient";
import { appAlert } from "@/store/dialogStore";
import { useT } from "@/store/prefStore";
import { Modal } from "@/components/ui/Modal";

type Params = { companies: { company: number; name: string; branches: { branch: number; name: string }[]; whouses: { whouse: number; name: string }[] }[];
  current: Current | null };
export type Current = { set_up: boolean; company?: number | null; branch?: number | null; whouses: number[];
  sync_items: boolean; sync_stock: boolean; sync_sales: boolean; stock_basis: string };

export function SoftOneBridgeSetup({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: () => void }) {
  const t = useT();
  const [p, setP] = useState<Params | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [company, setCompany] = useState<number | "">("");
  const [branch, setBranch] = useState<number | "">("");
  const [whs, setWhs] = useState<number[]>([]);
  const [items, setItems] = useState(true);
  const [stock, setStock] = useState(true);
  const [sales, setSales] = useState(true);
  const [basis, setBasis] = useState("available");
  const [busy, setBusy] = useState(false);

  const ERR: Record<string, string> = {
    login: t("Το SoftOne δεν δέχτηκε τη σύνδεση. Επικοινώνησε μαζί μας.", "SoftOne rejected the connection. Contact us."),
    network: t("Το SoftOne δεν απαντά αυτή τη στιγμή. Δοκίμασε σε λίγο.", "SoftOne is not responding. Try again shortly."),
    server: t("Το SoftOne δεν απαντά αυτή τη στιγμή. Δοκίμασε σε λίγο.", "SoftOne is not responding. Try again shortly."),
    setup_company: t("Η εταιρεία ή το υποκατάστημα δεν είναι διαθέσιμα στο SoftOne.", "The company or branch is not available in SoftOne."),
    setup_whouse: t("Κάποια αποθήκη δεν είναι διαθέσιμη στο SoftOne.", "A warehouse is not available in SoftOne."),
    stock_needs_items: t("Για το απόθεμα χρειάζονται και τα είδη.", "Stock needs items too."),
    nothing_selected: t("Διάλεξε τουλάχιστον είδη ή πωλήσεις.", "Pick at least items or sales."),
    not_linked: t("Η σύνδεση με το SoftOne δεν έχει ενεργοποιηθεί ακόμη. Επικοινώνησε μαζί μας.", "The SoftOne connection is not enabled yet. Contact us."),
  };
  const msg = (e: unknown) => {
    const d = (e as { problem?: { detail?: { error?: string } | string } })?.problem?.detail;
    const code = typeof d === "string" ? d : d?.error;
    return (code && ERR[code]) || t("Κάτι πήγε στραβά. Δοκίμασε ξανά.", "Something went wrong. Try again.");
  };

  useEffect(() => {
    if (!open) return;
    setP(null); setErr(null);
    api<Params>("/commercial-system/bridge/options").then((r) => {
      setP(r);
      const c = r.current;
      const one = r.companies.length === 1 ? r.companies[0] : null;
      setCompany(c?.company ?? one?.company ?? "");
      setBranch(c?.branch ?? (one && one.branches.length === 1 ? one.branches[0].branch : ""));
      setWhs(c?.whouses?.length ? c.whouses : (one && one.whouses.length === 1 ? [one.whouses[0].whouse] : []));
      if (c?.set_up) { setItems(c.sync_items); setStock(c.sync_stock); setSales(c.sync_sales); setBasis(c.stock_basis || "available"); }
    }).catch((e) => setErr(msg(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const comp = p?.companies.find((c) => c.company === company);
  const ok = company !== "" && branch !== "" && whs.length > 0 && (items || sales);

  async function save() {
    setBusy(true);
    try {
      await api("/commercial-system/bridge", { method: "PUT", body: JSON.stringify({
        company, branch, whouses: whs, sync_items: items, sync_stock: items && stock, sync_sales: sales, stock_basis: basis }) });
      onSaved();
      appAlert(t("Αποθηκεύτηκε. Η πρώτη λήψη ξεκίνησε και θα ολοκληρωθεί μέσα στα επόμενα λεπτά.", "Saved. The first download has started and will finish within minutes."));
    } catch (e) { appAlert(msg(e)); }
    finally { setBusy(false); }
  }

  const box = "rounded-lg border border-slate-200 p-3 dark:border-slate-700";
  const sel = "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800";
  return (
    <Modal open={open} onClose={onClose} size="lg" title={t("Τι θέλεις να ενημερώνω από το SoftOne;", "What should I update from SoftOne?")}
      footer={<div className="flex justify-end gap-2">
        <button onClick={onClose} className="rounded-lg border border-slate-300 px-4 py-2 text-sm">{t("Άκυρο", "Cancel")}</button>
        <button disabled={!ok || busy || !p} onClick={save} className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">{t("Αποθήκευση", "Save")}</button>
      </div>}>
      {err ? <p className="text-sm text-rose-700">{err}</p> : !p ? <p className="text-sm text-slate-400">{t("Φορτώνω τις επιλογές από το SoftOne…", "Loading options from SoftOne…")}</p> : (
        <div className="space-y-3 text-sm">
          <div className={box}>
            <div className="mb-2 font-semibold">1. {t("Από πού;", "From where?")}</div>
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="block"><span className="mb-1 block text-xs text-slate-500">{t("Εταιρεία", "Company")}</span>
                <select value={company} onChange={(e) => { setCompany(e.target.value ? +e.target.value : ""); setBranch(""); setWhs([]); }} className={sel}>
                  <option value="">—</option>
                  {p.companies.map((c) => <option key={c.company} value={c.company}>{c.name}</option>)}
                </select></label>
              <label className="block"><span className="mb-1 block text-xs text-slate-500">{t("Υποκατάστημα", "Branch")}</span>
                <select disabled={!comp} value={branch} onChange={(e) => setBranch(e.target.value ? +e.target.value : "")} className={sel}>
                  <option value="">—</option>
                  {(comp?.branches ?? []).map((b) => <option key={b.branch} value={b.branch}>{b.name}</option>)}
                </select></label>
            </div>
            {comp && (
              <div className="mt-2">
                <div className="mb-1 text-xs text-slate-500">{t("Αποθήκες (μία ή περισσότερες — το απόθεμα είναι το άθροισμά τους)", "Warehouses (one or more — stock is their sum)")}</div>
                <div className="flex flex-wrap gap-3">
                  {comp.whouses.map((w) => (
                    <label key={w.whouse} className="flex items-center gap-1.5">
                      <input type="checkbox" checked={whs.includes(w.whouse)} onChange={(e) => setWhs(e.target.checked ? [...whs, w.whouse] : whs.filter((x) => x !== w.whouse))} />
                      {w.name}
                    </label>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className={box}>
            <div className="mb-2 font-semibold">2. {t("Τι να ενημερώνω;", "What to update?")}</div>
            <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={items} onChange={(e) => setItems(e.target.checked)} />
              <span><b>{t("Είδη και τιμές", "Items and prices")}</b><span className="block text-xs text-slate-500">{t("Όνομα, λιανική, χονδρική, ΦΠΑ, ενεργό/ανενεργό. Αλλάζουν μόνο στο SoftOne.", "Name, retail, cost, VAT, active. Changed only in SoftOne.")}</span></span></label>
            <label className={`mt-2 flex items-start gap-2 ${items ? "" : "opacity-40"}`}><input type="checkbox" className="mt-1" disabled={!items} checked={items && stock} onChange={(e) => setStock(e.target.checked)} />
              <span><b>{t("Απόθεμα", "Stock")}</b><span className="block text-xs text-slate-500">{t("Αν το αφήσεις κλειστό, το απόθεμα το διαχειρίζεσαι εσύ στο RxVision.", "If off, you manage stock yourself in RxVision.")}</span></span></label>
            <label className="mt-2 flex items-start gap-2"><input type="checkbox" className="mt-1" checked={sales} onChange={(e) => setSales(e.target.checked)} />
              <span><b>{t("Πωλήσεις (αποδείξεις)", "Sales (receipts)")}</b><span className="block text-xs text-slate-500">{t("Για τις «Ελεύθερες πωλήσεις» και τους πόντους πιστότητας από τον πάγκο.", "For «Free sales» and counter loyalty points.")}</span></span></label>
          </div>

          {items && stock && (
            <div className={box}>
              <div className="mb-2 font-semibold">3. {t("Ποιο απόθεμα να δείχνω;", "Which stock to show?")}</div>
              <label className="flex items-start gap-2"><input type="radio" className="mt-1" checked={basis === "available"} onChange={() => setBasis("available")} />
                <span><b>{t("Διαθέσιμο", "Available")}</b> <span className="text-xs text-slate-500">{t("(προτείνεται) — ό,τι έχεις, μείον όσα έχουν δεσμευτεί σε ανοιχτές παραγγελίες", "(recommended) — what you have, minus what is reserved in open orders")}</span></span></label>
              <label className="mt-1 flex items-start gap-2"><input type="radio" className="mt-1" checked={basis === "stock"} onChange={() => setBasis("stock")} />
                <span><b>{t("Φυσικό", "Physical")}</b> <span className="text-xs text-slate-500">{t("— ό,τι υπάρχει στο ράφι, χωρίς να αφαιρούνται οι δεσμεύσεις", "— what is on the shelf, without subtracting reservations")}</span></span></label>
            </div>
          )}
          <p className="text-xs text-slate-500">{t("Το RxVision μόνο διαβάζει από το SoftOne· δεν γράφει ποτέ τίποτα εκεί. Αλλαγή εταιρείας, αποθηκών ή τρόπου ξεκινά πλήρη νέα λήψη.", "RxVision only reads from SoftOne; it never writes there. Changing company, warehouses or basis starts a full re-download.")}</p>
        </div>
      )}
    </Modal>
  );
}
