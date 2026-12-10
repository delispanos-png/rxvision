"use client";

import { useState, useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";
import { Warehouse, Plus, ArrowUpDown, History, Pencil, AlertTriangle, CalendarClock, X, PackageX, FileSpreadsheet, Upload, ImagePlus, ZoomIn, ShoppingCart, Ban, Loader2 } from "lucide-react";
import { api, apiUpload, apiBlob, API_BASE, queryKeys } from "@/lib/apiClient";
import { useT } from "@/store/prefStore";
import { useCountry, VAT_OPTIONS } from "@/lib/cy";
import { appAlert, appConfirm } from "@/store/dialogStore";
import { fmtEur, fmtNum } from "@/lib/formatters";
import { DataTable, type Column } from "@/components/tables/DataTable";
import { DateInput } from "@/components/ui/DateInput";
import { CategoryPicker, useCategoryTree } from "@/components/catalog/CategoryPicker";
import { SupplierPhotoCard } from "@/components/catalog/SupplierPhotoCard";

/** Η ΑΠΟΘΗΚΗ είναι βασική για όλους (21/10/2026)· τα στοιχεία ΠΩΛΗΣΗΣ (e-shop) φαίνονται μόνο σε όσους
 *  έχουν το πρόσθετο e-shop (`order_delivery`). Ίδιο /auth/me με το μενού (κοινή cache). */
function useHasShop(): boolean {
  const me = useQuery({ queryKey: queryKeys.me(), queryFn: () => api<{ modules?: Record<string, string> }>("/auth/me") });
  const st = me.data?.modules?.order_delivery;
  return st === "enabled" || st === "trial";
}

const dmyhm = (iso?: string | null) => (iso ? new Date(iso).toLocaleString("el-GR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "");
/** Μικρογραφία που ΔΕΝ βγαίνει «σπασμένη»: αν η εικόνα δεν φορτώσει, δείχνει το κενό εικονίδιο. */
function Thumb({ src }: { src: string }) {
  const [bad, setBad] = useState(false);
  useEffect(() => setBad(false), [src]);
  // ΡΗΤΟ μέγεθος: με h-full μέσα σε grid η εικόνα δεν είχε ορισμένο ύψος → οι ψηλές φωτογραφίες
  // (π.χ. 132×250) έβγαιναν 38×72 και κόβονταν. Τώρα χωρά ΟΛΗ, κεντραρισμένη, σε κάθε αναλογία.
  return bad ? <ImagePlus className="h-4 w-4 text-slate-300" /> : <img src={src} alt="" loading="lazy" onError={() => setBad(true)} className="block h-9 w-9 bg-white object-contain" />;
}

type Item = {
  barcode: string; name: string; type: string; category?: string | null;
  stock_qty: number; min_stock?: number; wholesale_cents?: number; price_cents: number;
  supplier?: string | null; location?: string | null; batch?: string | null; expiry?: string | null;
  active?: boolean; for_sale?: boolean; image_id?: string | null; photo_url?: string | null;
  origin?: string | null; catalog_locked?: boolean;
  /** Κρατική τιμή ΗΔΥΚΑ, όταν διαφέρει από την τιμή του εμπορικού προγράμματος (μόνο ένδειξη). */
  hdika_price_cents?: number | null;
  // SoftOne ERP του φαρμακείου: όνομα/τιμές/ΦΠΑ/απόθεμα/ενεργό έρχονται ΜΟΝΟ από εκεί (κλειδωμένα εδώ)
  erp_mtrl?: number | null; erp_unit?: string | null; erp_source?: string | null; erp_stock_free?: boolean;
  erp_stock?: { stock: number; reserved: number; available: number } | null;
  updated_at?: string | null;   // πότε ενημερώθηκε το είδος (οποιαδήποτε πηγή / προμηθευτής)   // από τον έτοιμο κατάλογο RxVision / κλειδωμένο (έληξε)
  barcodes?: string[]; variants?: Variant[];
  cat1_id?: string | null; cat2_id?: string | null; cat3_id?: string | null;
  // Κύπρος (κατάλογος PharmacyOne): διαδρομή κατηγοριών, μάρκα, ATC, ΦΠΑ, όλοι οι χονδρέμποροι
  cat_path?: string[]; brand?: string | null; atc?: string | null;
  suppliers?: { name: string; code?: string | null; wholesale_cents?: number | null; retail_cents?: number | null; stock?: number | null; offer?: string | null }[];
  vat_rate?: number; price_includes_vat?: boolean; usage_video_url?: string | null;
  // ── πωλησιακά χαρακτηριστικά e-shop (worksheet, όταν «στο e-shop») ──
  description_long?: string | null; discount_pct?: number; featured?: boolean; tags?: string[];
  highlights?: string[]; points_multiplier?: number; sale_starts_at?: string | null; sale_ends_at?: string | null;
};
type Variant = { color?: string | null; size?: string | null; barcode?: string | null; stock_qty?: number };
type Summary = { skus: number; active: number; for_sale: number; units: number; value_cents: number; low: number; expiring: number };
// my_suppliers: μόνο Κύπρος — οι φαρμακαποθήκες του φαρμακείου (null = δεν έχουν οριστεί → δεν δείχνουμε τιμές άλλων)
type ErpStatus = { enabled: boolean; set_up?: boolean; company_name?: string | null; branch_name?: string | null; whouse_names?: string[]; sync_stock?: boolean;
  last_ok_at?: string | null; last_run_at?: string | null; ok?: boolean | null; error?: string | null };
type WH = { items: Item[]; total: number; summary: Summary; suppliers?: string[]; my_suppliers?: string[] | null; erp?: ErpStatus | null;
  /** Εμπορικό πρόγραμμα του φαρμακείου (adminpanel) — όνομα για τις ενδείξεις κλειδώματος. */
  erp_system?: { id: string; name: string; method: string } | null;
  /** Τον κατάλογο τον ορίζει το εμπορικό πρόγραμμα: νέα είδη μπαίνουν μόνο από εκεί. */
  erp_catalog?: boolean };
/** Είδος που ανήκει στο εμπορικό πρόγραμμα (γέφυρα SoftOne ή μέσω API): όνομα/τιμές/ΦΠΑ/απόθεμα κλειδωμένα. */
const erpOwned = (r: Item) => r.erp_mtrl != null || !!r.erp_source;
/** Το ΑΠΟΘΕΜΑ το ορίζει το πρόγραμμα; Όχι αν ο φαρμακοποιός έκλεισε τον συγχρονισμό αποθέματος. */
const stockOwned = (r: Item) => erpOwned(r) && !r.erp_stock_free;
type Move = { kind: string; qty: number; reason?: string | null; batch?: string | null; expiry?: string | null; new_stock?: number; at: string; by?: string | null };

const typeElMap = (t: (a: string, b: string) => string): Record<string, string> => ({ rx_medicine: t("Συνταγογρ.", "Rx"), otc_medicine: t("ΜΗ.ΣΥ.ΦΑ.", "OTC"), parapharmacy: t("Παραφάρμακο", "Parapharmacy") });
const kindElMap = (t: (a: string, b: string) => string): Record<string, string> => ({ in: t("Παραλαβή", "Receipt"), out: t("Πώληση/Έξοδος", "Sale/Out"), adjust: t("Απογραφή", "Stock count"), waste: t("Απόσυρση", "Write-off") });
const daysTo = (iso?: string | null) => iso ? Math.round((new Date(iso).getTime() - Date.now()) / 86400000) : null;
const dmy = (iso?: string | null) => iso ? iso.split("-").reverse().join("/") : "—";
// περιθώριο επί τιμής ΧΩΡΙΣ ΦΠΑ (η χονδρική είναι χωρίς ΦΠΑ) — ΦΠΑ του είδους (24/13/6%)
const netPrice = (p: Item) => (p.price_includes_vat ?? true) ? p.price_cents / (1 + (p.vat_rate ?? 6) / 100) : p.price_cents;
const margin = (p: Item) => (p.wholesale_cents && p.price_cents) ? Math.round((netPrice(p) - p.wholesale_cents) / netPrice(p) * 100) : null;

export default function WarehousePage() {
  const isCy = useCountry() === "CY";   // Profarm = Έλληνας προμηθευτής → όχι στην Κύπρο
  const hasShop = useHasShop();
  const t = useT();
  const TYPE_EL = typeElMap(t);
  const [q, setQ] = useState(() => { try { return new URLSearchParams(window.location.search).get("q") ?? ""; } catch { return ""; } });
  const [type, setType] = useState("");
  const [low, setLow] = useState(false);
  const [exp, setExp] = useState(false);
  const [inactive, setInactive] = useState(true);
  const [cat1, setCat1] = useState(""); const [cat2, setCat2] = useState(""); const [cat3, setCat3] = useState("");
  const [forSale, setForSale] = useState(""); const [stock, setStock] = useState(""); const [supplier, setSupplier] = useState("");
  const [noImg, setNoImg] = useState(false); const [noCat, setNoCat] = useState(false);
  const [origin, setOrigin] = useState("");   // "" | rxvision | own
  // ?focus=expired|expiring|reorder|dead — από τις κάρτες του Συμβούλου: ΙΔΙΟΣ ορισμός με την κάρτα
  const [focus, setFocus] = useState(() => { try { return new URLSearchParams(window.location.search).get("focus") ?? ""; } catch { return ""; } });
  const { data: catTree } = useCategoryTree();
  const cats = catTree?.items ?? [];
  const catOpts = (level: number, parent: string) => cats.filter((c) => c.level === level && (level === 1 || c.parent_id === parent));
  const [move, setMove] = useState<Item | null>(null);
  const [edit, setEdit] = useState<Item | null>(null);
  const [hist, setHist] = useState<Item | null>(null);
  const [imp, setImp] = useState(false);
  const [page, setPage] = useState(1);
  const PAGE = 100;
  useEffect(() => { setPage(1); }, [q, type, low, exp, inactive, cat1, cat2, cat3, forSale, stock, supplier, noImg, noCat, focus, origin]);

  const list = useQuery({
    queryKey: ["warehouse", q, type, low, exp, inactive, cat1, cat2, cat3, forSale, stock, supplier, noImg, noCat, focus, origin, page],
    queryFn: () => {
      const p = new URLSearchParams({ q, type, low_stock: String(low), expiring: String(exp), include_inactive: String(inactive), page: String(page), page_size: String(PAGE) });
      if (cat1) p.set("cat1", cat1); if (cat2) p.set("cat2", cat2); if (cat3) p.set("cat3", cat3);
      if (forSale) p.set("for_sale", forSale === "yes" ? "true" : "false");
      if (stock) p.set("stock", stock);
      if (focus) p.set("focus", focus);
      if (supplier) p.set("supplier", supplier);
      if (noImg) p.set("no_image", "true"); if (noCat) p.set("no_category", "true");
      if (origin) p.set("origin", origin);
      return api<WH>(`/catalog/warehouse?${p.toString()}`);
    },
    retry: false,
  });
  const sysName = list.data?.erp_system?.name || "SoftOne";
  const total = list.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE));
  const s = list.data?.summary;

  const anyFilter = !!(q || type || low || exp || cat1 || cat2 || cat3 || forSale || stock || supplier || noImg || noCat);
  const [bulkBusy, setBulkBusy] = useState(false);
  const filterBody = () => ({
    q, type: type || null, cat1: cat1 || null, cat2: cat2 || null, cat3: cat3 || null,
    for_sale: forSale ? forSale === "yes" : null, stock: stock || null,
    supplier: supplier || null, no_image: noImg, no_category: noCat, origin: origin || null,
    low_stock: low, expiring: exp, include_inactive: inactive,
  });

  /** Μαζική αλλαγή: ΠΑΝΤΑ προεπισκόπηση πρώτα, και το κουμπί λέει τον ΠΡΑΓΜΑΤΙΚΟ αριθμό.
   *  Με 41.000 είδη, μια μαζική ενέργεια χωρίς νούμερο είναι στοίχημα. */
  async function bulk(value: boolean) {
    setBulkBusy(true);
    try {
      const p = await api<{ total: number; already_on: number; already_off: number; blocked_no_category: number }>(
        "/catalog/warehouse/bulk/preview", { method: "POST", body: JSON.stringify(filterBody()) });
      const willChange = value ? p.already_off - p.blocked_no_category : p.already_on;
      if (willChange <= 0) {
        appAlert(value
          ? t(`Δεν αλλάζει κάτι — είναι ήδη όλα στο e-shop${p.blocked_no_category ? ` (${p.blocked_no_category} δεν μπορούν: δεν έχουν Κατηγορία 1)` : ""}.`,
               "Nothing to change — they are all already online.")
          : t("Δεν αλλάζει κάτι — κανένα από αυτά δεν πωλείται online.", "Nothing to change — none of these is sold online."));
        return;
      }
      const msg = value
        ? t(`Θα μπουν στο e-shop ${willChange} είδη (από τα ${p.total} του φίλτρου).${p.blocked_no_category ? `\n${p.blocked_no_category} μένουν εκτός γιατί δεν έχουν Κατηγορία 1.` : ""}`,
             `${willChange} items will be sold online (of ${p.total} matched).`)
        : t(`Θα βγουν από το e-shop ${willChange} είδη (από τα ${p.total} του φίλτρου).`,
             `${willChange} items will be removed from the e-shop (of ${p.total} matched).`);
      if (!(await appConfirm(msg, { title: value ? t("Πώληση online", "Sell online") : t("Απόσυρση από e-shop", "Remove from e-shop"),
                                    confirmText: t("Ναι, εφάρμοσέ το", "Yes, apply"), danger: !value }))) return;
      const r = await api<{ changed: number }>("/catalog/warehouse/bulk/for-sale",
        { method: "POST", body: JSON.stringify({ ...filterBody(), for_sale_value: value }) });
      appAlert(t(`Άλλαξαν ${r.changed} είδη.`, `${r.changed} items updated.`));
      list.refetch();
    } catch (e) {
      // Ο λόγος έχει σημασία: «απέτυχε» χωρίς αιτία αφήνει τον φαρμακοποιό να ξαναδοκιμάζει
      // το ίδιο πράγμα. Δείχνουμε τι απάντησε ο server.
      const detail = (e as { problem?: { detail?: string } })?.problem?.detail;
      appAlert(t(`Η μαζική αλλαγή απέτυχε${detail ? `: ${detail}` : ""}.`,
                 `Bulk change failed${detail ? `: ${detail}` : ""}.`));
    } finally { setBulkBusy(false); }
  }

  async function toggle(bc: string, patch: { for_sale?: boolean; active?: boolean }) {
    const r = await api<{ ok: boolean; need_category?: boolean; error?: string; message?: string }>("/catalog/warehouse/flags", { method: "POST", body: JSON.stringify({ barcode: bc, ...patch }) }).catch(() => ({ ok: false, need_category: false } as { ok: boolean; need_category?: boolean; error?: string; message?: string }));
    if (!r.ok && r.error === "catalog_locked") { await appAlert(r.message || t("Κλειδωμένο είδος έτοιμου καταλόγου.", "Locked ready-catalog item.")); return; }
    if (!r.ok && r.error === "erp_managed") { await appAlert(t(`Το είδος έρχεται από το ${sysName}: ενεργό/ανενεργό ορίζεται εκεί.`, `This item comes from ${sysName}: active/inactive is set there.`)); return; }
    if (!r.ok && r.need_category) { await appAlert(t("Όρισε πρώτα Κατηγορία 1 (Επεξεργασία είδους) για να το βάλεις προς πώληση.", "Set Category 1 first (Edit item) to put it on sale.")); return; }
    list.refetch();
  }

  const Toggle = ({ on, label, onClick, tone }: { on: boolean; label: string; onClick: () => void; tone: string }) => (
    <button onClick={onClick} title={label} className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold transition ${on ? tone : "bg-slate-100 text-slate-400 dark:bg-slate-800"}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${on ? "bg-current" : "bg-slate-300"}`} />{label}
    </button>
  );

  const cols: Column<Item>[] = [
    { key: "name", header: t("Είδος", "Item"), render: (r) => {
      const src = r.image_id ? `${API_BASE}/catalog/image/${r.image_id}` : (r.photo_url || "");
      return (
      <div className="flex min-w-0 items-center gap-2.5">
        {/* Μικρογραφία προϊόντος (γρήγορη οπτική αναγνώριση) + hover-zoom για μεγάλη προεπισκόπηση */}
        <div className="group/th relative shrink-0">
          <div className="grid h-10 w-10 place-items-center overflow-hidden rounded-lg border border-slate-200 bg-slate-50 dark:border-slate-700 dark:bg-slate-800">
            {src ? <Thumb src={src} /> : <ImagePlus className="h-4 w-4 text-slate-300" />}
          </div>
          {src && <div className="pointer-events-none absolute left-11 top-0 z-50 hidden h-44 w-44 place-items-center rounded-xl border border-slate-200 bg-white p-2 shadow-2xl group-hover/th:grid dark:border-slate-700 dark:bg-slate-800"><img src={src} alt="" className="block max-h-[10rem] max-w-[10rem] object-contain" /></div>}
        </div>
        {/* Μέγιστο πλάτος: ένα πολύ μακρύ όνομα δεν πρέπει να «σπρώχνει» τον πίνακα έξω από την οθόνη
            (κόβονταν Κατάσταση/ενέργειες σε σελίδες με μακριά ονόματα). Ολόκληρο στο hover. */}
        <div className="min-w-0 max-w-[16rem] sm:max-w-xs lg:max-w-sm 2xl:max-w-xl">
          <div title={r.name || ""} className={`truncate font-medium ${r.active === false ? "text-slate-400 line-through" : "text-slate-800 dark:text-slate-100"}`}>{r.name || "—"}</div>
          <div className="font-mono text-[10px] text-slate-400">{r.barcode}{r.category ? ` · ${r.category}` : ""} · {TYPE_EL[r.type] ?? r.type}
            {(r.barcodes?.length ?? 0) > 0 && <span className="ml-1 rounded bg-slate-100 px-1 text-slate-500 dark:bg-slate-800">+{r.barcodes!.length} bc</span>}
            {(r.variants?.length ?? 0) > 0 && <span className="ml-1 rounded bg-violet-100 px-1 text-violet-600 dark:bg-violet-950/40">{r.variants!.length} {t("εκδοχές", "variants")}</span>}
            {erpOwned(r)
              ? <span className="ml-1 rounded bg-indigo-100 px-1 font-sans font-semibold text-indigo-700 dark:bg-indigo-950/40 dark:text-indigo-300" title={t(`Έρχεται από το ${sysName}: όνομα, τιμές, ΦΠΑ και απόθεμα αλλάζουν εκεί.`, `Comes from ${sysName}: name, prices, VAT and stock are changed there.`)}>{r.erp_mtrl != null ? "SoftOne" : sysName}</span>
              : r.catalog_locked
              ? <span className="ml-1 rounded bg-slate-200 px-1 font-sans font-semibold text-slate-600 dark:bg-slate-700 dark:text-slate-300" title={t("Ανήκει στον Έτοιμο κατάλογο, που έληξε. Ενεργοποίησε ξανά το πρόσθετο για να το χρησιμοποιήσεις.", "Belongs to the expired ready catalog. Re-activate the add-on to use it.")}>🔒 {t("Κλειδωμένο", "Locked")}</span>
              : r.origin === "rxvision" ? <span className="ml-1 rounded bg-sky-100 px-1 font-sans text-sky-700 dark:bg-sky-950/40 dark:text-sky-300" title={t("Από τον Έτοιμο κατάλογο RxVision", "From the RxVision ready catalog")}>RxVision</span>
              : r.origin === "pharmacyone" && <span className="ml-1 rounded bg-sky-100 px-1 font-sans text-sky-700 dark:bg-sky-950/40 dark:text-sky-300" title={t("Από τον κατάλογο της αγοράς της Κύπρου (PharmacyOne)", "From the Cyprus market catalogue (PharmacyOne)")}>PharmacyOne</span>}
          </div>
          {/* Ό,τι άλλο ξέρουμε για το είδος, χωρίς να ανοίξει η επεξεργασία */}
          {((r.cat_path?.length ?? 0) > 1 || typeof r.brand === "string" || r.atc || r.vat_rate != null) && (
            <div className="mt-0.5 flex flex-wrap items-center gap-1 text-[10px] text-slate-500">
              {(r.cat_path?.length ?? 0) > 1 && <span className="truncate" title={r.cat_path!.join(" › ")}>{r.cat_path!.join(" › ")}</span>}
              {typeof r.brand === "string" && r.brand && <span className="rounded bg-amber-50 px-1 text-amber-700 dark:bg-amber-950/30 dark:text-amber-300">{r.brand}</span>}
              {r.atc && <span className="rounded bg-emerald-50 px-1 font-mono text-emerald-700 dark:bg-emerald-950/30 dark:text-emerald-300" title="ATC">{r.atc}</span>}
              {r.vat_rate != null && <span className="rounded bg-slate-100 px-1 dark:bg-slate-800">{t("ΦΠΑ", "VAT")} {r.vat_rate}%</span>}
            </div>
          )}
        </div>
      </div>
      );
    } },
    { key: "stock", header: t("Απόθεμα", "Stock"), align: "right", sortValue: (r) => r.stock_qty, render: (r) => {
      const lowS = (r.min_stock ?? 0) > 0 && r.stock_qty <= (r.min_stock ?? 0);  // χωρίς σημείο αναπαραγγελίας = όχι «χαμηλό»
      return <span className={`inline-flex items-center gap-1 font-semibold ${lowS ? "text-amber-600" : "text-slate-700 dark:text-slate-200"}`}>{lowS && <AlertTriangle className="h-3 w-3" />}{fmtNum(r.stock_qty)}<span className="text-[10px] font-normal text-slate-400">/{r.min_stock ?? 0}</span></span>;
    } },
    { key: "cost", header: t("Κόστος", "Cost"), align: "right", sortValue: (r) => r.wholesale_cents ?? 0, render: (r) => r.wholesale_cents ? fmtEur(r.wholesale_cents) : "—" },
    { key: "price", header: t("Λιανική", "Retail"), align: "right", sortValue: (r) => r.price_cents, render: (r) => <span>{fmtEur(r.price_cents)}{margin(r) != null && <span className="ml-1 text-[10px] text-emerald-600">+{margin(r)}%</span>}
      {r.hdika_price_cents != null && r.hdika_price_cents !== r.price_cents && (
        <span className="block text-[10px] font-semibold text-amber-700" title={t(`Η κρατική τιμή (ΗΔΥΚΑ) είναι ${fmtEur(r.hdika_price_cents)}. Η τιμή έρχεται από το ${sysName}· διόρθωσέ την εκεί.`, `The state price (ΗΔΥΚΑ) is ${fmtEur(r.hdika_price_cents)}. The price comes from ${sysName}; fix it there.`)}>
          ⚠ {t("ΗΔΥΚΑ", "ΗΔΥΚΑ")}: {fmtEur(r.hdika_price_cents)}</span>)}</span> },
    { key: "value", header: t("Αξία", "Value"), align: "right", hideOnMobile: true, sortValue: (r) => r.stock_qty * (r.wholesale_cents ?? 0), render: (r) => <span className="text-slate-500">{fmtEur(r.stock_qty * (r.wholesale_cents ?? 0))}</span> },
    { key: "supplier", header: t("Προμηθευτής / Θέση", "Supplier / Location"), render: (r) => {
      const others = (r.suppliers ?? []).filter((x) => x.name !== r.supplier);
      // Όλοι οι χονδρέμποροι που το διαθέτουν (Κύπρος): χονδρική · απόθεμα · προσφορά — στο hover
      const all = (r.suppliers ?? []).map((x) => `${x.name}${x.code ? ` (${x.code})` : ""}: ${x.wholesale_cents ? fmtEur(x.wholesale_cents) : "—"}${x.stock != null ? ` · ${t("απόθ.", "stock")} ${x.stock}` : ""}${x.offer ? ` · ${x.offer}` : ""}`).join("\n");
      return (
        <div className="max-w-[10rem] text-xs text-slate-500" title={all || undefined}>
          <div className="truncate">{r.supplier || "—"}{others.length > 0 && <span className="ml-1 rounded bg-slate-100 px-1 text-[10px] text-slate-500 dark:bg-slate-800">+{others.length}</span>}</div>
          {r.location && <div className="text-[10px] text-slate-400">📍 {r.location}</div>}
        </div>
      );
    } },
    { key: "expiry", header: t("Λήξη", "Expiry"), hideOnMobile: true, render: (r) => {
      const d = daysTo(r.expiry);
      const near = d != null && d <= 90;
      return r.expiry ? <span className={`inline-flex items-center gap-1 text-xs ${d != null && d < 0 ? "text-rose-600" : near ? "text-amber-600" : "text-slate-500"}`}>{near && <CalendarClock className="h-3 w-3" />}{dmy(r.expiry)}</span> : <span className="text-slate-300">—</span>;
    } },
    { key: "flags", header: t("Κατάσταση", "Status"), render: (r) => (
      <div className="flex flex-col gap-1">
        <Toggle on={r.active !== false} label={t("Ενεργό", "Active")} tone="bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300" onClick={() => toggle(r.barcode, { active: r.active === false })} />
        {hasShop && <Toggle on={!!r.for_sale} label={t("e-shop", "e-shop")} tone="bg-brand-100 text-brand-700 dark:bg-brand-900/50 dark:text-brand-300" onClick={() => toggle(r.barcode, { for_sale: !r.for_sale })} />}
      </div>
    ) },
    { key: "act", header: "", render: (r) => (
      <div className="flex items-center gap-0.5">
        <button onClick={() => stockOwned(r) ? appAlert(t(`Το απόθεμα αυτού του είδους έρχεται από το ${sysName}. Κάνε την κίνηση εκεί και θα φανεί εδώ μόνη της.`, `This item's stock comes from ${sysName}. Record the movement there and it will show here automatically.`)) : setMove(r)} title={t("Κίνηση αποθέματος (εισαγωγή/εξαγωγή)", "Stock movement (in/out)")} className="grid h-7 w-7 place-items-center rounded-lg text-brand-600 hover:bg-brand-50 dark:hover:bg-slate-800"><ArrowUpDown className="h-4 w-4" /></button>
        <button onClick={() => setHist(r)} title={t("Ιστορικό κινήσεων", "Movement history")} className="grid h-7 w-7 place-items-center rounded-lg text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"><History className="h-4 w-4" /></button>
        <button onClick={() => setEdit(r)} title={t("Επεξεργασία", "Edit")} className="grid h-7 w-7 place-items-center rounded-lg text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"><Pencil className="h-4 w-4" /></button>
      </div>
    ) },
  ];

  const kpis = s ? [
    { v: fmtNum(s.skus), l: t("Είδη (SKU)", "SKUs") },
    { v: fmtNum(s.active), l: t("Ενεργά", "Active"), c: "text-emerald-600" },
    ...(hasShop ? [{ v: fmtNum(s.for_sale), l: t("Στο e-shop", "In e-shop"), c: "text-brand-600" }] : []),
    { v: fmtNum(s.units), l: t("Τεμάχια", "Units") },
    { v: fmtEur(s.value_cents), l: t("Αξία αποθέματος", "Inventory value"), c: "text-slate-800 dark:text-slate-100" },
    { v: fmtNum(s.low), l: t("Χαμηλό απόθεμα", "Low stock"), c: s.low ? "text-amber-600" : "text-slate-400" },
    { v: fmtNum(s.expiring), l: t("Λήγοντα (90ημ)", "Expiring (90d)"), c: s.expiring ? "text-rose-600" : "text-slate-400" },
  ] : [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-2 text-xl font-semibold text-slate-800 dark:text-slate-100"><Warehouse className="h-6 w-6 text-brand-600" /> {t("Προϊόντα", "Products")}</div>
          <p className="text-sm text-slate-500">{hasShop
            ? t("Όλα τα προϊόντα του φαρμακείου (αποθήκη + e-shop σε μία ενότητα). Φίλτραρε ανά απόθεμα, κατάσταση e-shop, κατηγορία. Όσα βάλεις «στο e-shop» πωλούνται online.", "All pharmacy products (warehouse + e-shop in one section). Filter by stock, e-shop status, category. Those marked «in e-shop» sell online.")
            : t("Όλα τα προϊόντα του φαρμακείου: τιμές, απόθεμα, κινήσεις, κατηγορίες. Φίλτραρε ανά απόθεμα, κατηγορία, προμηθευτή.", "All pharmacy products: prices, stock, movements, categories. Filter by stock, category, supplier.")}</p>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={() => setImp(true)} className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200"><FileSpreadsheet className="h-4 w-4 text-emerald-600" /> {t("Εισαγωγή Excel/CSV", "Import Excel/CSV")}</button>
          <button onClick={() => list.data?.erp_catalog
            ? appAlert(t(`Τα είδη σου έρχονται από το ${sysName}. Πρόσθεσε το νέο είδος εκεί και θα εμφανιστεί εδώ μόνο του.`, `Your items come from ${sysName}. Add the new item there and it will appear here automatically.`))
            : setEdit({ barcode: "", name: "", type: "parapharmacy", price_cents: 0, stock_qty: 0, active: true, for_sale: false })} className="inline-flex items-center gap-1.5 rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"><Plus className="h-4 w-4" /> {t("Νέο είδος", "New item")}</button>
        </div>
      </div>

      {!isCy && <SupplierPhotoCard />}

      {list.data?.erp && (() => {
        const e = list.data.erp!;
        const bad = e.ok === false;
        return (
          <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border px-3 py-2 text-sm ${bad ? "border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-900/50 dark:bg-rose-950/30 dark:text-rose-200" : "border-indigo-200 bg-indigo-50 text-indigo-900 dark:border-indigo-900/50 dark:bg-indigo-950/30 dark:text-indigo-100"}`}>
            <b>{t("Συνδεδεμένο με SoftOne", "Connected to SoftOne")}</b>
            <span className="text-xs">{[e.company_name, e.branch_name, (e.whouse_names ?? []).join(" + ")].filter(Boolean).join(" · ")}</span>
            <span className="text-xs">{e.last_ok_at ? `${t("Τελευταία ενημέρωση", "Last update")}: ${dmyhm(e.last_ok_at)}` : t("Η πρώτη λήψη είναι σε εξέλιξη…", "First download in progress…")}</span>
            {!e.enabled && <span className="text-xs font-semibold">{t("· σε παύση", "· paused")}</span>}
            {bad && <span className="text-xs font-semibold">{t("· η τελευταία προσπάθεια απέτυχε — ξαναδοκιμάζει μόνο του", "· last attempt failed — retrying automatically")}</span>}
            <span className="w-full text-[11px] opacity-80">{t("Όνομα, τιμές, ΦΠΑ και απόθεμα των ειδών με την ένδειξη SoftOne αλλάζουν στο SoftOne. Εδώ συμπληρώνεις φωτογραφίες, περιγραφές, κατηγορίες και e-shop.", "Name, prices, VAT and stock of items marked SoftOne are changed in SoftOne. Here you add photos, descriptions, categories and e-shop.")}</span>
          </div>
        );
      })()}

      {focus && (() => {
        const label: Record<string, string> = {
          expired: t("ληγμένα με απόθεμα", "expired, in stock"),
          expiring: t("λήγουν μέσα σε 90 ημέρες", "expiring within 90 days"),
          reorder: t("κάτω από το όριο αναπαραγγελίας", "below reorder point"),
          dead: t("ακίνητα 6 μήνες", "no movement for 6 months"),
        };
        return (
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-100">
            {t("Εμφανίζονται:", "Showing:")} <b>{label[focus] ?? focus}</b>
            <span className="text-xs text-amber-700 dark:text-amber-300">{t("— ό,τι μέτρησε ο Σύμβουλος", "— what the Advisor counted")}</span>
            <button onClick={() => { setFocus(""); window.history.replaceState(null, "", "/warehouse"); }} className="ml-auto rounded-full px-2 text-xs font-semibold hover:bg-amber-100 dark:hover:bg-amber-900/40">{t("όλα τα είδη ×", "all items ×")}</button>
          </div>
        );
      })()}

      {/* KPIs */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
        {kpis.map((k) => (
          <div key={k.l} className="rounded-xl border border-slate-200 bg-white px-3 py-2 dark:border-slate-700 dark:bg-slate-900">
            <div className={`text-lg font-extrabold leading-none ${k.c ?? "text-slate-700 dark:text-slate-200"}`}>{k.v}</div>
            <div className="mt-0.5 text-[10px] uppercase tracking-wide text-slate-400">{k.l}</div>
          </div>
        ))}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-white p-2 dark:border-slate-700 dark:bg-slate-900">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("Αναζήτηση όνομα / barcode / προμηθευτή…", "Search name / barcode / supplier…")} className="min-w-[220px] flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800" />
        <select value={type} onChange={(e) => setType(e.target.value)} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800">
          <option value="">{t("Όλοι οι τύποι", "All types")}</option>
          {Object.entries(TYPE_EL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <button onClick={() => setLow((v) => !v)} className={`rounded-lg px-3 py-1.5 text-sm font-medium ${low ? "bg-amber-100 text-amber-700" : "border border-slate-300 text-slate-600 dark:border-slate-600"}`}>⚠ {t("Χαμηλό", "Low")}</button>
        <button onClick={() => setExp((v) => !v)} className={`rounded-lg px-3 py-1.5 text-sm font-medium ${exp ? "bg-rose-100 text-rose-700" : "border border-slate-300 text-slate-600 dark:border-slate-600"}`}>⏱ {t("Λήγοντα", "Expiring")}</button>
        <label className="inline-flex items-center gap-1.5 px-2 text-sm text-slate-600 dark:text-slate-300"><input type="checkbox" checked={inactive} onChange={(e) => setInactive(e.target.checked)} className="h-4 w-4" /> {t("+ ανενεργά", "+ inactive")}</label>
      </div>

      {/* Φίλτρα κατηγορίας (3 επίπεδα) + κατάσταση/προμηθευτής/κενά πεδία */}
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-white p-2 dark:border-slate-700 dark:bg-slate-900">
        {cats.length > 0 && (<>
          <select value={cat1} onChange={(e) => { setCat1(e.target.value); setCat2(""); setCat3(""); }} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800">
            <option value="">{t("🗂️ Κατηγορία 1", "🗂️ Category 1")}</option>
            {catOpts(1, "").map((c) => <option key={c.id} value={c.id}>{c.icon ? `${c.icon} ` : ""}{c.name}</option>)}
          </select>
          <select value={cat2} disabled={!cat1} onChange={(e) => { setCat2(e.target.value); setCat3(""); }} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50 dark:border-slate-600 dark:bg-slate-800">
            <option value="">{t("Κατηγορία 2", "Category 2")}</option>
            {catOpts(2, cat1).map((c) => <option key={c.id} value={c.id}>{c.icon ? `${c.icon} ` : ""}{c.name}</option>)}
          </select>
          <select value={cat3} disabled={!cat2} onChange={(e) => setCat3(e.target.value)} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50 dark:border-slate-600 dark:bg-slate-800">
            <option value="">{t("Κατηγορία 3", "Category 3")}</option>
            {catOpts(3, cat2).map((c) => <option key={c.id} value={c.id}>{c.icon ? `${c.icon} ` : ""}{c.name}</option>)}
          </select>
        </>)}
        <select value={origin} onChange={(e) => setOrigin(e.target.value)} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800">
          <option value="">{t("Προέλευση: όλα", "Origin: all")}</option>
          <option value="own">{t("Δικά μου", "Mine")}</option>
          <option value="rxvision">{t("Από τον κατάλογο RxVision", "From RxVision catalog")}</option>
        </select>
        <select value={stock} onChange={(e) => setStock(e.target.value)} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800">
          <option value="">{t("Απόθεμα: όλα", "Stock: all")}</option>
          <option value="in">{t("Σε απόθεμα", "In stock")}</option>
          <option value="out">{t("Εξαντλημένα", "Out of stock")}</option>
          <option value="low">{t("Χαμηλό", "Low")}</option>
        </select>
        {hasShop && (
        <select value={forSale} onChange={(e) => setForSale(e.target.value)} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800">
          <option value="">{t("Πώληση: όλα", "Sale: all")}</option>
          <option value="yes">{t("Προς πώληση", "For sale")}</option>
          <option value="no">{t("Όχι στο e-shop", "Not in e-shop")}</option>
        </select>
        )}
        {!!(list.data?.suppliers?.length) && (
          <select value={supplier} onChange={(e) => setSupplier(e.target.value)} className="max-w-[12rem] rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800">
            <option value="">{t("Προμηθευτής: όλοι", "Supplier: all")}</option>
            {list.data!.suppliers!.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        )}
        {list.data && list.data.my_suppliers === null && (
          <a href="/cy/reorder" className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-800 hover:bg-amber-100 dark:border-amber-700/60 dark:bg-amber-950/30 dark:text-amber-200">
            🚚 {t("Διάλεξε τις φαρμακαποθήκες σου για να βλέπεις τις τιμές τους", "Choose your wholesalers to see their prices")}
          </a>
        )}
        <button onClick={() => setNoImg((v) => !v)} className={`rounded-lg px-3 py-1.5 text-sm font-medium ${noImg ? "bg-indigo-100 text-indigo-700" : "border border-slate-300 text-slate-600 dark:border-slate-600"}`}>📷 {t("Χωρίς φωτο", "No photo")}</button>
        <button onClick={() => setNoCat((v) => !v)} className={`rounded-lg px-3 py-1.5 text-sm font-medium ${noCat ? "bg-indigo-100 text-indigo-700" : "border border-slate-300 text-slate-600 dark:border-slate-600"}`}>🗂️ {t("Χωρίς κατηγορία", "No category")}</button>
        {(q || type || low || exp || cat1 || forSale || stock || supplier || noImg || noCat) && (
          <button onClick={() => { setQ(""); setType(""); setLow(false); setExp(false); setCat1(""); setCat2(""); setCat3(""); setForSale(""); setStock(""); setSupplier(""); setNoImg(false); setNoCat(false); setOrigin(""); }} className="ml-auto rounded-lg px-3 py-1.5 text-sm font-medium text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-950/30">✕ {t("Καθαρισμός", "Clear")}</button>
        )}
      </div>

      {/* ΜΑΖΙΚΗ ΕΝΕΡΓΕΙΑ — «ό,τι βλέπω, αυτό αλλάζω».
          Καμία νέα γλώσσα κανόνων: ο φαρμακοποιός φιλτράρει όπως ήδη ξέρει και εφαρμόζει
          σε ΟΛΑ όσα πιάνει το φίλτρο, με προεπισκόπηση και ρητή επιβεβαίωση. */}
      {anyFilter && total > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-brand-200 bg-brand-50/60 px-4 py-3 dark:border-brand-800 dark:bg-brand-950/20">
          <span className="text-sm text-slate-700 dark:text-slate-200">
            {t("Αυτό το φίλτρο πιάνει", "This filter matches")} <b>{fmtNum(total)}</b> {t("είδη.", "items.")}
          </span>
          {hasShop && <>
          <button onClick={() => bulk(true)} disabled={bulkBusy}
            className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50">
            {bulkBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ShoppingCart className="h-3.5 w-3.5" />}
            {t("Πούλα τα όλα στο e-shop", "Sell all online")}
          </button>
          <button onClick={() => bulk(false)} disabled={bulkBusy}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200">
            <Ban className="h-3.5 w-3.5" />{t("Βγάλ' τα όλα από το e-shop", "Remove all from e-shop")}
          </button>
          </>}
        </div>
      )}

      <div className="rounded-2xl border border-slate-200 bg-white p-2 dark:border-slate-700 dark:bg-slate-900">
        <DataTable pageSize={PAGE} columns={cols} rows={list.data?.items ?? []} rowKey={(r) => r.barcode} empty={list.isError ? t("Δεν ήταν δυνατή η φόρτωση της αποθήκης.", "Could not load the warehouse.") : t("Κανένα είδος.", "No items.")} />
        {/* Server pagination — 12k+ είδη: σελιδοποίηση από τον server (100/σελίδα) */}
        {total > PAGE && (
          <div className="flex items-center justify-between border-t border-slate-100 px-2 py-2 text-sm dark:border-slate-800">
            <span className="text-slate-500">{t("Σελίδα", "Page")} {page} {t("από", "of")} {totalPages} · {fmtNum(total)} {t("είδη", "items")}</span>
            <div className="flex items-center gap-2">
              <button onClick={() => setPage((p) => Math.max(1, p - 1))} disabled={page <= 1} className="rounded-lg border border-slate-300 px-3 py-1.5 font-medium text-slate-600 disabled:opacity-40 dark:border-slate-600 dark:text-slate-300">← {t("Προηγούμενη", "Prev")}</button>
              <button onClick={() => setPage((p) => Math.min(totalPages, p + 1))} disabled={page >= totalPages} className="rounded-lg border border-slate-300 px-3 py-1.5 font-medium text-slate-600 disabled:opacity-40 dark:border-slate-600 dark:text-slate-300">{t("Επόμενη", "Next")} →</button>
            </div>
          </div>
        )}
      </div>

      {move && <MoveModal item={move} t={t} onClose={() => setMove(null)} onDone={() => { setMove(null); list.refetch(); }} />}
      {edit && <EditModal item={edit} t={t} sysName={sysName} onClose={() => setEdit(null)} onDone={() => { setEdit(null); list.refetch(); }} />}
      {hist && <HistoryModal item={hist} t={t} onClose={() => setHist(null)} />}
      {imp && <ImportModal t={t} onClose={() => setImp(false)} onDone={() => { setImp(false); list.refetch(); }} />}
    </div>
  );
}

function Modal({ title, onClose, size = "md", children }: { title: string; onClose: () => void; size?: "md" | "xl"; children: ReactNode }) {
  const w = size === "xl" ? "max-w-5xl" : "max-w-lg";
  return (
    <div onClick={onClose} className="fixed inset-0 z-50 grid place-items-center bg-black/50 p-3 sm:p-6">
      <div onClick={(e) => e.stopPropagation()} className={`flex max-h-[92vh] w-full ${w} flex-col overflow-hidden rounded-2xl bg-white shadow-2xl dark:bg-slate-900`}>
        <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5 dark:border-slate-800"><h3 className="text-base font-bold text-slate-900 dark:text-slate-100">{title}</h3><button onClick={onClose} className="grid h-8 w-8 place-items-center rounded-full bg-slate-100 text-slate-500 hover:bg-slate-200 dark:bg-slate-800"><X className="h-4 w-4" /></button></div>
        <div className="flex-1 overflow-y-auto p-5">{children}</div>
      </div>
    </div>
  );
}

function MoveModal({ item, t, onClose, onDone }: { item: Item; t: (a: string, b: string) => string; onClose: () => void; onDone: () => void }) {
  const [kind, setKind] = useState("in");
  const [qty, setQty] = useState(1);
  const [reason, setReason] = useState("");
  const [batch, setBatch] = useState(item.batch ?? "");
  const [expiry, setExpiry] = useState(item.expiry ?? "");
  const [cost, setCost] = useState((item.wholesale_cents ?? 0) / 100);
  const [setTo, setSetTo] = useState<number>(item.stock_qty);
  const [busy, setBusy] = useState(false);
  const isAdjust = kind === "adjust";
  const KIND_EL = kindElMap(t);
  async function submit() {
    setBusy(true);
    try {
      await api("/catalog/warehouse/move", { method: "POST", body: JSON.stringify({
        barcode: item.barcode, kind, qty: Math.max(1, qty), reason: reason.trim() || null,
        batch: batch.trim() || null, expiry: expiry || null,
        cost_cents: kind === "in" ? Math.round(cost * 100) || null : null,
        set_to: isAdjust ? Math.max(0, setTo) : null,
      }) });
      onDone();
    } catch { await appAlert(t("Αποτυχία κίνησης.", "Movement failed.")); }
    setBusy(false);
  }
  return (
    <Modal title={`${t("Κίνηση αποθέματος", "Stock movement")} — ${item.name}`} onClose={onClose}>
      <div className="mb-3 grid grid-cols-4 gap-1.5">
        {Object.entries(KIND_EL).map(([k, v]) => (
          <button key={k} onClick={() => setKind(k)} className={`rounded-lg px-2 py-2 text-xs font-semibold ${kind === k ? "bg-brand-600 text-white" : "border border-slate-200 text-slate-600 dark:border-slate-700"}`}>{v}</button>
        ))}
      </div>
      <div className="space-y-3">
        {isAdjust ? (
          <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Νέο υπόλοιπο (απογραφή)", "New balance (stock count)")}</span>
            <input type="number" value={setTo} onChange={(e) => setSetTo(parseInt(e.target.value) || 0)} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" /></label>
        ) : (
          <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Ποσότητα", "Quantity")}</span>
            <input type="number" min={1} value={qty} onChange={(e) => setQty(parseInt(e.target.value) || 1)} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" /></label>
        )}
        {kind === "in" && (
          <div className="grid grid-cols-2 gap-3">
            <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Κόστος/τεμ (€)", "Cost/unit (€)")}</span>
              <input type="number" step="0.01" value={cost} onChange={(e) => setCost(parseFloat(e.target.value) || 0)} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" /></label>
            <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Παρτίδα", "Batch")}</span>
              <input value={batch} onChange={(e) => setBatch(e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" /></label>
          </div>
        )}
        {(kind === "in" || kind === "waste") && (
          <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Ημ. λήξης", "Expiry date")}</span><DateInput value={expiry} onChange={setExpiry} /></label>
        )}
        <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Αιτιολογία / σημείωση", "Reason / note")}</span>
          <input value={reason} onChange={(e) => setReason(e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" /></label>
      </div>
      <button onClick={submit} disabled={busy} className="mt-4 w-full rounded-xl bg-brand-600 py-2.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50">{busy ? t("Καταχώρηση…", "Saving…") : t("Καταχώρηση κίνησης", "Record movement")}</button>
    </Modal>
  );
}

/** Μεγέθυνση φωτογραφίας είδους. Portal στο body: ο backdrop του Modal έχει `backdrop-blur`,
 *  που κάνει τον ίδιο containing block για fixed παιδιά — χωρίς portal δεν καλύπτει όλη την οθόνη. */
function PhotoZoom({ src, alt, onClose }: { src: string; alt: string; onClose: () => void }) {
  const t = useT();
  const [mounted, setMounted] = useState(false);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    setMounted(true);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    // Escape κλείνει ΜΟΝΟ τη μεγέθυνση — capture, ώστε να μην φτάσει στο Modal και κλείσει η καρτέλα.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault(); e.stopPropagation();
      closeRef.current();
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.body.style.overflow = prevOverflow;
      document.removeEventListener("keydown", onKey, true);
    };
  }, []);
  if (!mounted) return null;
  return createPortal(
    <div onMouseDown={() => closeRef.current()} className="fixed inset-0 z-[200] grid cursor-zoom-out place-items-center bg-black/80 p-4 sm:p-8">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={src} alt={alt} className="max-h-full max-w-full rounded-lg object-contain shadow-2xl" />
      <button type="button" onClick={() => closeRef.current()} aria-label={t("Κλείσιμο", "Close")}
        className="absolute right-4 top-4 grid h-9 w-9 place-items-center rounded-full bg-white/15 text-white hover:bg-white/25">
        <X className="h-5 w-5" />
      </button>
    </div>,
    document.body,
  );
}

function EditModal({ item, t, sysName, onClose, onDone }: { item: Item; t: (a: string, b: string) => string; sysName: string; onClose: () => void; onDone: () => void }) {
  const hasShop = useHasShop();
  const isNew = !item.barcode;
  const TYPE_EL = typeElMap(t);
  const [f, setF] = useState<Item & { price_eur: number; cost_eur: number }>({ ...item, price_eur: item.price_cents / 100, cost_eur: (item.wholesale_cents ?? 0) / 100 });
  // ΦΠΑ ανά χώρα φαρμακείου (Κύπρος 5/9/19/0 — Ελλάδα 6/13/24/0)
  const vatCfg = VAT_OPTIONS[useCountry() === "CY" ? "CY" : "GR"];
  const defVat = vatCfg.def;
  const [busy, setBusy] = useState(false);
  const [bcText, setBcText] = useState((item.barcodes ?? []).join(", "));
  const set = (k: string, v: unknown) => setF((s) => ({ ...s, [k]: v }) as typeof s);
  const variants = f.variants ?? [];
  const setVar = (i: number, k: string, v: unknown) => set("variants", variants.map((x, j) => j === i ? { ...x, [k]: v } : x));
  const addVar = () => set("variants", [...variants, { color: "", size: "", barcode: "", stock_qty: 0 }]);
  const delVar = (i: number) => set("variants", variants.filter((_, j) => j !== i));
  const [img, setImg] = useState<string | null>(null);
  const [imgBusy, setImgBusy] = useState(false);
  const [imgZoom, setImgZoom] = useState(false);
  const [tagIn, setTagIn] = useState("");
  const noDisc = f.type === "rx_medicine";   // συνταγογραφούμενα → καμία έκπτωση (διατίμηση)
  const erp = erpOwned(item);                 // εμπορικό πρόγραμμα: όνομα/τιμές/ΦΠΑ/απόθεμα μόνο από εκεί (ο server τα αγνοεί)
  useEffect(() => {
    let alive = true; let obj = "";
    if (item.image_id) apiBlob(`/catalog/image/${item.image_id}`).then((b) => { if (!alive) return; obj = URL.createObjectURL(b); setImg(obj); }).catch(() => {});
    return () => { alive = false; if (obj) URL.revokeObjectURL(obj); };
  }, [item.image_id]);
  // Χωρίς δική του φωτογραφία → η φωτογραφία του καταλόγου (π.χ. PharmacyOne). Η δική του υπερισχύει.
  const catalogPhoto = !img && !f.image_id ? (item.photo_url || null) : null;
  const shown = img || catalogPhoto;
  async function uploadPhoto(file: File) {
    setImgBusy(true);
    try { const fd = new FormData(); fd.append("file", file); const r = await apiUpload<{ image_id: string }>("/catalog/image", fd); set("image_id", r.image_id); setImg(URL.createObjectURL(file)); }
    catch { await appAlert(t("Αποτυχία ανεβάσματος φωτογραφίας.", "Photo upload failed.")); }
    setImgBusy(false);
  }
  async function save() {
    if (!f.barcode.trim() || !f.name.trim()) { await appAlert(t("Barcode & όνομα υποχρεωτικά.", "Barcode & name required.")); return; }
    setBusy(true);
    try {
      const r = await api<{ ok: boolean; error?: string }>("/catalog", { method: "POST", body: JSON.stringify({
        ...f, vat_rate: f.vat_rate ?? defVat,   // ό,τι δείχνει η φόρμα = ό,τι αποθηκεύεται (όχι το 6% του backend)
        price_cents: Math.round(f.price_eur * 100) || 0, wholesale_cents: Math.round(f.cost_eur * 100) || 0,
        barcodes: bcText.split(/[,\s]+/).map((x) => x.trim()).filter(Boolean),
      }) });
      if (r && r.ok === false && r.error === "erp_managed_catalog") {
        await appAlert(t(`Τα είδη σου έρχονται από το ${sysName}. Πρόσθεσε το είδος εκεί και θα εμφανιστεί εδώ μόνο του.`, `Your items come from ${sysName}. Add the item there and it will appear here automatically.`));
        setBusy(false); return;
      }
      onDone();
    } catch { await appAlert(t("Αποτυχία αποθήκευσης.", "Save failed.")); }
    setBusy(false);
  }
  const Fld = ({ k, label, type = "text", ph, dis }: { k: string; label: string; type?: string; ph?: string; dis?: boolean }) => (
    <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{label}</span>
      <input type={type} disabled={dis} value={(f as Record<string, unknown>)[k] as string ?? ""} onChange={(e) => set(k, type === "number" ? parseFloat(e.target.value) || 0 : e.target.value)} placeholder={ph} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-100 disabled:text-slate-500 dark:border-slate-600 dark:bg-slate-800 dark:disabled:bg-slate-800" /></label>
  );
  return (
    <Modal size="xl" title={isNew ? t("Νέο είδος αποθήκης", "New warehouse item") : `${t("Επεξεργασία", "Edit")} — ${item.name}`} onClose={onClose}>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {/* Φωτογραφία είδους */}
        <div className="col-span-full flex items-center gap-4">
          {shown ? (
            <button type="button" onClick={() => setImgZoom(true)} title={t("Μεγέθυνση φωτογραφίας", "Enlarge photo")}
              className="group relative grid h-24 w-24 shrink-0 cursor-zoom-in place-items-center overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-slate-600">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={shown} alt={f.name} className="block h-[5.5rem] w-[5.5rem] object-contain" />
              <span className="absolute inset-0 grid place-items-center text-white opacity-0 transition group-hover:bg-black/40 group-hover:opacity-100 group-focus-visible:bg-black/40 group-focus-visible:opacity-100">
                <ZoomIn className="h-6 w-6" />
              </span>
            </button>
          ) : (
            <div className="grid h-24 w-24 shrink-0 place-items-center overflow-hidden rounded-xl border-2 border-dashed border-slate-300 bg-slate-50 dark:border-slate-600 dark:bg-slate-800">
              <ImagePlus className="h-7 w-7 text-slate-300" />
            </div>
          )}
          {imgZoom && shown && <PhotoZoom src={shown} alt={f.name} onClose={() => setImgZoom(false)} />}
          <div>
            <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-200">
              <Upload className="h-4 w-4" /> {imgBusy ? t("Ανέβασμα…", "Uploading…") : t("Φωτογραφία είδους", "Item photo")}
              <input type="file" accept="image/*" className="hidden" onChange={(e) => { const fl = e.target.files?.[0]; if (fl) uploadPhoto(fl); e.target.value = ""; }} />
            </label>
            {img && <button onClick={() => { set("image_id", null); setImg(null); }} className="ml-2 text-xs text-rose-500 underline">{t("Αφαίρεση", "Remove")}</button>}
            <p className="mt-1 text-[11px] text-slate-400">{catalogPhoto
              ? t("Φωτογραφία από τον κατάλογο. Αν ανεβάσεις δική σου, θα εμφανίζεται εκείνη.", "Photo from the catalogue. If you upload your own, yours is shown.")
              : t("Εμφανίζεται στον Κατάλογο & στην πύλη πελατών.", "Shown in the Catalog & customer portal.")}</p>
            {!isNew && item.updated_at && (
              <p className="mt-1 text-[11px] text-slate-500">
                🕒 {t("Τελευταία ενημέρωση", "Last updated")}: <b>{dmyhm(item.updated_at)}</b>
              </p>
            )}
          </div>
        </div>
        <label className="col-span-full block text-sm"><span className="mb-1 block text-xs font-medium text-slate-500">Barcode</span>
          <input value={f.barcode} disabled={!isNew} onChange={(e) => set("barcode", e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2.5 font-mono text-sm disabled:bg-slate-100 dark:border-slate-600 dark:bg-slate-800 dark:disabled:bg-slate-800" /></label>
        <label className="col-span-full block text-sm sm:col-span-2 lg:col-span-3"><span className="mb-1 block text-xs font-medium text-slate-500">{t("Όνομα", "Name")}</span>
          <input value={f.name} disabled={erp} onChange={(e) => set("name", e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm disabled:bg-slate-100 disabled:text-slate-500 dark:border-slate-600 dark:bg-slate-800" /></label>
        {erp && (
          <p className="col-span-full rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs text-indigo-900 dark:border-indigo-900/50 dark:bg-indigo-950/30 dark:text-indigo-100">
            {stockOwned(item)
              ? t(`Το είδος έρχεται από το ${sysName}. Όνομα, λιανική, χονδρική, ΦΠΑ και απόθεμα αλλάζουν εκεί και ενημερώνονται εδώ μόνα τους. Όλα τα υπόλοιπα τα αλλάζεις κανονικά.`, `This item comes from ${sysName}. Name, retail, cost, VAT and stock are changed there and update here automatically. Everything else you edit as usual.`)
              : t(`Το είδος έρχεται από το ${sysName}. Όνομα, λιανική, χονδρική και ΦΠΑ αλλάζουν εκεί. Το απόθεμα το διαχειρίζεσαι εσύ εδώ.`, `This item comes from ${sysName}. Name, retail, cost and VAT are changed there. You manage stock here.`)}
            {item.erp_stock && stockOwned(item) && <span className="mt-1 block">{t("Στο SoftOne", "In SoftOne")}: {t("απόθεμα", "stock")} {fmtNum(item.erp_stock.stock)} · {t("δεσμευμένα σε παραγγελίες", "reserved in orders")} {fmtNum(item.erp_stock.reserved)} · {t("διαθέσιμα", "available")} <b>{fmtNum(item.erp_stock.available)}</b>{item.erp_unit ? ` ${item.erp_unit}` : ""}</span>}
          </p>
        )}
        <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Τύπος", "Type")}</span>
          <select value={f.type} onChange={(e) => set("type", e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800">
            {Object.entries(TYPE_EL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        {Fld({ k: "price_eur", label: t("Λιανική (€)", "Retail (€)"), type: "number", dis: erp })}
        {Fld({ k: "cost_eur", label: t("Χονδρική/κόστος (€)", "Cost (€)"), type: "number", dis: erp })}
        <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("ΦΠΑ %", "VAT %")}</span>
          <select disabled={erp} value={f.vat_rate ?? defVat} onChange={(e) => set("vat_rate", +e.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800">
            {vatCfg.rates.map((r) => <option key={r} value={r}>{r === 0 ? t("0% / Απαλλ.", "0% / Exempt") : `${r}%`}</option>)}
          </select></label>
        <label className="flex items-center gap-2 self-end rounded-lg border border-slate-200 px-3 py-2 text-sm dark:border-slate-600">
          <input type="checkbox" disabled={erp} checked={f.price_includes_vat ?? true} onChange={(e) => set("price_includes_vat", e.target.checked)} className="h-4 w-4" />
          <span className="text-xs text-slate-600 dark:text-slate-300">{t("Η λιανική περιλαμβάνει ΦΠΑ", "Retail includes VAT")}</span>
        </label>
        {(f.price_eur > 0) && (f.vat_rate ?? defVat) > 0 && (
          <p className="col-span-full rounded-lg bg-slate-50 px-3 py-1.5 text-[11px] text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            {(() => { const v = (f.vat_rate ?? defVat) / 100; const net = (f.price_includes_vat ?? true) ? f.price_eur / (1 + v) : f.price_eur; const gross = (f.price_includes_vat ?? true) ? f.price_eur : f.price_eur * (1 + v); return t(`Καθαρή: ${net.toFixed(2)}€ · ΦΠΑ ${(f.vat_rate ?? defVat)}%: ${(gross - net).toFixed(2)}€ · Μικτή: ${gross.toFixed(2)}€`, `Net: ${net.toFixed(2)}€ · VAT: ${(gross - net).toFixed(2)}€ · Gross: ${gross.toFixed(2)}€`); })()}
          </p>
        )}
        {Fld({ k: "stock_qty", label: t("Απόθεμα (τεμ)", "Stock (units)"), type: "number", dis: stockOwned(item) })}
        {Fld({ k: "min_stock", label: t("Σημείο αναπαραγγελίας", "Reorder point"), type: "number" })}
        {Fld({ k: "supplier", label: t("Προμηθευτής", "Supplier") })}
        {Fld({ k: "location", label: t("Θέση / ράφι", "Location / shelf") })}
        {Fld({ k: "batch", label: t("Παρτίδα", "Batch") })}
        <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Ημ. λήξης", "Expiry")}</span><DateInput value={f.expiry ?? ""} onChange={(v) => set("expiry", v)} /></label>
        {/* Ό,τι ήρθε από τον κατάλογο (π.χ. PharmacyOne): μόνο για ανάγνωση — ο φαρμακοποιός δεν
            χρειάζεται να το ξαναγράψει, και η νυχτερινή ενημέρωση το κρατά φρέσκο. */}
        {((item.cat_path?.length ?? 0) > 0 || typeof item.brand === "string" || item.atc || (item.suppliers?.length ?? 0) > 0) && (
          <div className="col-span-full rounded-xl border border-sky-200 bg-sky-50/60 p-3 text-sm dark:border-sky-900 dark:bg-sky-950/20">
            <div className="mb-2 text-xs font-semibold text-sky-800 dark:text-sky-300">{t("Από τον κατάλογο", "From the catalogue")}{item.origin === "pharmacyone" ? " · PharmacyOne" : ""}</div>
            <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-xs sm:grid-cols-3">
              {(item.cat_path?.length ?? 0) > 0 && <div className="sm:col-span-3"><dt className="inline text-slate-500">{t("Κατηγορία", "Category")}: </dt><dd className="inline text-slate-800 dark:text-slate-100">{item.cat_path!.join(" › ")}</dd></div>}
              {typeof item.brand === "string" && item.brand && <div><dt className="inline text-slate-500">{t("Μάρκα", "Brand")}: </dt><dd className="inline text-slate-800 dark:text-slate-100">{item.brand}</dd></div>}
              {item.atc && <div><dt className="inline text-slate-500">ATC: </dt><dd className="inline font-mono text-slate-800 dark:text-slate-100">{item.atc}</dd></div>}
            </dl>
            {(item.suppliers?.length ?? 0) > 0 && (
              <div className="mt-2 overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="text-left text-slate-500"><tr>
                    <th className="py-1 pr-3 font-medium">{t("Χονδρέμπορος", "Wholesaler")}</th><th className="pr-3 font-medium">{t("Κωδικός", "Code")}</th>
                    <th className="pr-3 text-right font-medium">{t("Χονδρική", "Wholesale")}</th><th className="pr-3 text-right font-medium">{t("Λιανική", "Retail")}</th>
                    <th className="pr-3 text-right font-medium">{t("Απόθεμα", "Stock")}</th><th className="font-medium">{t("Προσφορά", "Offer")}</th>
                  </tr></thead>
                  <tbody className="divide-y divide-sky-100 dark:divide-sky-900/40">
                    {item.suppliers!.map((x) => (
                      <tr key={x.name} className={x.name === item.supplier ? "font-semibold" : ""}>
                        <td className="py-1 pr-3 text-slate-800 dark:text-slate-100">{x.name}{x.name === item.supplier && <span className="ml-1 font-normal text-sky-700">({t("κύριος", "main")})</span>}</td>
                        <td className="pr-3 font-mono text-slate-500">{x.code || "—"}</td>
                        <td className="pr-3 text-right">{x.wholesale_cents ? fmtEur(x.wholesale_cents) : "—"}</td>
                        <td className="pr-3 text-right">{x.retail_cents ? fmtEur(x.retail_cents) : "—"}</td>
                        <td className={`pr-3 text-right ${x.stock === 0 ? "text-rose-600" : ""}`}>{x.stock ?? "—"}</td>
                        <td className="text-slate-600 dark:text-slate-300">{x.offer || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {/* Εναλλακτικά barcodes */}
        <label className="col-span-full block text-sm"><span className="mb-1 block text-xs font-medium text-slate-500">{t("Εναλλακτικά barcodes", "Alternate barcodes")} <span className="font-normal text-slate-400">({t("κύριο = πάνω· εδώ επιπλέον, χωρισμένα με κόμμα", "main above; extra here, comma-separated")})</span></span>
          <input value={bcText} onChange={(e) => setBcText(e.target.value)} placeholder="5201234567890, 5209876543210" className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm dark:border-slate-600 dark:bg-slate-800" /></label>

        {/* Εκδοχές (χρώμα/μέγεθος) */}
        <div className="col-span-full">
          <div className="mb-1 flex items-center justify-between">
            <span className="text-xs font-medium text-slate-500">{t("Εκδοχές (χρώμα / μέγεθος)", "Variants (color / size)")}</span>
            <button type="button" onClick={addVar} className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2 py-0.5 text-xs font-medium text-slate-600 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300"><Plus className="h-3 w-3" /> {t("Προσθήκη", "Add")}</button>
          </div>
          {variants.length > 0 && (
            <div className="space-y-1.5">
              <div className="grid grid-cols-[1fr_1fr_1.4fr_70px_28px] gap-1.5 px-1 text-[10px] uppercase text-slate-400"><span>{t("Χρώμα", "Color")}</span><span>{t("Μέγεθος", "Size")}</span><span>Barcode</span><span>{t("Απόθ.", "Stock")}</span><span /></div>
              {variants.map((v, i) => (
                <div key={i} className="grid grid-cols-[1fr_1fr_1.4fr_70px_28px] gap-1.5">
                  <input value={v.color ?? ""} onChange={(e) => setVar(i, "color", e.target.value)} placeholder={t("π.χ. Κόκκινο", "e.g. Red")} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800" />
                  <input value={v.size ?? ""} onChange={(e) => setVar(i, "size", e.target.value)} placeholder={t("π.χ. M", "e.g. M")} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800" />
                  <input value={v.barcode ?? ""} onChange={(e) => setVar(i, "barcode", e.target.value)} placeholder="barcode" className="rounded-lg border border-slate-300 px-2 py-1.5 font-mono text-xs dark:border-slate-600 dark:bg-slate-800" />
                  <input type="number" value={v.stock_qty ?? 0} onChange={(e) => setVar(i, "stock_qty", parseInt(e.target.value) || 0)} className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800" />
                  <button type="button" onClick={() => delVar(i)} className="grid place-items-center rounded-lg text-slate-400 hover:bg-rose-50 hover:text-rose-600 dark:hover:bg-rose-950/30"><X className="h-4 w-4" /></button>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Κατηγορίες e-shop (3 επίπεδα) — υποχρεωτική Κατ.1 για «προς πώληση» */}
        <div className="col-span-full">
          <div className="mb-1 text-xs font-medium text-slate-500">{t("Κατηγορίες e-shop", "e-shop categories")}</div>
          <CategoryPicker value={{ cat1_id: f.cat1_id, cat2_id: f.cat2_id, cat3_id: f.cat3_id }} onChange={(v) => setF((s) => ({ ...s, ...v }))} />
        </div>

        {/* Βίντεο οδηγιών χρήσης — εμφανίζεται στον πελάτη σε Συνταγές, Διαθεσιμότητα & e-Κατάστημα */}
        <label className="col-span-full block text-sm"><span className="mb-1 block text-xs text-slate-500">🎬 {t("Βίντεο οδηγιών χρήσης (YouTube/Vimeo)", "How-to-use video (YouTube/Vimeo)")}</span>
          <input value={f.usage_video_url ?? ""} onChange={(e) => set("usage_video_url", e.target.value || null)} placeholder={t("https://youtu.be/… ή https://vimeo.com/…", "https://youtu.be/… or https://vimeo.com/…")} className="w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm dark:border-slate-600 dark:bg-slate-800" />
          <span className="mt-0.5 block text-[11px] text-slate-400">{t("Δεκτά ΜΟΝΟ YouTube/Vimeo. Ο πελάτης το βλέπει στη Συνταγή του, στη Διαθεσιμότητα & στο e-Κατάστημα.", "Only YouTube/Vimeo accepted. The patient sees it in their prescription, in Availability & in the e-shop.")}</span></label>

        <div className="col-span-full mt-1 flex flex-wrap gap-5 rounded-xl border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-800/40">
          <label className="inline-flex items-center gap-2 text-sm"><input type="checkbox" checked={f.active !== false} onChange={(e) => set("active", e.target.checked)} className="h-4 w-4" /> {t("Ενεργό είδος", "Active item")}</label>
          {hasShop && <label className={`inline-flex items-center gap-2 text-sm ${!f.cat1_id ? "text-slate-400" : ""}`} title={!f.cat1_id ? t("Χρειάζεται τουλάχιστον Κατηγορία 1", "Needs at least Category 1") : undefined}>
            <input type="checkbox" checked={!!f.for_sale && !!f.cat1_id} disabled={!f.cat1_id} onChange={(e) => set("for_sale", e.target.checked)} className="h-4 w-4" /> {t("Προς πώληση στο e-shop", "For sale in e-shop")}
            {!f.cat1_id && <span className="text-[11px] text-amber-600">— {t("όρισε Κατηγορία 1", "set Category 1")}</span>}
          </label>}
        </div>

        {/* ── Worksheet: Πωλησιακά χαρακτηριστικά e-shop (inline, όταν «στο e-shop») ── */}
        {hasShop && !!f.for_sale && (
          <div className="col-span-full space-y-3 rounded-xl border border-brand-200 bg-brand-50/40 p-4 dark:border-brand-900 dark:bg-brand-950/20">
            <div className="flex items-center gap-1.5 text-sm font-semibold text-brand-800 dark:text-brand-200">🛒 {t("Πωλησιακά χαρακτηριστικά e-shop", "e-shop selling attributes")}</div>
            <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Περιγραφή e-shop (marketing)", "e-shop description (marketing)")}</span>
              <textarea value={f.description_long ?? ""} onChange={(e) => set("description_long", e.target.value)} rows={3} placeholder={t("Περιγραφή που βλέπει ο πελάτης στη σελίδα προϊόντος…", "Description the customer sees on the product page…")} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" /></label>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Έκπτωση %", "Discount %")}{noDisc && <span className="ml-1 text-amber-600">— {t("όχι σε συνταγογραφούμενα", "not on prescription items")}</span>}</span>
                <input type="number" min={0} max={90} disabled={noDisc} value={noDisc ? 0 : (f.discount_pct ?? 0)} onChange={(e) => set("discount_pct", Math.max(0, Math.min(90, +e.target.value)))} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-100 dark:border-slate-600 dark:bg-slate-800 dark:disabled:bg-slate-800" /></label>
              <label className="flex items-center gap-2 self-end rounded-lg border border-slate-200 px-3 py-2 text-sm dark:border-slate-600"><input type="checkbox" checked={!!f.featured} onChange={(e) => set("featured", e.target.checked)} className="h-4 w-4" /> ⭐ {t("Προτεινόμενο (πρώτο στη βιτρίνα)", "Featured (first in storefront)")}</label>
            </div>
            {!noDisc && (f.discount_pct ?? 0) > 0 && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Έναρξη προσφοράς (προαιρετικό)", "Offer start (optional)")}</span><DateInput value={(f.sale_starts_at ?? "").split("T")[0]} onChange={(d) => set("sale_starts_at", d ? `${d}T00:00:00` : null)} /></label>
                <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Λήξη προσφοράς (προαιρετικό)", "Offer end (optional)")}</span><DateInput value={(f.sale_ends_at ?? "").split("T")[0]} onChange={(d) => set("sale_ends_at", d ? `${d}T23:59:59` : null)} /></label>
              </div>
            )}
            <div className="text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Ετικέτες (tags)", "Labels (tags)")}</span>
              <div className="flex flex-wrap gap-1.5 rounded-lg border border-slate-300 p-2 dark:border-slate-600">
                {(f.tags ?? []).map((tg) => <span key={tg} className="inline-flex items-center gap-1 rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-700 dark:text-slate-200">{tg}<button type="button" onClick={() => set("tags", (f.tags ?? []).filter((x) => x !== tg))}><X className="h-3 w-3" /></button></span>)}
                <input value={tagIn} onChange={(e) => setTagIn(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); const v = tagIn.trim(); if (v && !(f.tags ?? []).includes(v)) set("tags", [...(f.tags ?? []), v].slice(0, 12)); setTagIn(""); } }} placeholder={(f.tags ?? []).length ? "" : t("π.χ. Προσφορά, Βιολογικό… (Enter)", "e.g. Offer, Organic… (Enter)")} className="min-w-[6rem] flex-1 border-0 bg-transparent p-0 text-sm outline-none focus:ring-0" /></div>
            </div>
            <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Σημεία πώλησης (ένα ανά γραμμή, ως 6)", "Selling points (one per line, up to 6)")}</span>
              <textarea value={(f.highlights ?? []).join("\n")} onChange={(e) => set("highlights", e.target.value.split("\n").map((x) => x.trim()).filter(Boolean).slice(0, 6))} rows={3} placeholder={t("π.χ.\nΓια ευαίσθητο δέρμα\nΧωρίς parabens", "e.g.\nFor sensitive skin\nParaben-free")} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" /></label>
            <label className="block text-sm"><span className="mb-1 block text-xs text-slate-500">{t("Bonus πόντοι πιστότητας (×)", "Loyalty bonus points (×)")}</span>
              <input type="number" min={1} max={10} step={0.5} value={f.points_multiplier ?? 1} onChange={(e) => set("points_multiplier", Math.max(1, Math.min(10, +e.target.value)))} className="w-32 rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" /></label>
          </div>
        )}
      </div>
      <button onClick={save} disabled={busy} className="mt-4 w-full rounded-xl bg-brand-600 py-2.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50">{busy ? t("Αποθήκευση…", "Saving…") : t("Αποθήκευση", "Save")}</button>
    </Modal>
  );
}

function HistoryModal({ item, t, onClose }: { item: Item; t: (a: string, b: string) => string; onClose: () => void }) {
  const KIND_EL = kindElMap(t);
  const h = useQuery({ queryKey: ["wh-hist", item.barcode], queryFn: () => api<{ items: Move[] }>(`/catalog/warehouse/${item.barcode}/movements`), retry: false });
  return (
    <Modal title={`${t("Ιστορικό κινήσεων", "Movement history")} — ${item.name}`} onClose={onClose}>
      <div className="max-h-[60vh] space-y-1.5 overflow-y-auto">
        {(h.data?.items ?? []).length === 0 && <div className="py-6 text-center text-sm text-slate-400"><PackageX className="mx-auto mb-1 h-6 w-6" />{t("Καμία κίνηση ακόμη.", "No movements yet.")}</div>}
        {(h.data?.items ?? []).map((m, i) => (
          <div key={i} className="flex items-center justify-between rounded-lg border border-slate-200 px-3 py-2 text-sm dark:border-slate-700">
            <div>
              <span className={`inline-block rounded-full px-2 py-0.5 text-[10px] font-semibold ${m.kind === "in" ? "bg-emerald-100 text-emerald-700" : m.kind === "out" ? "bg-sky-100 text-sky-700" : m.kind === "waste" ? "bg-rose-100 text-rose-700" : "bg-slate-100 text-slate-600"}`}>{KIND_EL[m.kind] ?? m.kind}</span>
              <span className="ml-2 font-semibold">{m.kind === "adjust" ? `→ ${m.new_stock}` : `${m.kind === "in" ? "+" : "−"}${m.qty}`}</span>
              {m.reason && <span className="ml-2 text-xs text-slate-400">{m.reason}</span>}
            </div>
            <div className="text-right text-[10px] text-slate-400">{new Date(m.at).toLocaleString("el-GR")}<div>{t("υπόλοιπο", "balance")}: {m.new_stock}</div></div>
          </div>
        ))}
      </div>
    </Modal>
  );
}

const importFields = (t: (a: string, b: string) => string): { k: string; label: string; req?: boolean }[] => [
  { k: "barcode", label: "Barcode", req: true },
  { k: "name", label: t("Όνομα", "Name"), req: true },
  { k: "stock", label: t("Απόθεμα", "Stock") },
  { k: "cost", label: t("Χονδρική/κόστος (€)", "Cost (€)") },
  { k: "price", label: t("Λιανική (€)", "Retail (€)") },
  { k: "category", label: t("Κατηγορία", "Category") },
  { k: "type", label: t("Τύπος", "Type") },
  { k: "supplier", label: t("Προμηθευτής", "Supplier") },
  { k: "location", label: t("Θέση/ράφι", "Location/shelf") },
  { k: "min_stock", label: t("Σημείο αναπαραγγελίας", "Reorder point") },
  { k: "expiry", label: t("Λήξη", "Expiry") },
  { k: "batch", label: t("Παρτίδα", "Batch") },
];

const GUESS: Record<string, string[]> = {
  barcode: ["barcode", "κωδικ", "ean", "bar code"], name: ["name", "ονομα", "όνομα", "περιγραφ", "είδος", "ειδος", "product"],
  stock: ["stock", "αποθεμα", "απόθεμα", "ποσοτητ", "ποσότητ", "qty", "υπολοιπ", "υπόλοιπ"],
  cost: ["cost", "χονδρικ", "κοστος", "κόστος", "buy", "αγορα"], price: ["price", "λιανικ", "τιμη", "τιμή", "retail", "πωλησ"],
  category: ["categ", "κατηγορ"], supplier: ["suppl", "προμηθευτ"], expiry: ["exp", "ληξη", "λήξη"],
  batch: ["batch", "παρτιδ", "lot"], location: ["locat", "θεση", "θέση", "ραφι", "ράφι"], min_stock: ["min", "αναπαραγγ", "reorder"],
};

function ImportModal({ t, onClose, onDone }: { t: (a: string, b: string) => string; onClose: () => void; onDone: () => void }) {
  const hasShop = useHasShop();
  const TYPE_EL = typeElMap(t);
  const IMPORT_FIELDS = importFields(t);
  const [file, setFile] = useState<File | null>(null);
  const [pv, setPv] = useState<{ columns: number; rows: string[][]; total_rows: number } | null>(null);
  const [startRow, setStartRow] = useState(2);
  const [map, setMap] = useState<Record<string, string>>({});
  const [forSale, setForSale] = useState(false);
  const [dtype, setDtype] = useState("parapharmacy");
  const [busy, setBusy] = useState(false);

  async function pick(f: File) {
    setFile(f); setBusy(true);
    try {
      const fd = new FormData(); fd.append("file", f);
      const r = await apiUpload<{ columns: number; rows: string[][]; total_rows: number }>("/catalog/import/preview", fd);
      setPv(r);
      const header = (r.rows[0] || []).map((x) => (x || "").toLowerCase());
      const g: Record<string, string> = {};
      header.forEach((h, i) => { for (const [fld, kws] of Object.entries(GUESS)) { if (!g[fld] && kws.some((k) => h.includes(k))) g[fld] = String(i); } });
      setMap(g);
      setStartRow(Object.keys(g).length ? 2 : 1);
    } catch { await appAlert(t("Δεν διαβάστηκε το αρχείο. Δοκίμασε .xlsx ή .csv.", "Could not read the file. Try .xlsx or .csv.")); }
    setBusy(false);
  }

  async function commit() {
    if (!file || !map.barcode || map.barcode === "" || !map.name || map.name === "") { await appAlert(t("Όρισε τουλάχιστον στήλη για Barcode & Όνομα.", "Map at least Barcode & Name columns.")); return; }
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file); fd.append("mapping", JSON.stringify(map));
      fd.append("start_row", String(startRow)); fd.append("default_type", dtype); fd.append("for_sale", String(forSale));
      const r = await apiUpload<{ imported: number; skipped: number }>("/catalog/import/commit", fd);
      await appAlert(t(`✓ Εισήχθησαν ${r.imported} είδη (παραλείφθηκαν ${r.skipped}).`, `✓ Imported ${r.imported} (skipped ${r.skipped}).`));
      onDone();
    } catch { await appAlert(t("Αποτυχία εισαγωγής.", "Import failed.")); }
    setBusy(false);
  }

  const cols = pv?.columns ?? 0;
  const sample = (i: number) => { for (const r of (pv?.rows ?? []).slice(Math.max(0, startRow - 1))) { if ((r[i] || "").trim()) return r[i]; } return ""; };

  return (
    <Modal size="xl" title={t("Εισαγωγή από Excel / CSV", "Import from Excel / CSV")} onClose={onClose}>
      {!pv ? (
        <div className="rounded-2xl border-2 border-dashed border-slate-300 p-10 text-center dark:border-slate-700">
          <FileSpreadsheet className="mx-auto h-10 w-10 text-emerald-600" />
          <p className="mt-2 text-sm text-slate-500">{t("Ανέβασε το αρχείο σου (.xlsx ή .csv). Στο επόμενο βήμα ορίζεις μόνος σου ποια στήλη έχει ποια πληροφορία — δεν χρειάζεται συγκεκριμένη μορφή.", "Upload your file (.xlsx or .csv). Next you map which column holds what — no fixed format needed.")}</p>
          <label className="mt-4 inline-flex cursor-pointer items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-emerald-700">
            <Upload className="h-4 w-4" /> {busy ? t("Ανάγνωση…", "Reading…") : t("Επιλογή αρχείου", "Choose file")}
            <input type="file" accept=".xlsx,.xlsm,.csv,text/csv" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) pick(f); e.target.value = ""; }} />
          </label>
        </div>
      ) : (
        <div className="space-y-4">
          {/* preview */}
          <div>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">{t("Δείγμα αρχείου", "File preview")} · {pv.total_rows} {t("γραμμές", "rows")}</div>
            <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-700">
              <table className="min-w-full text-xs">
                <thead><tr className="bg-slate-50 dark:bg-slate-800">{Array.from({ length: cols }, (_, i) => <th key={i} className="whitespace-nowrap px-2 py-1 text-left font-semibold text-slate-500">{t("Στήλη", "Col")} {i + 1}</th>)}</tr></thead>
                <tbody>{pv.rows.slice(0, 8).map((r, ri) => (
                  <tr key={ri} className={`border-t border-slate-100 dark:border-slate-800 ${ri + 1 < startRow ? "bg-amber-50/60 text-slate-400 dark:bg-amber-950/20" : ""}`}>
                    {Array.from({ length: cols }, (_, ci) => <td key={ci} className="max-w-[160px] truncate px-2 py-1">{r[ci]}</td>)}
                  </tr>
                ))}</tbody>
              </table>
            </div>
          </div>

          {/* start row */}
          <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
            {t("Τα δεδομένα ξεκινούν από τη γραμμή:", "Data starts at row:")}
            <input type="number" min={1} value={startRow} onChange={(e) => setStartRow(Math.max(1, parseInt(e.target.value) || 1))} className="w-20 rounded-lg border border-slate-300 px-2 py-1 dark:border-slate-600 dark:bg-slate-800" />
            <span className="text-xs text-slate-400">{t("(οι από πάνω γραμμές = τίτλοι/κενά, αγνοούνται)", "(rows above = titles/blank, ignored)")}</span>
          </label>

          {/* mapping */}
          <div>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">{t("Χαρτογράφηση στηλών", "Column mapping")}</div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {IMPORT_FIELDS.map((fl) => (
                <label key={fl.k} className="text-sm">
                  <span className="mb-0.5 block text-xs text-slate-500">{fl.label}{fl.req && <span className="text-rose-500"> *</span>}</span>
                  <select value={map[fl.k] ?? ""} onChange={(e) => setMap((m) => ({ ...m, [fl.k]: e.target.value }))}
                    className={`w-full rounded-lg border px-2 py-1.5 text-sm dark:bg-slate-800 ${fl.req && !map[fl.k] ? "border-rose-300" : "border-slate-300 dark:border-slate-600"}`}>
                    <option value="">— {t("καμία", "none")} —</option>
                    {Array.from({ length: cols }, (_, i) => <option key={i} value={i}>{t("Στήλη", "Col")} {i + 1}{sample(i) ? ` · ${sample(i).slice(0, 18)}` : ""}</option>)}
                  </select>
                </label>
              ))}
            </div>
          </div>

          {/* options */}
          <div className="flex flex-wrap items-center gap-4 rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm dark:border-slate-700 dark:bg-slate-800/40">
            <label className="flex items-center gap-1.5">{t("Προεπιλ. τύπος:", "Default type:")}
              <select value={dtype} onChange={(e) => setDtype(e.target.value)} className="rounded-lg border border-slate-300 px-2 py-1 dark:border-slate-600 dark:bg-slate-800">
                <option value="parapharmacy">{TYPE_EL.parapharmacy}</option><option value="otc_medicine">{TYPE_EL.otc_medicine}</option><option value="rx_medicine">{TYPE_EL.rx_medicine}</option>
              </select></label>
            {hasShop && <label className="flex items-center gap-1.5"><input type="checkbox" checked={forSale} onChange={(e) => setForSale(e.target.checked)} className="h-4 w-4" /> {t("Εισαγωγή απευθείας «προς πώληση» (Κατάλογος)", "Import directly as «for sale» (Catalog)")}</label>}
          </div>

          <div className="flex items-center justify-between">
            <button onClick={() => { setPv(null); setFile(null); }} className="text-sm text-slate-500 underline">{t("← Άλλο αρχείο", "← Another file")}</button>
            <button onClick={commit} disabled={busy} className="rounded-xl bg-brand-600 px-6 py-2.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50">{busy ? t("Εισαγωγή…", "Importing…") : t("Εισαγωγή δεδομένων", "Import data")}</button>
          </div>
        </div>
      )}
    </Modal>
  );
}
