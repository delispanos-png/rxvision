"use client";

import { useEffect, useState } from "react";
import { aiPolicyText } from "@/lib/aiAgentPolicy";
import { useRouter } from "next/navigation";
import { Building2, Package, UserCog, Search, Check, ArrowRight, ArrowLeft, Eye, EyeOff, Loader2, CreditCard, Landmark, Printer, Gift } from "lucide-react";
import { api, ApiError } from "@/lib/apiClient";
import { saveCardWithRevolut } from "@/lib/revolutCheckout";
import { Tooltip } from "@/components/ui/Tooltip";
import { Logo } from "@/components/brand/Logo";
import { PoweredBy } from "@/components/brand/PoweredBy";

type Company = {
  name: string; title: string; afm: string; doy: string; country: "GR" | "CY";
  email: string; billing_email: string; phone: string; website: string;
  address: string; postal_code: string; city: string; region: string;
};
type Admin = { full_name: string; email: string; password: string };
type Offer = {
  promotions: { name: string; public_text: string; discount_net: number; gifts: { module: string; module_name: string; text: string }[] }[];
  referral_valid: boolean | null; promo_code_valid: boolean | null; lock_text: string; lock_until: string | null;
  gross_before: number; gross_after: number; discount_gross: number;
  sponsor?: { name?: string | null; pct: number; gross: number } | null;   // ειδική προσφορά με χορηγό
};
type RegisterResponse = { access_token: string; refresh_token: string; tenant_id: string };
type Aade = { ok: boolean; error?: string; name?: string; title?: string; doy?: string; address?: string; postal_code?: string; city?: string; active?: boolean };
type Pkg = { _id: string; name?: string; description?: string; price_monthly?: number; price_yearly?: number; price_includes_vat?: boolean; trial_days?: number; seats?: number; included_users?: number; sla?: string; extra_user_price?: number; extra_user_price_yearly?: number; modules?: string[]; available_addons?: string[]; billing_cycles?: string[] };
type Sla = { _id: string; name?: string; description?: string; response_hours?: number; channels?: string; price_monthly?: number; price_yearly?: number };
type Addon = { _id: string; name?: string; description?: string; icon?: string; price_monthly?: number; price_yearly?: number; features?: string[] };

const eur = (c: number) => new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR", maximumFractionDigits: 0 }).format((c || 0) / 100);
// 2 δεκαδικά — για ΦΠΑ & τελικά ποσά που ΔΕΝ είναι στρογγυλά (π.χ. ΦΠΑ 29,76 €)
const eur2 = (c: number) => new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format((c || 0) / 100);
const TERMS_VERSION = "2026-12";   // έκδοση Όρων Χρήσης που αποδέχθηκε το φαρμακείο (καταγράφεται στη συνδρομή)
// Κείμενο Όρων — κοινό για το modal ανάγνωσης & την εκτύπωση σύμβασης (μία πηγή αλήθειας).
const TERMS_SECTIONS: [string, string][] = [
  ["1. Φύση της υπηρεσίας", "Το RxVision είναι λογισμικό υποστήριξης λειτουργίας φαρμακείου (βοηθητικό εργαλείο). Δεν αποτελεί ιατρική, φαρμακευτική, λογιστική ή νομική συμβουλή."],
  ["2. Ευθύνη του φαρμακοποιού", "Ο φαρμακοποιός/υπεύθυνος του φαρμακείου παραμένει ο μόνος υπεύθυνος για τον έλεγχο των συνταγών, την ορθότητα των στοιχείων και κάθε ενέργεια ή απόφαση. Οι ενδείξεις του RxVision είναι υποστηρικτικές και επαληθεύονται από τον χρήστη πριν από κάθε ενέργεια."],
  ["3. Έλεγχοι συνταγών & Κλείσιμο μήνα", "Οι λειτουργίες ελέγχου συνταγών, κλεισίματος μήνα, πρόβλεψης και υποβολής είναι αποκλειστικά υποβοηθητικές. Η τελική απόφαση για την κατάθεση/υποβολή των συνταγών στα ταμεία (ΕΟΠΥΥ κ.λπ.) ανήκει αποκλειστικά στον φαρμακοποιό."],
  ["4. PharmaCat & τεχνητή νοημοσύνη (AI)", "Το PharmaCat και κάθε λειτουργία AI είναι υποστηρικτικά εργαλεία, δεν αποτελούν ιατρική/φαρμακευτική συμβουλή και δεν υποκαθιστούν τη συμβουλή του φαρμακοποιού και του ιατρού."],
  ["5. Προστασία δεδομένων (GDPR)", "Τα δεδομένα υγείας/PII υφίστανται επεξεργασία σύμφωνα με τον ΓΚΠΔ. Το φαρμακείο είναι ο Υπεύθυνος Επεξεργασίας των δεδομένων του. Τα αναγνωριστικά ασθενών ψευδωνυμοποιούνται."],
  ["5α. Απαγορεύεται η χρήση AI agents", aiPolicyText("el")],
  ["6. Περιορισμός ευθύνης", "Το RxVision παρέχεται «ως έχει». Στον μέγιστο βαθμό που επιτρέπει ο νόμος, ο Πάροχος δεν φέρει ευθύνη για αποφάσεις, ενέργειες ή ζημίες που προκύπτουν από τη χρήση ή την εμπιστοσύνη στις ενδείξεις του εργαλείου."],
];
// Προτεινόμενο SLA: το «Basic» (id ή όνομα)· αλλιώς το φθηνότερο / με τη μεγαλύτερη ώρα απόκρισης (πιο βασικό)
const defaultSla = (tiers: Sla[]): string => {
  if (!tiers?.length) return "";
  const basic = tiers.find((s) => s._id === "basic" || (s.name || "").toLowerCase().includes("basic"));
  if (basic) return basic._id;
  return [...tiers].sort((a, b) => ((a.price_monthly ?? 0) - (b.price_monthly ?? 0)) || ((b.response_hours ?? 0) - (a.response_hours ?? 0)))[0]._id;
};
const input = "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-500";
const label = "mb-1 block text-xs font-medium text-slate-600";

const STEPS = [
  { icon: Building2, title: "Στοιχεία Πελάτη", sub: "Επωνυμία, ΑΦΜ, επικοινωνία" },
  { icon: Package, title: "Πακέτο & Χρήστες", sub: "Πακέτο, SLA, χρήστες, κόστος" },
  { icon: UserCog, title: "Στοιχεία Owner", sub: "Ονοματεπώνυμο & email" },
  { icon: CreditCard, title: "Πληρωμή", sub: "Πλήρωσε για να ενεργοποιηθεί" },
];
const N = STEPS.length;
// Ο κωδικός (credentials) μπαίνει ΤΕΛΕΥΤΑΙΟΣ, μετά την πληρωμή (βλ. completion mode).
const STEP = { COMPANY: 0, PACKAGE: 1, OWNER: 2, PAYMENT: 3 } as const;

/** Ελληνικό ΑΦΜ: 9 ψηφία, 8 πρώτα × 2^(8..1), άθροισμα mod 11 mod 10 = 9ο. Ίδιο με backend `utils/afm.py`. */
function validAfm(v: string): boolean {
  const a = (v || "").replace(/\D/g, "");
  if (a.length !== 9 || a === "000000000") return false;
  let s = 0;
  for (let i = 0; i < 8; i++) s += Number(a[i]) * 2 ** (8 - i);
  return (s % 11) % 10 === Number(a[8]);
}

export default function RegisterWizard() {
  const router = useRouter();
  const [step, setStep] = useState(0);
  const [company, setCompany] = useState<Company>({ name: "", title: "", afm: "", doy: "", country: "GR", email: "", billing_email: "", phone: "", website: "", address: "", postal_code: "", city: "", region: "" });
  const [admin, setAdmin] = useState<Admin>({ full_name: "", email: "", password: "" });
  const [showPw, setShowPw] = useState(false);
  const [aade, setAade] = useState<{ loading: boolean; msg: string | null }>({ loading: false, msg: null });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // dynamic catalogue (only active packages/SLA are returned by the API)
  const [pkgs, setPkgs] = useState<Pkg[]>([]);
  const [slaTiers, setSlaTiers] = useState<Sla[]>([]);
  const [addonCat, setAddonCat] = useState<Addon[]>([]);
  const [selAddons, setSelAddons] = useState<string[]>([]);
  const [pkgCode, setPkgCode] = useState<string>("");
  const [billing, setBilling] = useState<"monthly" | "yearly">("yearly");
  const [sla, setSla] = useState<string>("");
  const [seats, setSeats] = useState<number>(1);
  const [wantsExtra, setWantsExtra] = useState(false);   // ΡΗΤΗ επιλογή — όχι σιωπηλό stepper
  // Ενεργοί τρόποι πληρωμής — δυναμικά από το adminpanel (public_methods), όχι hardcoded.
  const [payMethods, setPayMethods] = useState<{ id: string; label: { el: string; en: string } }[]>([]);
  const [payChoice, setPayChoice] = useState<string>("");   // επιλεγμένο method id (π.χ. card_viva)
  // «πληρωμή-πρώτα»: μετά την επιστροφή από Viva μπαίνουμε σε completion mode (?pending=<id>)
  const [pendingId, setPendingId] = useState<string>("");   // completion mode αν != ""
  const [pendingStatus, setPendingStatus] = useState<string>("");
  const [bankSubmitted, setBankSubmitted] = useState(false); // τράπεζα → αναμονή έγκρισης
  const [afmErr, setAfmErr] = useState<string | null>(null); // διπλότυπο ΑΦΜ (ενεργή συνδρομή)
  const [reactivation, setReactivation] = useState(false);   // υπάρχων λογαριασμός με ληγμένο/trial → αγορά κανονικού πακέτου
  const [trialUsed, setTrialUsed] = useState(false);         // ΑΦΜ που έχει ήδη χρησιμοποιήσει δωρεάν δοκιμή
  // Ειδική προσφορά για ΑΥΤΟ το ΑΦΜ (λίστα στο adminpanel): ισχύει μόνο σε ένα πακέτο → το προεπιλέγουμε
  type Special = { name: string; public_text: string; package: string; package_name?: string | null; cycles: ("monthly" | "yearly")[]; offer_months: number };
  const [special, setSpecial] = useState<Special | null>(null);
  // ΖΩΝΤΑΝΟΣ εντοπισμός υπάρχοντος πελάτη ΚΑΘΩΣ πληκτρολογεί το ΑΦΜ — δεν τον αφήνουμε να
  // συμπληρώσει ολόκληρη φόρμα εγγραφής για να του πούμε στο τέλος ότι τον ξέρουμε ήδη.
  const [known, setKnown] = useState<{ mode: "reactivate" | "blocked"; pharmacy_name: string | null } | null>(null);
  const [checking, setChecking] = useState(false);
  const [acceptedTerms, setAcceptedTerms] = useState(false); // αποδοχή Όρων Χρήσης (υποχρεωτική πριν την ολοκλήρωση)
  const [showTerms, setShowTerms] = useState(false);         // modal ανάγνωσης όρων ΜΕΣΑ στην εγγραφή (χωρίς πλοήγηση)
  // Προωθητικές ενέργειες: ο server αποφασίζει (POST /onboarding/offers) — εδώ μόνο δείχνουμε
  const [referralCode, setReferralCode] = useState("");
  const [promoCode, setPromoCode] = useState("");
  const [offer, setOffer] = useState<Offer | null>(null);
  // Δίκτυο φαρμακείων (01/12/2026): μία εγγραφή/πληρωμή για N φαρμακεία ίδιου ΑΦΜ — ίδιο πακέτο για όλα
  const [regType, setRegType] = useState<"single" | "network">("single");
  const [netCount, setNetCount] = useState(2);
  const [netAfm, setNetAfm] = useState<"same" | "different">("same");
  // Φάση 2: διαφορετικά ΑΦΜ → ένα παραστατικό ή ξεχωριστό ανά φαρμακείο (τότε τα ΑΦΜ ΑΠΟ ΤΩΡΑ)
  const [netBilling, setNetBilling] = useState<"single" | "per_pharmacy">("single");
  type Member = { afm: string; name: string; title: string; doy: string; address: string; postal_code: string; city: string; msg?: string; loading?: boolean };
  const emptyMember = (): Member => ({ afm: "", name: "", title: "", doy: "", address: "", postal_code: "", city: "" });
  const [members, setMembers] = useState<Member[]>([]);

  useEffect(() => {
    // Optional deep-link preselect from the marketing site: /register?package=pro (alias: ?plan=).
    const qp = new URLSearchParams(window.location.search);
    // Επιστροφή από Viva (ή email link τράπεζας): ?pending=<id> → μπες σε completion mode (κωδικός).
    const pend = (qp.get("pending") || "").trim() || (typeof window !== "undefined" ? window.localStorage.getItem("signup_pending") || "" : "");
    if (pend) setPendingId(pend);
    const wanted = (qp.get("package") || qp.get("plan") || "").trim().toLowerCase();
    const ref = (qp.get("ref") || "").trim().toUpperCase();
    if (ref) setReferralCode(ref);
    const code = (qp.get("code") || "").trim().toUpperCase();
    if (code) setPromoCode(code);
    // πρόσκληση ειδικής προσφοράς: το ΑΦΜ έρχεται στον σύνδεσμο → ο έλεγχος ΑΦΜ βρίσκει την προσφορά
    const afmQ = (qp.get("afm") || "").replace(/\D/g, "");
    if (/^\d{9}$/.test(afmQ)) setCompany((c) => ({ ...c, afm: afmQ }));
    api<{ packages: Pkg[]; sla: Sla[]; addons?: Addon[]; payment_methods?: { id: string; label: { el: string; en: string } }[] }>("/onboarding/packages")
      .then((r) => {
        setPkgs(r.packages || []); setSlaTiers(r.sla || []); setAddonCat(r.addons || []);
        const pm = r.payment_methods || [];
        setPayMethods(pm); if (pm.length) setPayChoice(pm[0].id);
        if (r.packages?.length) {
          const pre = r.packages.find((p) => p._id.toLowerCase() === wanted) || r.packages[0];
          setPkgCode(pre._id);
        }
        // Προτεινόμενο SLA από default = Basic (αλλιώς φθηνότερο/αργότερο tier)
        if (r.sla?.length) setSla(defaultSla(r.sla));
      })
      .catch(() => { /* leave empty → manual */ });
  }, []);

  const pkg = pkgs.find((p) => p._id === pkgCode);
  const slaObj = slaTiers.find((s) => s._id === sla);
  const yearly = billing === "yearly";
  const per = yearly ? "έτος" : "μήνα";
  const basePrice = (yearly ? pkg?.price_yearly : pkg?.price_monthly) ?? 0;
  // ΒΑΣΗ: δωρεάν χρήστες που περιλαμβάνει η τιμή (ρυθμιζόμενο ανά πακέτο· default 1). pkg.seats = ΑΝΩΤΑΤΟ («έως N»).
  const includedFree = Math.max(1, pkg?.included_users ?? 1);
  const extraUsers = Math.max(0, seats - includedFree);   // έξτρα πάνω από τους περιλαμβανόμενους → χρεώσιμα
  // κάθε card_* → ροή «card» (card-capture ανά ενεργό πάροχο)· bank_transfer → «bank» (τιμολόγιο IBAN)
  const payMethod: "card" | "bank" = payChoice.startsWith("card") ? "card" : "bank";
  const cardProviderName = payChoice === "card_viva" ? "Viva (κάρτα / IRIS)" : payChoice === "card_revolut" ? "Revolut" : payChoice === "card_alpha" ? "Alpha Bank" : "τον πάροχο πληρωμής";
  const extraRate = (yearly ? pkg?.extra_user_price_yearly : pkg?.extra_user_price) ?? 0;
  const extraTotal = extraUsers * extraRate;
  const slaPrice = (yearly ? slaObj?.price_yearly : slaObj?.price_monthly) ?? 0;
  // which billing cycles this package offers (default both)
  const cycles = (pkg?.billing_cycles && pkg.billing_cycles.length ? pkg.billing_cycles : ["monthly", "yearly"]) as ("monthly" | "yearly")[];
  // add-ons available to buy = the ones THIS package offers (legacy: all), minus those already in its plan
  const pkgAddonIds = pkg?.available_addons ?? addonCat.map((a) => a._id);
  const availAddons = addonCat.filter((a) => pkgAddonIds.includes(a._id) && !(pkg?.modules ?? []).includes(a._id));
  const addonsTotal = availAddons.filter((a) => selAddons.includes(a._id))
    .reduce((s, a) => s + ((yearly ? a.price_yearly : a.price_monthly) ?? 0), 0);
  const nPh = regType === "network" && company.country !== "CY" ? Math.max(2, Math.min(50, netCount || 2)) : 1;
  const perPharmacy = basePrice + slaPrice + extraTotal + addonsTotal;   // καθαρό ανά φαρμακείο
  const price = perPharmacy * nPh;   // καθαρό σύνολο (αν οι τιμές είναι καθαρές)· δίκτυο = × πλήθος
  // ΦΠΑ: οι τιμές πακέτων είναι καθαρές → προσθέτουμε ΦΠΑ χώρας· η ΤΕΛΙΚΗ τιμή (gross) χρεώνεται στην κάρτα
  const vatRate = company.country === "CY" ? 19 : 24;
  const incVat = !!pkg?.price_includes_vat;
  const grossPrice = incVat ? price : Math.round(price * (1 + vatRate / 100));
  const netPrice = incVat ? Math.round(price / (1 + vatRate / 100)) : price;
  const vatAmount = grossPrice - netPrice;
  // Η προσφορά ισχύει μόνο αν ο server υπολόγισε την ΙΔΙΑ τιμή που βλέπει ο πελάτης (αλλιώς είναι παλιά)
  const offerOk = !!offer && offer.gross_before === grossPrice;
  const payable = offerOk ? offer!.gross_after : grossPrice;
  useEffect(() => {
    if (!pkgCode) return;
    const id = setTimeout(() => {
      api<Offer>("/onboarding/offers", { method: "POST", body: JSON.stringify({
        package_code: pkgCode, billing_cycle: billing, country: company.country, sla: sla || undefined, seats,
        addons: selAddons, afm: company.afm || undefined, owner_email: admin.email || undefined,
        referral_code: referralCode.trim() || undefined, promo_code: promoCode.trim() || undefined,
        network_count: nPh }) })
        .then(setOffer).catch(() => setOffer(null));
    }, 400);
    return () => clearTimeout(id);
  }, [pkgCode, billing, sla, seats, selAddons, company.country, company.afm, admin.email, referralCode, promoCode, nPh]);
  // when the package changes: default seats to 1 (base), drop add-ons now bundled in the plan,
  // and switch the billing cycle if not offered. Ο πελάτης ανεβάζει έξτρα χρήστες χειροκίνητα (χρεώσιμοι).
  useEffect(() => {
    setSeats(Math.max(1, pkgs.find((p) => p._id === pkgCode)?.included_users ?? 1));
    setWantsExtra(false);          // κάθε αλλαγή πακέτου ξαναρωτά από την αρχή
    /* eslint-disable-next-line react-hooks/exhaustive-deps */
  }, [pkgCode]);
  useEffect(() => { setSelAddons((sel) => sel.filter((id) => availAddons.some((a) => a._id === id))); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [pkgCode]);
  useEffect(() => { if (!cycles.includes(billing)) setBilling(cycles[0]); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [pkgCode]);

  function genPassword() {
    const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$%";
    let out = "";
    const rnd = typeof crypto !== "undefined" && crypto.getRandomValues ? crypto.getRandomValues(new Uint32Array(14)) : null;
    for (let i = 0; i < 14; i++) out += chars[(rnd ? rnd[i] : Math.floor(Math.random() * 1e9)) % chars.length];
    setAdmin((a) => ({ ...a, password: out })); setShowPw(true);
  }

  const C = (k: keyof Company) => ({ value: company[k], onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setCompany((c) => ({ ...c, [k]: e.target.value })) });
  const A = (k: keyof Admin) => ({ value: admin[k], onChange: (e: React.ChangeEvent<HTMLInputElement>) => setAdmin((a) => ({ ...a, [k]: e.target.value })) });

  // Εκτύπωση των Όρων Χρήσης ως ΣΥΜΒΑΣΗ ΑΠΟΔΟΧΗΣ — με τα στοιχεία του φαρμακείου, του Παρόχου (CloudOn)
  // & θέσεις υπογραφής και των δύο μερών. Ανοίγει νέο παράθυρο εκτύπωσης (best-effort).
  function printTerms() {
    const today = new Date().toLocaleDateString("el-GR");
    const esc = (s: string) => (s || "").replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c] || c));
    const cust = [
      ["Επωνυμία", company.name || company.title || "—"],
      ["Διακριτικός Τίτλος", company.title || "—"],
      ["ΑΦΜ", company.afm || "—"], ["ΔΟΥ", company.doy || "—"],
      ["Διεύθυνση", [company.address, company.postal_code, company.city].filter(Boolean).join(", ") || "—"],
      ["Email", company.email || "—"], ["Νόμιμος εκπρόσωπος", admin.full_name || "—"],
    ];
    const terms = TERMS_SECTIONS;
    const html = `<!doctype html><html lang="el"><head><meta charset="utf-8"><title>Όροι Χρήσης RxVision — Σύμβαση Αποδοχής</title>
      <style>*{font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#0f172a}body{margin:32px;line-height:1.5;font-size:12px}
      h1{font-size:18px;margin:0 0 2px}h2{font-size:13px;margin:14px 0 4px}.sub{color:#64748b;font-size:11px}
      table{border-collapse:collapse;width:100%;margin:8px 0 4px}td{border:1px solid #e2e8f0;padding:5px 8px;vertical-align:top}td.k{background:#f8fafc;font-weight:600;width:170px}
      .box{border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;margin-top:6px}
      .sig{display:flex;gap:24px;margin-top:36px}.sig>div{flex:1;border-top:1px solid #94a3b8;padding-top:6px;font-size:11px;color:#334155}
      .warn{background:#fffbeb;border:1px solid #fcd34d;border-radius:8px;padding:8px 12px;margin:10px 0;font-size:11px}</style></head><body>
      <h1>RxVision — Σύμβαση Αποδοχής Όρων Χρήσης</h1>
      <div class="sub">Έκδοση όρων: ${esc(TERMS_VERSION)} · Ημερομηνία αποδοχής: ${esc(today)}</div>
      <div class="warn"><b>Το RxVision είναι βοηθητικό εργαλείο.</b> Η ευθύνη ορθής χρήσης και οι τελικές αποφάσεις — ιδίως η κατάθεση/υποβολή συνταγών στα ταμεία — ανήκουν αποκλειστικά στον φαρμακοποιό.</div>
      <h2>Συμβαλλόμενα μέρη</h2>
      <table><tr><td class="k">Πάροχος</td><td>CLOUDON ΙΔΙΩΤΙΚΗ ΚΕΦΑΛΑΙΟΥΧΙΚΗ ΕΤΑΙΡΕΙΑ (CloudOn Ι.Κ.Ε.) — λειτουργός της πλατφόρμας RxVision</td></tr></table>
      <table>${cust.map(([k, v]) => `<tr><td class="k">${esc(k)}</td><td>${esc(v)}</td></tr>`).join("")}</table>
      ${terms.map(([h, b]) => `<h2>${esc(h)}</h2><div>${esc(b)}</div>`).join("")}
      <div class="box">Ο πελάτης δηλώνει ότι διάβασε, κατανόησε και αποδέχεται τους παρόντες Όρους Χρήσης.</div>
      <div class="sig"><div>Για τον Πάροχο (CloudOn Ι.Κ.Ε.)<br><br>Υπογραφή / Σφραγίδα</div><div>Για το Φαρμακείο (${esc(company.title || company.name || "")})<br><br>Υπογραφή / Σφραγίδα</div></div>
      </body></html>`;
    const w = window.open("", "_blank");
    if (!w) return;
    w.document.write(html); w.document.close(); w.focus();
    setTimeout(() => w.print(), 350);
  }

  function choosePkg(code: string) {
    setPkgCode(code);
    // Δεν επιβάλλουμε το SLA του πακέτου — κρατάμε το προτεινόμενο (Basic) ή την επιλογή του χρήστη·
    // αν για κάποιο λόγο δεν έχει οριστεί SLA, επανάφερε στο Basic.
    if (!sla) setSla(defaultSla(slaTiers));
  }

  useEffect(() => {
    setMembers((ms) => { const need = Math.max(0, nPh - 1); const out = ms.slice(0, need); while (out.length < need) out.push(emptyMember()); return out; });
    /* eslint-disable-next-line react-hooks/exhaustive-deps */
  }, [nPh]);
  const setMember = (i: number, patch: Partial<Member>) => setMembers((ms) => ms.map((m, j) => (j === i ? { ...m, ...patch } : m)));
  async function lookupMember(i: number) {
    const afm = (members[i]?.afm || "").replace(/\D/g, "");
    if (!validAfm(afm)) { setMember(i, { msg: "Μη έγκυρο ΑΦΜ." }); return; }
    setMember(i, { loading: true, msg: undefined });
    try {
      const r = await api<Aade>(`/onboarding/aade/${afm}`);
      if (r.ok) setMember(i, { loading: false, name: r.name || "", title: r.title || r.name || "", doy: r.doy || "", address: r.address || "", postal_code: r.postal_code || "", city: r.city || "", msg: `✓ ${r.title || r.name}` });
      else setMember(i, { loading: false, msg: "Δεν βρέθηκαν στοιχεία στην ΑΑΔΕ — αρκεί το ΑΦΜ." });
    } catch { setMember(i, { loading: false, msg: "Η αναζήτηση απέτυχε — αρκεί το ΑΦΜ." }); }
  }

  async function lookupAade() {
    const afm = company.afm.trim();
    if (!/^\d{9}$/.test(afm)) { setAade({ loading: false, msg: "Το ΑΦΜ πρέπει να έχει 9 ψηφία." }); return; }
    setAade({ loading: true, msg: null });
    try {
      const r = await api<Aade>(`/onboarding/aade/${afm}`);
      if (r.ok) {
        setCompany((c) => ({ ...c, name: r.name || c.name, title: r.title || c.title, doy: r.doy || c.doy, address: r.address || c.address, postal_code: r.postal_code || c.postal_code, city: r.city || c.city }));
        setAade({ loading: false, msg: r.active === false ? "⚠️ Η επιχείρηση εμφανίζεται ανενεργή στην ΑΑΔΕ." : "✓ Συμπληρώθηκαν τα στοιχεία από την ΑΑΔΕ." });
      } else {
        setAade({ loading: false, msg: r.error === "aade_not_configured" ? "Η σύνδεση ΑΑΔΕ δεν έχει ρυθμιστεί ακόμη — συμπλήρωσε χειροκίνητα." : r.error === "not_found" ? "Δεν βρέθηκε ΑΦΜ." : "Αποτυχία αναζήτησης — συμπλήρωσε χειροκίνητα." });
      }
    } catch { setAade({ loading: false, msg: "Αποτυχία σύνδεσης — συμπλήρωσε χειροκίνητα." }); }
  }

  // ΑΦΜ ΥΠΟΧΡΕΩΤΙΚΟ (24/10/2026): χωρίς αυτό δεν τιμολογείται ο πελάτης αν συνεχίσει μετά τη δοκιμή.
  // Ελλάδα: 9 ψηφία + ψηφίο ελέγχου ΑΑΔΕ (ίδιο με `utils/afm.py`)· Κύπρος: απλώς συμπληρωμένο.
  const afmOk = company.country === "CY" ? company.afm.trim().length > 0 : validAfm(company.afm);
  const step0ok = company.name.trim().length > 1 && company.email.includes("@") && afmOk;
  const membersOk = netAfm === "same" || netBilling === "single"
    || (members.length >= nPh - 1 && members.slice(0, nPh - 1).every((m) => validAfm(m.afm)));
  const step1ok = !!pkgCode && (regType === "single" || (nPh >= 2 && membersOk));
  const ownerInfoOk = !!admin.full_name.trim() && admin.email.includes("@");   // κωδικός ΟΧΙ εδώ
  const canNext = step === STEP.COMPANY ? (step0ok && acceptedTerms) : step === STEP.PACKAGE ? step1ok : step === STEP.OWNER ? ownerInfoOk : true;

  // completion mode: poll την κατάσταση της pending μέχρι «paid» (μετά την επιστροφή από Viva)
  useEffect(() => {
    if (!pendingId) return;
    let stop = false;
    const poll = async () => {
      try {
        const s = await api<{ status: string; owner_email?: string; owner_name?: string; }>(`/onboarding/register-status/${pendingId}`);
        if (stop) return;
        setPendingStatus(s.status);
        if (s.owner_email) setAdmin((a) => ({ ...a, email: s.owner_email!, full_name: a.full_name || s.owner_name || "" }));
        if (s.status !== "paid" && s.status !== "approved" && s.status !== "completed") setTimeout(poll, 2500);
      } catch { if (!stop) setTimeout(poll, 3000); }
    };
    poll();
    return () => { stop = true; };
  }, [pendingId]);

  // Μόλις συμπληρωθούν 9 ψηφία ΑΦΜ → αυτόματος έλεγχος (debounced). Ο πελάτης βλέπει ΑΜΕΣΩΣ αν
  // τον ξέρουμε, δίπλα στο πεδίο που κοιτάζει — όχι αφού γεμίσει όλη τη φόρμα.
  useEffect(() => {
    const afm = company.afm.trim();
    if (!/^\d{9}$/.test(afm)) { setKnown(null); setAfmErr(null); setSpecial(null); return; }
    let alive = true;
    const id = setTimeout(async () => {
      setChecking(true);
      try {
        const r = await api<{ blocked?: boolean; reactivation?: boolean; trial_used?: boolean; mode?: string; pharmacy_name?: string | null; special_offer?: Special | null }>(`/onboarding/check-afm/${afm}`);
        if (!alive) return;
        const so = r.special_offer ?? null;
        setSpecial(so);
        if (so && pkgs.some((p) => p._id === so.package)) {
          setPkgCode(so.package);
          if (so.cycles.length === 1) setBilling(so.cycles[0]);
        }
        if (r.blocked) { setKnown({ mode: "blocked", pharmacy_name: r.pharmacy_name ?? null }); setAfmErr(null); }
        else if (r.reactivation || r.trial_used) {
          setKnown({ mode: "reactivate", pharmacy_name: r.pharmacy_name ?? null });
          setTrialUsed(!!r.trial_used); setReactivation(true);
        } else { setKnown(null); setTrialUsed(false); setReactivation(false); }
      } catch { /* μη-blocking: ο server ξαναελέγχει στο intent */ }
      finally { if (alive) setChecking(false); }
    }, 500);
    return () => { alive = false; clearTimeout(id); };
    /* eslint-disable-next-line react-hooks/exhaustive-deps */
  }, [company.afm, pkgs.length]);   // pkgs: το ΑΦΜ μπορεί να έρθει από τον σύνδεσμο πριν φορτώσουν τα πακέτα

  // βήμα «Επόμενο» — στο βήμα εταιρείας ελέγχει διπλότυπο ΑΦΜ πριν προχωρήσει
  async function goNext() {
    setAfmErr(null);
    if (step === STEP.COMPANY) {
      const afm = company.afm.trim();
      if (/^\d{9}$/.test(afm)) {
        try {
          const r = await api<{ exists: boolean; blocked?: boolean; reactivation?: boolean; trial_used?: boolean }>(`/onboarding/check-afm/${afm}`);
          // ενεργή πληρωμένη συνδρομή → μπλοκ (σύνδεση). Ληγμένο/trial → επιτρέπεται (reactivation).
          if (r.blocked) { setAfmErr("Υπάρχει ήδη ενεργή συνδρομή για αυτό το ΑΦΜ."); return; }
          // ΑΦΜ που έχει ήδη χρησιμοποιήσει δωρεάν δοκιμή (ακόμη κι αν ο λογαριασμός διαγράφηκε) → μόνο πληρωμένο.
          if (r.trial_used) { setTrialUsed(true); setReactivation(true); } else { setReactivation(!!r.reactivation); }
        } catch { /* μη-blocking: ο server ξαναελέγχει στο intent */ }
      }
    }
    setStep((s) => s + 1);
  }

  // ΠΛΗΡΩΜΗ-ΠΡΩΤΑ: δημιουργεί pending & πάει Viva (κάρτα) ή αναμονή έγκρισης (τράπεζα). ΚΑΝΕΝΑΣ λογαριασμός ακόμα.
  async function startPayment() {
    setErr(null); setBusy(true);
    try {
      const r = await api<{ pending_id: string; checkout_url?: string; token?: string; mode?: string; status?: string; reactivation?: boolean }>("/onboarding/register-intent", {
        method: "POST",
        body: JSON.stringify({
          pharmacy_name: company.title || company.name, country: company.country,
          owner_email: admin.email, owner_name: admin.full_name,
          company, package_code: pkgCode || "standard", billing_cycle: billing, sla: sla || undefined,
          seats, payment_method: payMethod, addons: selAddons, network_count: nPh,
          ...(nPh > 1 ? { network_afm_mode: netAfm, network_billing: netAfm === "different" ? netBilling : "single",
            network_members: netAfm === "different" ? members.slice(0, nPh - 1).map(({ msg: _m, loading: _l, ...m }) => m) : [] } : {}),
          card_provider: payChoice === "card_revolut" ? "revolut" : payChoice === "card_viva" ? "viva" : undefined,
          accepted_terms: acceptedTerms, terms_version: TERMS_VERSION,
          referral_code: referralCode.trim() || undefined, promo_code: promoCode.trim() || undefined,
        }),
      });
      if (r.reactivation) setReactivation(true);
      if (r.status === "paid") {                                               // ειδική προσφορά χωρίς πληρωμή
        window.localStorage.setItem("signup_pending", r.pending_id);
        setPendingId(r.pending_id); setBusy(false); return;                    // → κατευθείαν ο κωδικός
      }
      if (r.checkout_url) {                                                    // κάρτα → Viva
        if (typeof window !== "undefined" && r.pending_id) window.localStorage.setItem("signup_pending", r.pending_id);
        window.location.href = r.checkout_url; return;
      }
      if (r.token) {                                                           // κάρτα → παράθυρο Revolut
        const res = await saveCardWithRevolut(r.token, r.mode || "sandbox");
        if (res !== "success") {
          setErr(res === "cancel" ? "Η πληρωμή ακυρώθηκε. Δεν χρεώθηκες. Μπορείς να δοκιμάσεις ξανά." : "Η πληρωμή δεν ολοκληρώθηκε. Δοκίμασε ξανά.");
          setBusy(false); return;
        }
        window.localStorage.setItem("signup_pending", r.pending_id);
        setPendingId(r.pending_id); setBusy(false); return;                    // → αναμονή επιβεβαίωσης & κωδικός
      }
      setBankSubmitted(true); setBusy(false);                                  // (bank fallback — ανενεργό)
    } catch (e) {
      const detail = e instanceof ApiError ? ((e.problem as { detail?: { error?: string } })?.detail?.error) : "";
      setErr(detail === "already_had_trial" || detail === "trial_by_invitation" ? "Έχεις ήδη χρησιμοποιήσει τη δωρεάν δοκιμή — επίλεξε ένα πληρωμένο πακέτο για να συνεχίσεις."
        : detail === "afm_already_registered" ? "Υπάρχει ήδη ενεργή συνδρομή για αυτό το ΑΦΜ."
        : detail === "email_already_registered" ? "Υπάρχει ήδη ενεργή συνδρομή με αυτό το email. Συνδέσου στον λογαριασμό σου."
        : detail === "promo_code_invalid" ? "Ο κωδικός προσφοράς δεν ισχύει για αυτή την επιλογή. Διόρθωσέ τον ή άφησέ τον κενό."
        : detail === "referral_code_invalid" ? "Ο κωδικός σύστασης δεν ισχύει. Διόρθωσέ τον ή άφησέ τον κενό."
        : detail === "network_afms_required" ? "Για ξεχωριστό παραστατικό ανά φαρμακείο χρειάζεται το ΑΦΜ κάθε φαρμακείου."
        : detail === "network_afm_invalid" ? "Ένα από τα ΑΦΜ των φαρμακείων δεν είναι έγκυρο. Έλεγξέ τα."
        : detail === "network_not_for_reactivation" ? "Το ΑΦΜ ή το email ανήκει ήδη σε φαρμακείο μας. Συνδέσου στον λογαριασμό σου και πρόσθεσε τα φαρμακεία από εκεί, ή επικοινώνησε μαζί μας."
        : detail === "offer_locked" ? "Η συνδρομή αυτού του ΑΦΜ είναι σε ειδική προσφορά που ισχύει ακόμη: μπορεί να συνεχίσει μόνο στο ίδιο πακέτο."
        : "Δεν ξεκίνησε η πληρωμή. Δοκίμασε ξανά.");
      setBusy(false);
    }
  }

  // ΤΕΛΙΚΟ ΒΗΜΑ (μετά την πληρωμή): ο πελάτης βάζει κωδικό → δημιουργείται ο λογαριασμός & μπαίνει.
  async function completeRegistration() {
    setErr(null); setBusy(true);
    try {
      const res = await api<RegisterResponse>("/onboarding/register-complete", {
        method: "POST",
        body: JSON.stringify({ pending_id: pendingId, password: admin.password, full_name: admin.full_name || undefined }),
      });
      if (typeof window !== "undefined") {
        window.localStorage.setItem("access_token", res.access_token);
        window.localStorage.setItem("refresh_token", res.refresh_token);
        window.localStorage.removeItem("signup_pending");
      }
      router.push("/onboarding");
    } catch (e) {
      const detail = e instanceof ApiError ? ((e.problem as { detail?: { error?: string } })?.detail?.error) : "";
      setErr(detail === "payment_not_confirmed" ? "Η πληρωμή δεν έχει επιβεβαιωθεί ακόμη — περίμενε λίγο."
        : detail === "already_completed" ? "Ο λογαριασμός δημιουργήθηκε ήδη — πήγαινε στη Σύνδεση."
        : "Η ολοκλήρωση απέτυχε. Δοκίμασε ξανά.");
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-[120] overflow-y-auto bg-slate-50">
      <div className="mx-auto max-w-4xl px-4 py-8">
        {/* header + progress */}
        <div className="mb-6 flex items-center justify-between">
          <a href="/login" className="text-sm text-slate-500 hover:text-slate-700">← Σύνδεση</a>
          <Logo subtitle={false} markClassName="h-8 w-8" />
        </div>
        {reactivation && !trialUsed && (
          <div className="mx-auto mb-4 max-w-2xl rounded-xl border border-brand-200 bg-brand-50 px-4 py-3 text-sm text-brand-800">
            <b>Καλώς ήρθες πάλι!</b> Βρήκαμε τον λογαριασμό σου με ληγμένη/δοκιμαστική συνδρομή. Επίλεξε ένα πληρωμένο πακέτο και μετά την πληρωμή <b>ο ΙΔΙΟΣ λογαριασμός σου ενεργοποιείται ξανά</b> (δεν δημιουργείται νέος). Η δωρεάν δοκιμή δεν είναι διαθέσιμη ξανά.
          </div>
        )}
        {special && (
          <div className="mx-auto mb-4 max-w-2xl rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-3 text-sm text-indigo-900">
            <b>Ειδική προσφορά για το φαρμακείο σου: «{special.name}».</b>{special.public_text ? ` ${special.public_text}` : ""}{" "}
            Ισχύει στο πακέτο <b>{special.package_name || special.package}</b>{special.cycles.length === 1 ? (special.cycles[0] === "yearly" ? " με ετήσια χρέωση" : " με μηνιαία χρέωση") : ""}, για {special.offer_months} {special.offer_months === 1 ? "μήνα" : "μήνες"}.
            {" "}Για όσο διαρκεί, η τιμή μένει ίδια και το πακέτο δεν αλλάζει. Πρόσθετα μπορείς να προσθέσεις κανονικά.
            {pkgCode !== special.package && <span className="mt-1 block font-semibold text-amber-800">Έχεις διαλέξει άλλο πακέτο, οπότε η προσφορά δεν εφαρμόζεται.</span>}
          </div>
        )}
        {trialUsed && (
          <div className="mx-auto mb-4 max-w-2xl rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
            Αυτό το ΑΦΜ έχει <b>ήδη χρησιμοποιήσει τη δωρεάν δοκιμή</b>. Μπορείς να συνεχίσεις επιλέγοντας ένα <b>πληρωμένο πακέτο</b>.
          </div>
        )}
        {pendingId ? (
          <div className="mx-auto max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            {(pendingStatus === "paid" || pendingStatus === "approved") ? (
              <div className="space-y-4">
                <div className="flex items-center gap-2 text-emerald-700"><Check className="h-5 w-5" /><h2 className="text-xl font-bold">Η πληρωμή ολοκληρώθηκε ✓</h2></div>
                <p className="text-sm text-slate-500">Όρισε τον κωδικό σου για να ενεργοποιηθεί ο λογαριασμός. Θα συνδέεσαι με το email <b>{admin.email || "—"}</b>.</p>
                {!admin.full_name && <div><label className={label}>Ονοματεπώνυμο *</label><input className={input} {...A("full_name")} autoComplete="name" /></div>}
                <div>
                  <div className="flex items-center justify-between"><label className={label}>Κωδικός *</label><button type="button" onClick={genPassword} className="mb-1 text-[11px] font-medium text-brand-600 hover:underline">Αυτόματη δημιουργία</button></div>
                  <div className="relative"><input className={`${input} pr-10`} {...A("password")} type={showPw ? "text" : "password"} autoComplete="new-password" /><button type="button" onClick={() => setShowPw((s) => !s)} className="absolute inset-y-0 right-0 grid w-10 place-items-center text-slate-400">{showPw ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button></div>
                  <p className="mt-1 text-[11px] text-slate-400">Τουλάχιστον 8 χαρακτήρες — ή «Αυτόματη δημιουργία».</p>
                </div>
                {err && <div role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{err}</div>}
                <button type="button" disabled={admin.password.length < 8 || busy} onClick={completeRegistration} className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-emerald-700 disabled:opacity-50">{busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />} Ολοκλήρωση & Είσοδος</button>
              </div>
            ) : pendingStatus === "completed" ? (
              <div className="space-y-3 py-4 text-center">
                <Check className="mx-auto h-8 w-8 text-emerald-600" />
                <h2 className="text-lg font-bold text-slate-900">Ο λογαριασμός δημιουργήθηκε ήδη</h2>
                <a href="/login" className="inline-block rounded-lg bg-brand-700 px-5 py-2.5 text-sm font-medium text-white">Σύνδεση</a>
              </div>
            ) : (
              <div className="space-y-3 py-6 text-center">
                <Loader2 className="mx-auto h-8 w-8 animate-spin text-brand-600" />
                <h2 className="text-lg font-bold text-slate-900">Επιβεβαιώνουμε την πληρωμή…</h2>
                <p className="text-sm text-slate-500">Με κάρτα είναι άμεσο. Με <b>IRIS</b> μπορεί να χρειαστούν λίγα λεπτά — μπορείς να περιμένεις εδώ ή να κλείσεις: θα λάβεις <b>email με σύνδεσμο</b> για να ορίσεις τον κωδικό σου μόλις επιβεβαιωθεί.</p>
                <p className="text-xs text-slate-400">Ακύρωσες ή δεν ολοκλήρωσες την πληρωμή;</p>
                <button type="button" onClick={() => { if (typeof window !== "undefined") window.localStorage.removeItem("signup_pending"); window.location.href = "/register"; }} className="text-sm font-medium text-brand-600 hover:underline">Ξεκίνα ξανά</button>
              </div>
            )}
          </div>
        ) : (<>
        <div className="mb-1 h-1.5 overflow-hidden rounded-full bg-slate-200">
          <div className="h-full rounded-full bg-brand-600 transition-all" style={{ width: `${((step + 1) / N) * 100}%` }} />
        </div>
        <div className="mb-6 flex justify-between text-[11px] text-slate-400"><span>Βήμα {step + 1} / {N}</span><span>{Math.round(((step + 1) / N) * 100)}%</span></div>

        <div className="grid gap-6 md:grid-cols-[220px_1fr]">
          {/* step rail */}
          <nav className="hidden space-y-1 md:block">
            {STEPS.map((s, i) => {
              const Icon = s.icon; const done = i < step; const cur = i === step;
              return (
                <div key={i} className={`flex items-start gap-3 rounded-xl p-3 ${cur ? "bg-brand-50 ring-1 ring-brand-200" : ""}`}>
                  <span className={`grid h-9 w-9 shrink-0 place-items-center rounded-lg ${done ? "bg-emerald-100 text-emerald-600" : cur ? "bg-brand-600 text-white" : "bg-slate-100 text-slate-400"}`}>{done ? <Check className="h-4 w-4" /> : <Icon className="h-4 w-4" />}</span>
                  <div className="min-w-0"><div className={`text-sm font-semibold ${cur ? "text-brand-700" : "text-slate-700"}`}>{s.title}</div><div className="text-[11px] text-slate-400">{s.sub}</div></div>
                </div>
              );
            })}
          </nav>

          {/* step content */}
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-6">
            {step === 0 && (
              <div className="space-y-4">
                <h2 className="text-xl font-bold text-slate-900">Στοιχεία Πελάτη</h2>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div><label className={label}>Επωνυμία *</label><input className={input} {...C("name")} placeholder="π.χ. ΦΑΡΜΑΚΕΙΟ Α.Ε." /></div>
                  <div><label className={label}>Διακριτικός Τίτλος</label><input className={input} {...C("title")} /></div>
                </div>
                <div className="grid gap-4 sm:grid-cols-3">
                  <div className="sm:col-span-1">
                    <label className={label}>ΑΦΜ / VAT *</label>
                    <div className="flex gap-1.5">
                      <input className={input} {...C("afm")} placeholder="999999999" inputMode="numeric" />
                      <Tooltip label="Αναζήτηση ΑΑΔΕ"><button type="button" onClick={lookupAade} disabled={aade.loading} className="shrink-0 rounded-lg border border-slate-300 px-2.5 text-slate-600 hover:bg-slate-50">{aade.loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}</button></Tooltip>
                    </div>
                  </div>
                  <div><label className={label}>ΔΟΥ</label><input className={input} {...C("doy")} /></div>
                  <div><label className={label}>Χώρα *</label><select className={input} {...C("country")}><option value="GR">Ελλάδα</option><option value="CY">Κύπρος</option></select></div>
                </div>
                {aade.msg && <p className="text-xs text-slate-500">{aade.msg}</p>}
                {company.afm.trim() && !afmOk && (
                  <p className="text-xs text-rose-600">Το ΑΦΜ δεν είναι έγκυρο — έλεγξε τα 9 ψηφία.</p>
                )}
                {afmErr && (
                  <div role="alert" className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
                    {afmErr} <a href="/login" className="font-semibold underline">Σύνδεση</a> · <a href="/forgot-password" className="font-semibold underline">Ξέχασα τον κωδικό</a>
                  </div>
                )}
                {checking && <p className="flex items-center gap-1.5 text-xs text-slate-400"><Loader2 className="h-3 w-3 animate-spin" /> Ελέγχουμε το ΑΦΜ…</p>}
                {known?.mode === "blocked" && (
                  <div role="alert" className="rounded-xl border border-amber-300 bg-amber-50 p-4">
                    <div className="font-bold text-amber-900">Έχεις ήδη ενεργή συνδρομή</div>
                    <p className="mt-1 text-sm text-amber-800">
                      {known.pharmacy_name ? <>Ο λογαριασμός <b>{known.pharmacy_name}</b> είναι ενεργός.</> : "Αυτό το ΑΦΜ έχει ήδη ενεργή συνδρομή."} Δεν χρειάζεται νέα εγγραφή — απλώς συνδέσου.
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <a href="/login" className="rounded-lg bg-amber-600 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-700">Σύνδεση</a>
                      <a href="/forgot-password" className="rounded-lg border border-amber-300 px-4 py-2 text-sm font-semibold text-amber-800 hover:bg-amber-100">Ξέχασα τον κωδικό</a>
                    </div>
                  </div>
                )}
                {known?.mode === "reactivate" && (
                  <div className="rounded-xl border-2 border-brand-300 bg-brand-50 p-4">
                    <div className="flex items-center gap-2 font-bold text-brand-900">
                      <Check className="h-5 w-5 text-emerald-600" /> Σε βρήκαμε{known.pharmacy_name ? <> — {known.pharmacy_name}</> : null}
                    </div>
                    <p className="mt-1 text-sm text-brand-800">
                      Έχεις ήδη λογαριασμό. <b>Δεν χρειάζεται να ξαναγραφτείς</b> — διάλεξε πακέτο, πλήρωσε και
                      <b> ο ίδιος λογαριασμός σου ενεργοποιείται ξανά</b> με όλα τα δεδομένα σου.
                    </p>
                    <button type="button" onClick={() => { setAcceptedTerms(true); setStep(STEP.PACKAGE); }}
                      className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-5 py-2.5 text-sm font-bold text-white hover:bg-brand-800">
                      Συνέχεια στην πληρωμή →
                    </button>
                    <p className="mt-2 text-[11px] text-brand-600">Η δωρεάν δοκιμή δεν είναι διαθέσιμη ξανά για αυτό το ΑΦΜ.</p>
                  </div>
                )}
                <p className="text-[11px] text-brand-600">Πληκτρολόγησε ΑΦΜ και πάτησε αναζήτηση για αυτόματη συμπλήρωση από ΑΑΔΕ.</p>
                <hr className="border-slate-100" />
                <div className="grid gap-4 sm:grid-cols-2">
                  <div><label className={label}>Email Επικοινωνίας *</label><input className={input} {...C("email")} type="email" /></div>
                  <div><label className={label}>Τηλέφωνο</label><input className={input} {...C("phone")} /></div>
                  <div><label className={label}>Email Τιμολόγησης</label><input className={input} {...C("billing_email")} type="email" /></div>
                  <div><label className={label}>Website</label><input className={input} {...C("website")} placeholder="https://" /></div>
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div><label className={label}>Διεύθυνση</label><input className={input} {...C("address")} /></div>
                  <div><label className={label}>ΤΚ</label><input className={input} {...C("postal_code")} /></div>
                  <div><label className={label}>Πόλη</label><input className={input} {...C("city")} /></div>
                  <div><label className={label}>Περιοχή</label><input className={input} {...C("region")} /></div>
                </div>
                {/* Αποδοχή Όρων Χρήσης — ΥΠΟΧΡΕΩΤΙΚΗ σε αυτό το βήμα· χωρίς αυτήν δεν προχωράει στο επόμενο */}
                <hr className="border-slate-100" />
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5">
                  <label className="flex items-start gap-2 text-xs text-slate-700">
                    <input type="checkbox" checked={acceptedTerms} onChange={(e) => setAcceptedTerms(e.target.checked)} className="mt-0.5 h-4 w-4 shrink-0 rounded border-slate-300 text-brand-600 focus:ring-brand-500" />
                    <span>Αποδέχομαι τους <button type="button" onClick={(e) => { e.preventDefault(); e.stopPropagation(); setShowTerms(true); }} className="font-semibold text-brand-600 underline">Όρους Χρήσης</button> και κατανοώ ότι το RxVision είναι <b>βοηθητικό εργαλείο</b> — η ευθύνη ορθής χρήσης και οι <b>τελικές αποφάσεις (π.χ. κατάθεση συνταγών στα ταμεία)</b> ανήκουν στον φαρμακοποιό.</span>
                  </label>
                  <div className="mt-2.5 flex flex-wrap items-center gap-2">
                    <button type="button" onClick={printTerms} disabled={!acceptedTerms || !(company.name || company.title).trim()}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40">
                      <Printer className="h-3.5 w-3.5" /> Εκτύπωση υπογεγραμμένων όρων
                    </button>
                    {!acceptedTerms
                      ? <span className="text-[11px] text-amber-600">Αποδέξου τους όρους για να συνεχίσεις.</span>
                      : !(company.name || company.title).trim() && <span className="text-[11px] text-amber-600">Συμπλήρωσε την Επωνυμία για να εκτυπωθεί στη σύμβαση.</span>}
                  </div>
                </div>
              </div>
            )}

            {step === 1 && (
              <div className="space-y-5">
                <h2 className="text-xl font-bold text-slate-900">Πακέτο Συνδρομής</h2>
                {company.country !== "CY" && <div>
                  <label className={label}>Η εγγραφή αφορά</label>
                  <div className="grid gap-3 sm:grid-cols-2">
                    {([["single", "Ένα φαρμακείο", "Μία συνδρομή για ένα φαρμακείο."],
                       ["network", "Δίκτυο φαρμακείων", "Πολλά φαρμακεία (π.χ. υποκαταστήματα): μία πληρωμή, ένα παραστατικό, ίδιο πακέτο για όλα."]] as const).map(([v, t1, t2]) => (
                      <button key={v} type="button" onClick={() => setRegType(v)} className={`rounded-xl border-2 p-3 text-left transition ${regType === v ? "border-brand-400 bg-brand-50/50" : "border-slate-200 hover:border-slate-300"}`}>
                        <div className="flex items-center justify-between font-semibold text-slate-900">{t1}{regType === v && <Check className="h-4 w-4 text-brand-600" />}</div>
                        <div className="mt-0.5 text-xs text-slate-500">{t2}</div>
                      </button>
                    ))}
                  </div>
                  {regType === "network" && (
                    <div className="mt-3 space-y-3 rounded-xl border border-brand-100 bg-brand-50/40 p-3">
                      <div className="flex flex-wrap items-center gap-3">
                        <label className="text-sm font-medium text-slate-700" htmlFor="netCount">Πόσα φαρμακεία;</label>
                        <input id="netCount" type="number" min={2} max={50} value={netCount}
                          onChange={(e) => setNetCount(Math.max(0, Math.min(50, Number(e.target.value) || 0)))}
                          className="w-24 rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-brand-500 focus:outline-none" />
                        <span className="text-xs text-slate-500">μαζί με αυτό που γράφετε τώρα (το κεντρικό)</span>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <button type="button" onClick={() => setNetAfm("same")} className={`rounded-lg border px-3 py-1.5 text-sm ${netAfm === "same" ? "border-brand-500 bg-white font-semibold text-brand-700" : "border-slate-300 bg-white text-slate-600"}`}>Ίδιο ΑΦΜ (υποκαταστήματα)</button>
                        <button type="button" onClick={() => setNetAfm("different")} className={`rounded-lg border px-3 py-1.5 text-sm ${netAfm === "different" ? "border-brand-500 bg-white font-semibold text-brand-700" : "border-slate-300 bg-white text-slate-600"}`}>Διαφορετικά ΑΦΜ</button>
                      </div>
                      {netAfm === "different" ? (
                        <div className="space-y-2">
                          <div className="text-sm font-medium text-slate-700">Πώς θέλετε να τιμολογείστε;</div>
                          <div className="flex flex-wrap gap-2">
                            <button type="button" onClick={() => setNetBilling("single")} className={`rounded-lg border px-3 py-1.5 text-sm ${netBilling === "single" ? "border-brand-500 bg-white font-semibold text-brand-700" : "border-slate-300 bg-white text-slate-600"}`}>Ένα παραστατικό για όλα (στο ΑΦΜ σας)</button>
                            <button type="button" onClick={() => setNetBilling("per_pharmacy")} className={`rounded-lg border px-3 py-1.5 text-sm ${netBilling === "per_pharmacy" ? "border-brand-500 bg-white font-semibold text-brand-700" : "border-slate-300 bg-white text-slate-600"}`}>Ξεχωριστό παραστατικό ανά φαρμακείο</button>
                          </div>
                          {netBilling === "single" ? (
                            <p className="text-xs text-slate-600">Πληρώνετε μία φορά και παίρνετε ένα παραστατικό στο ΑΦΜ αυτής της εγγραφής. Τα στοιχεία κάθε φαρμακείου τα φέρνει η ΗΔΥΚΑ όταν το συνδέσετε.</p>
                          ) : (
                            <div className="space-y-2">
                              <p className="text-xs text-slate-600">Πληρώνετε μία φορά με μία κάρτα· βγαίνει ένα παραστατικό για κάθε φαρμακείο στο δικό του ΑΦΜ. Γράψτε τώρα τα ΑΦΜ των υπόλοιπων φαρμακείων (το 1ο είναι αυτό της εγγραφής).</p>
                              {members.slice(0, nPh - 1).map((m, i) => (
                                <div key={i} className="rounded-lg border border-slate-200 bg-white p-2">
                                  <div className="flex items-center gap-2">
                                    <span className="w-24 shrink-0 text-xs font-semibold text-slate-500">Φαρμακείο {i + 2}</span>
                                    <input inputMode="numeric" maxLength={9} placeholder="ΑΦΜ" value={m.afm}
                                      onChange={(e) => setMember(i, { afm: e.target.value.replace(/\D/g, "").slice(0, 9), msg: undefined })}
                                      onBlur={() => { if (validAfm(m.afm) && !m.title) lookupMember(i); }}
                                      className={`w-32 rounded-lg border px-2.5 py-1.5 text-sm focus:outline-none ${m.afm && !validAfm(m.afm) ? "border-rose-400" : "border-slate-300 focus:border-brand-500"}`} />
                                    <button type="button" onClick={() => lookupMember(i)} disabled={m.loading} className="shrink-0 rounded-lg border border-slate-300 px-2 py-1.5 text-slate-600 hover:bg-slate-50" aria-label="Αναζήτηση ΑΑΔΕ">
                                      {m.loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                                    </button>
                                    <span className="min-w-0 truncate text-xs text-slate-600">{m.msg || (m.afm && !validAfm(m.afm) ? "Μη έγκυρο ΑΦΜ." : "")}</span>
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      ) : (
                        <p className="text-xs text-slate-600">Πληρώνετε μία φορά για όλα τα φαρμακεία και παίρνετε ένα παραστατικό. Μετά την εγγραφή, από τις <b>Ρυθμίσεις → Δίκτυο φαρμακείων</b> ενεργοποιείτε ένα-ένα τα φαρμακεία σας (κωδικοί ΗΔΥΚΑ και χρήστες για το καθένα).</p>
                      )}
                    </div>
                  )}
                </div>}
                {pkgs.length === 0 ? (
                  <div className="rounded-xl border border-slate-200 p-4 text-sm text-slate-500">Φόρτωση πακέτων…</div>
                ) : (
                  <div>
                    <label className={label}>Επιλογή Πακέτου</label>
                    <div className="grid gap-3 sm:grid-cols-2">
                      {pkgs.map((p) => {
                        const pp = (billing === "yearly" ? p.price_yearly : p.price_monthly) ?? 0;
                        const sel = p._id === pkgCode;
                        return (
                          <button key={p._id} type="button" onClick={() => choosePkg(p._id)} className={`rounded-xl border-2 p-4 text-left transition ${sel ? "border-brand-400 bg-brand-50/50" : "border-slate-200 hover:border-slate-300"}`}>
                            <div className="flex items-center justify-between"><div className="font-semibold text-slate-900">{p.name || p._id}</div>{sel && <Check className="h-4 w-4 text-brand-600" />}</div>
                            {p.description && <div className="mt-0.5 text-xs text-slate-500">{p.description}</div>}
                            <div className="mt-2 text-xl font-bold text-brand-700">{eur(pp)}<span className="text-xs font-normal text-slate-400">/{billing === "yearly" ? "έτος" : "μήνα"}{p.price_includes_vat ? "" : " + ΦΠΑ"}</span></div>
                                                      </button>
                        );
                      })}
                    </div>
                  </div>
                )}
                {cycles.length > 0 && (
                  <div>
                    <label className={label}>Κύκλος Τιμολόγησης</label>
                    <div className={`grid gap-3 ${cycles.length > 1 ? "grid-cols-2" : "grid-cols-1"}`}>
                      {cycles.map((bc) => (
                        <button key={bc} type="button" onClick={() => setBilling(bc)} className={`rounded-xl border-2 p-3 text-left ${billing === bc ? "border-brand-400 bg-brand-50/50" : "border-slate-200"}`}>
                          <div className="font-medium text-slate-800">{bc === "monthly" ? "Μηνιαία" : "Ετήσια"}</div>
                          <div className="text-xs text-slate-500">{bc === "monthly" ? eur(pkg?.price_monthly ?? 0) + "/μήνα" : eur(pkg?.price_yearly ?? 0) + "/έτος"}</div>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {slaTiers.length > 0 && (
                  <div>
                    <label className={label}>SLA / Υποστήριξη</label>
                    <div className="grid gap-3 sm:grid-cols-2">
                      {slaTiers.map((s) => (
                        <button key={s._id} type="button" onClick={() => setSla(s._id)} className={`rounded-xl border-2 p-3 text-left ${sla === s._id ? "border-brand-400 bg-brand-50/50" : "border-slate-200"}`}>
                          <div className="font-medium text-slate-800">{s.name || s._id}</div>
                          <div className="text-xs text-slate-500">{s.description || (s.response_hours ? `Απόκριση ${s.response_hours}ω` : "")}{s.channels ? ` · ${s.channels}` : ""}</div>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {/* add-ons (à-la-carte, optional) */}
                {availAddons.length > 0 && (
                  <div>
                    <label className={label}>Πρόσθετα (προαιρετικά)</label>
                    <div className="grid gap-2 sm:grid-cols-2">
                      {availAddons.map((a) => {
                        const on = selAddons.includes(a._id);
                        const ap = (yearly ? a.price_yearly : a.price_monthly) ?? 0;
                        return (
                          <button key={a._id} type="button" onClick={() => setSelAddons((s) => on ? s.filter((x) => x !== a._id) : [...s, a._id])}
                            className={`flex items-start gap-2 rounded-xl border-2 p-3 text-left transition ${on ? "border-brand-400 bg-brand-50/50" : "border-slate-200 hover:border-slate-300"}`}>
                            <span className={`mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded border ${on ? "border-brand-600 bg-brand-600 text-white" : "border-slate-300"}`}>{on && <Check className="h-3 w-3" />}</span>
                            <span className="min-w-0 flex-1">
                              <span className="flex items-center justify-between gap-2"><span className="font-medium text-slate-800">{a.icon} {a.name}</span><span className="shrink-0 text-sm font-bold text-brand-700">+{eur(ap)}<span className="text-[10px] font-normal text-slate-400">/{per}</span></span></span>
                              {a.description && <span className="mt-0.5 block text-[11px] text-slate-500">{a.description}</span>}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
                {/* Χρήστες: ΡΗΤΗ ερώτηση αν θέλει έξτρα· το stepper εμφανίζεται μόνο αν πει «ναι»,
                    ώστε να μη χρεωθεί ποτέ από άθελη κίνηση. */}
                  <div>
                    <label className={label}>Χρήστες</label>
                    <p className="mt-1 text-sm text-slate-700">
                      Το πακέτο περιλαμβάνει <b>{includedFree} {includedFree === 1 ? "χρήστη" : "χρήστες"}</b> στην τιμή του.
                    </p>
                    <div className="mt-2 grid gap-2 sm:grid-cols-2">
                      <button type="button" onClick={() => { setWantsExtra(false); setSeats(includedFree); }}
                        className={`rounded-xl border-2 px-4 py-3 text-left text-sm transition ${!wantsExtra ? "border-brand-500 bg-brand-50" : "border-slate-200 hover:border-slate-300"}`}>
                        <span className="block font-semibold text-slate-900">Μου αρκούν</span>
                        <span className="block text-xs text-slate-500">Καμία επιπλέον χρέωση</span>
                      </button>
                      <button type="button" onClick={() => { setWantsExtra(true); setSeats((n) => Math.max(includedFree + 1, n)); }}
                        className={`rounded-xl border-2 px-4 py-3 text-left text-sm transition ${wantsExtra ? "border-brand-500 bg-brand-50" : "border-slate-200 hover:border-slate-300"}`}>
                        <span className="block font-semibold text-slate-900">Θέλω επιπλέον</span>
                        <span className="block text-xs text-slate-500">{eur(extraRate)} ανά χρήστη/{per}</span>
                      </button>
                    </div>
                    {wantsExtra && (
                      <div className="mt-3 flex flex-wrap items-center gap-3">
                        <div className="inline-flex items-center gap-1 rounded-xl border border-slate-300 p-1">
                          <button type="button" disabled={seats <= includedFree} onClick={() => setSeats((n) => Math.max(includedFree, n - 1))} className="grid h-9 w-9 shrink-0 place-items-center rounded-lg text-lg text-slate-600 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-30">−</button>
                          <input type="number" min={includedFree} value={seats} onChange={(e) => setSeats(Math.max(includedFree, parseInt(e.target.value) || includedFree))} className="w-16 border-0 bg-transparent text-center text-sm font-medium text-slate-900 focus:outline-none focus:ring-0 [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none" />
                          <button type="button" onClick={() => setSeats((n) => n + 1)} className="grid h-9 w-9 shrink-0 place-items-center rounded-lg text-lg text-slate-600 hover:bg-slate-100">+</button>
                        </div>
                        <p className="text-sm text-slate-600">
                          σύνολο χρηστών · <b>{extraUsers}</b> επιπλέον × {eur(extraRate)} = <b>{eur(extraTotal)}</b>/{per}
                        </p>
                      </div>
                    )}
                  </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                  <div className="mb-2 text-xs font-semibold text-slate-500">Ανάλυση κόστους ({yearly ? "ετήσια" : "μηνιαία"})</div>
                  <dl className="space-y-1.5 text-sm">
                    <div className="flex justify-between"><dt className="text-slate-600">{pkg?.name || "Πακέτο"}</dt><dd className="shrink-0 pl-3 font-medium text-slate-800">{eur(basePrice)}</dd></div>
                    <div className="flex justify-between"><dt className="text-slate-600">SLA{slaObj?.name ? ` · ${slaObj.name}` : ""}</dt><dd className="shrink-0 pl-3 font-medium text-slate-800">{slaPrice ? eur(slaPrice) : "—"}</dd></div>
                    <div className="flex justify-between"><dt className="text-slate-600">Επιπλέον χρήστες {extraUsers > 0 ? `(${extraUsers} × ${eur(extraRate)})` : ""}</dt><dd className="shrink-0 pl-3 font-medium text-slate-800">{extraTotal ? eur(extraTotal) : "—"}</dd></div>
                    {availAddons.filter((a) => selAddons.includes(a._id)).map((a) => (
                      <div key={a._id} className="flex justify-between"><dt className="text-slate-600">{a.icon} {a.name}</dt><dd className="shrink-0 pl-3 font-medium text-slate-800">{eur((yearly ? a.price_yearly : a.price_monthly) ?? 0)}</dd></div>
                    ))}
                    {nPh > 1 && (
                      <div className="flex justify-between border-t border-slate-200 pt-2"><dt className="text-slate-600">Ανά φαρμακείο {eur(perPharmacy)} × {nPh} φαρμακεία</dt><dd className="shrink-0 pl-3 font-medium text-slate-800">{eur(price)}</dd></div>
                    )}
                      <>
                        <div className="flex justify-between border-t border-slate-200 pt-2"><dt className="text-slate-600">Καθαρή αξία</dt><dd className="shrink-0 pl-3 font-medium text-slate-800">{eur2(netPrice)}</dd></div>
                        <div className="flex justify-between"><dt className="text-slate-600">Φ.Π.Α {vatRate}%</dt><dd className="shrink-0 pl-3 font-medium text-slate-800">{eur2(vatAmount)}</dd></div>
                      </>
                    <div className="mt-1 flex justify-between border-t border-slate-200 pt-2 text-base"><dt className="font-semibold text-slate-900">Τελική τιμή</dt><dd className={`font-bold ${offerOk && (offer!.discount_gross > 0 || !!offer!.sponsor) ? "text-slate-400 line-through" : "text-brand-700"}`}>{eur2(grossPrice)}<span className="text-xs font-normal text-slate-400">/{per}</span></dd></div>
                    {offerOk && (offer!.discount_gross > 0 || !!offer!.sponsor) && (
                      <>
                        {offer!.promotions.filter((p) => p.discount_net > 0).map((p) => (
                          <div key={p.name} className="flex justify-between text-emerald-700"><dt>Προσφορά «{p.name}»</dt><dd className="shrink-0 pl-3 font-medium">έκπτωση</dd></div>
                        ))}
                        {offer!.sponsor && (
                          <div className="flex justify-between text-emerald-700"><dt>Το πληρώνει {offer!.sponsor.name || "ο χορηγός"}{offer!.sponsor.pct < 100 ? ` (${offer!.sponsor.pct}% του πακέτου)` : ""}</dt><dd className="shrink-0 pl-3 font-medium">−{eur2(offer!.sponsor.gross)}</dd></div>
                        )}
                        <div className="flex justify-between text-base"><dt className="font-semibold text-slate-900">Πληρώνεις τώρα</dt><dd className="font-bold text-brand-700">{payable > 0 ? eur2(payable) : "Τίποτα"}{offer!.discount_gross > 0 && <span className="text-xs font-normal text-emerald-700"> (έκπτωση −{eur2(offer!.discount_gross)})</span>}</dd></div>
                        {!offer!.lock_text && <p className="text-[11px] text-slate-400">Η έκπτωση αφορά την πρώτη πληρωμή. Από την ανανέωση ισχύει η κανονική τιμή.</p>}
                        {offer!.sponsor && <p className="text-[11px] text-slate-400">Η κάλυψη ισχύει για ένα έτος. Μετά, η συνδρομή ανανεώνεται με την κανονική τιμή και την πληρώνεις εσύ. Θα σου το θυμίσουμε έναν μήνα πριν.</p>}
                      </>
                    )}
                    {offerOk && offer!.lock_text && (
                      <div className="flex items-center gap-1.5 text-emerald-700"><Check className="h-4 w-4" /> <span>Κλειδωμένη τιμή πακέτου: {offer!.lock_text}{offer!.lock_until ? ` (έως ${new Date(offer!.lock_until).toLocaleDateString("el-GR")})` : ""}</span></div>
                    )}
                    {offerOk && offer!.promotions.flatMap((p) => p.gifts).map((g, i) => (
                      <div key={i} className="flex items-center gap-1.5 text-emerald-700"><Gift className="h-4 w-4" /> <span>{g.text}</span></div>
                    ))}
                  </dl>
                  <div className="mt-3 space-y-2 border-t border-slate-200 pt-3">
                    <div className="text-xs font-semibold text-slate-500">Έχεις κωδικό;</div>
                    <div className="grid gap-2 sm:grid-cols-2">
                      <div>
                        <input value={referralCode} onChange={(e) => setReferralCode(e.target.value.toUpperCase())} placeholder="Κωδικός σύστασης (RX-…)" className={input} />
                        {referralCode.trim() && offer?.referral_valid === false && <p className="mt-1 text-[11px] text-red-600">Ο κωδικός σύστασης δεν ισχύει.</p>}
                        {referralCode.trim() && offer?.referral_valid && <p className="mt-1 text-[11px] text-emerald-700">✓ Ισχύει</p>}
                      </div>
                      <div>
                        <input value={promoCode} onChange={(e) => setPromoCode(e.target.value.toUpperCase())} placeholder="Κωδικός προσφοράς" className={input} />
                        {promoCode.trim() && offer?.promo_code_valid === false && <p className="mt-1 text-[11px] text-red-600">Δεν ισχύει για αυτή την επιλογή.</p>}
                        {promoCode.trim() && offer?.promo_code_valid && <p className="mt-1 text-[11px] text-emerald-700">✓ Ισχύει</p>}
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {step === STEP.OWNER && (
              <div className="space-y-4">
                <h2 className="text-xl font-bold text-slate-900">Στοιχεία Owner</h2>
                <div className="rounded-xl bg-brand-50 p-3 text-sm text-brand-800"><b>Ο κύριος χρήστης (owner).</b> Ο κωδικός σύνδεσης ορίζεται <b>στο τελευταίο βήμα</b>.</div>
                <div><label className={label}>Ονοματεπώνυμο *</label><input className={input} {...A("full_name")} autoComplete="name" /></div>
                <div><label className={label}>Email (username) *</label><input className={input} {...A("email")} type="email" autoComplete="email" /><p className="mt-1 text-[11px] text-slate-400">Θα χρησιμοποιηθεί για σύνδεση & ειδοποιήσεις.</p></div>
              </div>
            )}

            {step === STEP.PAYMENT && (
              <div className="space-y-4">
                <h2 className="text-xl font-bold text-slate-900">Πληρωμή</h2>
                <p className="text-sm text-slate-500">Ο λογαριασμός <b>ενεργοποιείται μόλις ολοκληρωθεί η πληρωμή</b>. Ο κωδικός σύνδεσης ορίζεται αμέσως μετά.</p>
                <div className="grid gap-3 sm:grid-cols-2">
                  {payMethods.map((m) => {
                    const card = m.id.startsWith("card"); const active = payChoice === m.id;
                    return (
                      <button key={m.id} type="button" onClick={() => setPayChoice(m.id)} className={`rounded-xl border-2 p-4 text-left ${active ? "border-brand-400 bg-brand-50/50" : "border-slate-200 hover:border-slate-300"}`}>
                        <div className="flex items-center gap-2 font-semibold text-slate-900">{card ? <CreditCard className="h-4 w-4 text-brand-600" /> : <Landmark className="h-4 w-4 text-brand-600" />} {m.label.el} {active && <Check className="ml-auto h-4 w-4 text-brand-600" />}</div>
                        <div className="mt-1 text-xs text-slate-500">{card ? "Πληρωμή τώρα (κάρτα ή IRIS). Η κάρτα αποθηκεύεται για ανανεώσεις & χρεώσεις υπηρεσιών." : "Θα ελεγχθεί/πιστοποιηθεί η κατάθεση από εμάς και θα λάβεις link στο email για να ολοκληρώσεις."}</div>
                      </button>
                    );
                  })}
                </div>
                {payMethods.length === 0 && (
                  <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-700">Δεν υπάρχει διαθέσιμος τρόπος πληρωμής αυτή τη στιγμή — επικοινώνησε μαζί μας.</div>
                )}
                <div className="rounded-xl bg-brand-50/60 p-3 text-xs text-brand-800">
                  <b>Σύνοψη:</b> {company.title || company.name || "—"}{nPh > 1 ? ` · Δίκτυο ${nPh} φαρμακείων${netAfm === "different" && netBilling === "per_pharmacy" ? ` (${nPh} παραστατικά)` : ""}` : ""} · {pkg?.name || pkgCode} · {yearly ? "ετήσια" : "μηνιαία"} · {seats} χρήστες · SLA: {slaObj?.name || sla || "—"} · <b>Πληρωτέο τώρα: {eur2(payable)}</b> (με ΦΠΑ){offerOk && offer!.promotions.length > 0 ? ` · ${offer!.promotions.map((p) => p.name).join(", ")}` : ""}
                </div>
                {offerOk && payable === 0 && (
                  <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">Δεν χρειάζεται πληρωμή: η συνδρομή καλύπτεται από την προσφορά. Πάτα «Ολοκλήρωση εγγραφής» για να ορίσεις τον κωδικό σου.</div>
                )}
                {payMethod === "card" && payChoice && !(offerOk && payable === 0) && (
                  <div className="rounded-xl border border-slate-200 p-3 text-xs text-slate-500">Θα μεταφερθείς σε ασφαλές περιβάλλον {cardProviderName} για την πληρωμή <b>{eur2(payable)}</b> (με ΦΠΑ). Μόλις ολοκληρωθεί, επιστρέφεις για να ορίσεις τον κωδικό σου.</div>
                )}
                {bankSubmitted && (
                  <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">Το αίτημα καταχωρήθηκε. Μόλις <b>πιστοποιήσουμε την κατάθεση</b>, θα λάβεις email με link για να ολοκληρώσεις την εγγραφή.</div>
                )}
                <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">✓ Οι <button type="button" onClick={() => setShowTerms(true)} className="font-semibold underline">Όροι Χρήσης</button> έχουν γίνει αποδεκτοί στο 1ο βήμα.</div>
                {err && <div role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{err}</div>}
              </div>
            )}

            {/* nav */}
            {!bankSubmitted && (
            <div className="mt-6 flex items-center justify-between">
              <button type="button" onClick={() => setStep((s) => Math.max(0, s - 1))} className={`inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-700 ${step === 0 ? "invisible" : ""}`}><ArrowLeft className="h-4 w-4" /> Προηγούμενο</button>
              {step < N - 1 ? (
                <button type="button" disabled={!canNext} onClick={goNext} className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-5 py-2.5 text-sm font-medium text-white hover:bg-brand-800 disabled:opacity-50">Επόμενο <ArrowRight className="h-4 w-4" /></button>
              ) : (
                <button type="button" disabled={!payChoice || busy || !acceptedTerms} onClick={startPayment} className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-emerald-700 disabled:opacity-50">{busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <CreditCard className="h-4 w-4" />} {offerOk && payable === 0 ? "Ολοκλήρωση εγγραφής" : payMethod === "card" ? `Πλήρωσε ${eur2(payable)}` : "Καταχώρηση αιτήματος"}</button>
              )}
            </div>
            )}
          </div>
        </div>
        </>)}
        <div className="mt-8">
          <PoweredBy />
        </div>
      </div>

      {/* Modal ανάγνωσης Όρων ΜΕΣΑ στην εγγραφή — «Κλείσιμο» επιστρέφει ακριβώς εκεί που ήταν (χωρίς πλοήγηση) */}
      {showTerms && (
        <div onClick={() => setShowTerms(false)} className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/50 p-4">
          <div onClick={(e) => e.stopPropagation()} className="my-8 w-full max-w-2xl rounded-2xl bg-white p-6 shadow-2xl">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-lg font-bold text-slate-900">Όροι Χρήσης</h3>
              <button type="button" onClick={() => setShowTerms(false)} className="text-slate-400 hover:text-slate-600">✕</button>
            </div>
            <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800"><b>Το RxVision είναι βοηθητικό εργαλείο.</b> Η ευθύνη ορθής χρήσης & οι τελικές αποφάσεις (π.χ. κατάθεση συνταγών στα ταμεία) ανήκουν στον φαρμακοποιό.</div>
            <div className="max-h-[55vh] space-y-3 overflow-y-auto pr-1">
              {TERMS_SECTIONS.map(([h, b]) => (
                <div key={h}>
                  <div className="text-sm font-semibold text-slate-800">{h}</div>
                  <p className="mt-0.5 text-sm leading-relaxed text-slate-600">{b}</p>
                </div>
              ))}
            </div>
            <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
              <button type="button" onClick={printTerms} disabled={!acceptedTerms} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50 disabled:opacity-40"><Printer className="h-3.5 w-3.5" /> Εκτύπωση</button>
              <button type="button" onClick={() => setShowTerms(false)} className="rounded-lg bg-brand-700 px-5 py-2 text-sm font-semibold text-white hover:bg-brand-800">Κλείσιμο & επιστροφή</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
