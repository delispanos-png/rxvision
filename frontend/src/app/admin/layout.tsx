"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  History, LayoutGrid, Users, UserCog, Mail, Server, Wrench, BarChart3, CreditCard, Receipt,
  LogOut, PlugZap, Menu, X, Layers, Cloud, ScrollText, Boxes, Settings, ChevronDown,
  ChevronRight, Percent, Brain, Bell, Sparkles, MessageSquare, Activity, ArrowUpCircle,
  Landmark, Bot, Wallet, Smartphone, Network, Database, Clock, FileText, Megaphone,
  ShieldCheck, ShieldAlert, FlaskConical, Headset, BadgePercent, Handshake } from "lucide-react";
import { adminApi, adminTokens, ApiError } from "@/lib/adminClient";
import { PoweredBy } from "@/components/brand/PoweredBy";
import { LogoMark } from "@/components/brand/Logo";
import { APP_VERSION } from "@/lib/version";

// Πίνακας — always visible, standalone entry above the grouped circuits.
const HOME = { label: "Πίνακας", icon: LayoutGrid, href: "/admin", section: "dashboard:read" };

// CloudOn console — organised into logical circuits (ομάδες συναφών ενοτήτων). Each group is
// collapsible; the one containing the active page auto-expands.
const GROUPS: { label: string; icon: typeof LayoutGrid; items: { label: string; icon: typeof LayoutGrid; href: string; section: string }[] }[] = [
  {
    label: "Πελάτες & Συνδρομές", icon: Users, items: [
      { label: "Συνδρομητές", icon: Users, href: "/admin/subscribers", section: "tenants:read" },
      { label: "Προωθητικές ενέργειες", icon: BadgePercent, href: "/admin/promotions", section: "promotions:read" },
      { label: "Χορηγοί", icon: Handshake, href: "/admin/sponsors", section: "promotions:read" },
      { label: "Ζωντανή υποστήριξη", icon: Headset, href: "/admin/support-live", section: "support:live" },
      { label: "Δίκτυο φαρμακείων", icon: Network, href: "/admin/network", section: "tenants:read" },
      { label: "Συνδρομές", icon: CreditCard, href: "/admin/subscriptions", section: "subscriptions:read" },
      { label: "Πακέτα & SLA", icon: Boxes, href: "/admin/packages", section: "packages:read" },
      { label: "Add-ons", icon: Sparkles, href: "/admin/addons", section: "packages:read" },
      { label: "Έτοιμος κατάλογος", icon: Boxes, href: "/admin/catalog-seed", section: "tenants:read" },
      { label: "Κατάλογος ειδών Κύπρου", icon: Boxes, href: "/admin/cy-catalog", section: "tenants:read" },
      { label: "Εμπορικά προγράμματα", icon: PlugZap, href: "/admin/commercial-systems", section: "integrations:read" },
      { label: "SoftOne ERP φαρμακείων", icon: PlugZap, href: "/admin/softone-erp", section: "integrations:read" },
      { label: "Δοκιμές δυνατοτήτων", icon: FlaskConical, href: "/admin/module-trials", section: "subscriptions:read" },
      { label: "Προμήθειες e-shop", icon: Receipt, href: "/admin/eshop-fees", section: "eshop_fees:read" },
      { label: "Αλλαγές πακέτου", icon: ArrowUpCircle, href: "/admin/plan-changes", section: "subscriptions:read" },
      { label: "Κύκλος ζωής", icon: Clock, href: "/admin/lifecycle", section: "subscriptions:read" },
      { label: "Εκκρεμείς εγγραφές", icon: Clock, href: "/admin/pending", section: "tenants:read" },
      { label: "Leads & Conversions", icon: Users, href: "/admin/leads", section: "leads:read" },
      { label: "Newsletter", icon: Mail, href: "/admin/newsletter", section: "newsletter:read" },
      { label: "Ανακοινώσεις πελατών", icon: Megaphone, href: "/admin/announcements", section: "content:read" },
      { label: "Τι νέο υπάρχει", icon: Sparkles, href: "/admin/release-notes", section: "content:read" },
      { label: "Αξιολογήσεις", icon: MessageSquare, href: "/admin/feedback", section: "feedback:read" },
    ],
  },
  {
    label: "Χρεώσεις & Πληρωμές", icon: Wallet, items: [
      { label: "Τιμολόγηση", icon: Receipt, href: "/admin/billing", section: "billing:read" },
      { label: "Παραστατικά", icon: FileText, href: "/admin/invoices", section: "invoices:read" },
      { label: "Ανοιχτά υπόλοιπα", icon: Wallet, href: "/admin/open-balances", section: "billing:read" },
      { label: "Τρόποι πληρωμής", icon: Wallet, href: "/admin/payments", section: "billing:read" },
      { label: "Διατίμηση / Κέρδος", icon: Percent, href: "/admin/markup", section: "markup:read" },
      { label: "Μηνύματα & Credits", icon: MessageSquare, href: "/admin/credit-packages", section: "packages:read" },
    ],
  },
  {
    label: "Κρατικές διασυνδέσεις", icon: Landmark, items: [
      { label: "ΑΑΔΕ", icon: Landmark, href: "/admin/aade", section: "tenants:read" },
      { label: "SoftOne / myDATA", icon: Receipt, href: "/admin/softone", section: "integrations:read" },
      { label: "Διασύνδεση ΗΔΥΚΑ", icon: PlugZap, href: "/admin/idika", section: "integrations:read" },
    ],
  },
  {
    label: "AI & Κλινικά", icon: Brain, items: [
      { label: "AI Providers", icon: Bot, href: "/admin/ai-providers", section: "integrations:read" },
      { label: "PharmaCat — Βάση γνώσης", icon: Brain, href: "/admin/pharmacat-kb", section: "pharmacat:read" },
    ],
  },
  {
    label: "Λειτουργία & Παρακολούθηση", icon: Activity, items: [
      { label: "Επισκεψιμότητα", icon: BarChart3, href: "/admin/health", section: "monitoring:read" },
      { label: "Συνδεδεμένοι", icon: Activity, href: "/admin/sessions", section: "monitoring:sessions" },
      { label: "Ιστορικό συνδέσεων", icon: History, href: "/admin/session-history", section: "monitoring:sessions" },
      { label: "Ειδοποιήσεις", icon: Bell, href: "/admin/notifications", section: "comms:read" },
      { label: "SMS ιδιοκτήτη", icon: Smartphone, href: "/admin/alerts", section: "comms:read" },
      { label: "Αρχείο ενεργειών", icon: ScrollText, href: "/admin/audit-logs", section: "monitoring:audit" },
      { label: "Πρόσβαση & αυτοματισμοί", icon: ShieldAlert, href: "/admin/access-policy", section: "monitoring:audit" },
    ],
  },
  {
    label: "Σύστημα", icon: Settings, items: [
      { label: "Χρήστες", icon: UserCog, href: "/admin/staff", section: "staff:read" },
      { label: "Ομάδες & δικαιώματα", icon: ShieldCheck, href: "/admin/groups", section: "staff:read" },
      { label: "Ομάδες ταμείων", icon: Layers, href: "/admin/fund-groups", section: "fund_groups:read" },
      { label: "Υποδομή / Cloud", icon: Cloud, href: "/admin/cloud", section: "cloud:read" },
      { label: "Αυτοδιόρθωση", icon: Activity, href: "/admin/self-heal", section: "cloud:read" },
      { label: "Ρυθμίσεις SMTP", icon: Server, href: "/admin/smtp", section: "system:read" },
      { label: "Ενσωματώσεις", icon: BarChart3, href: "/admin/integrations", section: "integrations:read" },
      { label: "Πύλη Πελατών", icon: Smartphone, href: "/admin/portal", section: "system:read" },
      { label: "Διατήρηση δεδομένων", icon: Database, href: "/admin/data-retention", section: "system:read" },
      { label: "Συντήρηση", icon: Wrench, href: "/admin/maintenance", section: "system:read" },
    ],
  },
];

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [email, setEmail] = useState<string | null>(null);
  const [access, setAccess] = useState<{ super_admin: boolean; permissions: string[] } | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({});
  const isLogin = pathname === "/admin/login";

  useEffect(() => {
    if (isLogin) return;
    adminApi<{ email: string; super_admin: boolean; permissions: string[] }>("/platform/auth/me")
      .then((me) => { setEmail(me.email); setAccess({ super_admin: me.super_admin, permissions: me.permissions || [] }); })
      .catch((e) => { if (e instanceof ApiError) router.replace("/admin/login"); });
  }, [isLogin, pathname, router]);

  useEffect(() => { setMobileOpen(false); }, [pathname]);  // close drawer on navigate

  // ΑΠΟΣΤΟΛΗ EMAIL: αν δεν λειτουργεί, κόκκινη μπάρα σε ΚΑΘΕ σελίδα μόλις συνδεθείς (19/10/2026 —
  // 12 ημέρες χωρίς κανένα email, χωρίς να το ξέρει κανείς). Ξαναρωτά σε κάθε αλλαγή σελίδας + κάθε 5΄.
  const [mailHealth, setMailHealth] = useState<{ ok: boolean | null; error?: string; failing_since?: string } | null>(null);
  // Κατάλογος ΗΔΥΚΑ (τιμές συνταγογραφούμενων): καθημερινά· αποτυχία Ή >2 ημέρες χωρίς επιτυχία = μπάρα
  const [rxCat, setRxCat] = useState<{ ok: boolean | null; error?: string; last_ok_at?: string; failing_since?: string } | null>(null);
  useEffect(() => {
    if (isLogin) return;
    const load = () => {
      adminApi<{ ok: boolean | null; error?: string; failing_since?: string }>("/admin/smtp/health")
        .then(setMailHealth).catch(() => {});
      adminApi<{ ok: boolean | null; error?: string; last_ok_at?: string; failing_since?: string }>("/admin/hdika-catalog/health")
        .then(setRxCat).catch(() => {});
    };
    load();
    const h = setInterval(load, 300_000);
    return () => clearInterval(h);
  }, [isLogin, pathname]);

  if (isLogin) return <div className="min-h-screen bg-slate-900">{children}</div>;

  // `section` είναι πλέον κλειδί δικαιώματος (π.χ. "billing:read"). Όσο δεν έχει
  // απαντήσει το /auth/me δείχνουμε τα πάντα — το backend είναι η πηγή αλήθειας και
  // θα απαντήσει 403· έτσι το μενού δεν «αναβοσβήνει» στο φόρτωμα.
  const canSee = (perm: string) =>
    !access || access.super_admin || access.permissions.includes("*") || access.permissions.includes(perm);
  const isActive = (href: string) => pathname === href || pathname.startsWith(href + "/");

  function logout() {
    adminTokens.clear();
    router.replace("/admin/login");
  }

  const itemCls = (active: boolean) =>
    `flex items-center gap-3 rounded-lg px-3 py-2 text-sm ${active ? "bg-indigo-50 font-medium text-indigo-700" : "text-slate-600 hover:bg-slate-50"}`;

  return (
    <div className="flex min-h-screen bg-slate-100 dark:bg-slate-950">
      {mobileOpen && <div className="fixed inset-0 z-30 bg-black/40 md:hidden" onClick={() => setMobileOpen(false)} />}

      <aside className={`fixed inset-y-0 left-0 z-40 flex w-64 shrink-0 flex-col border-r border-slate-200 bg-white transition-transform duration-200 dark:border-slate-800 dark:bg-slate-900 md:sticky md:top-0 md:h-screen md:self-start md:w-60 md:translate-x-0 ${mobileOpen ? "translate-x-0" : "-translate-x-full"}`}>
        <div className="flex items-center gap-2 px-5 py-4 font-bold text-slate-900">
          <LogoMark className="h-7 w-7" />
          RxVision Admin
          <button onClick={() => setMobileOpen(false)} className="ml-auto md:hidden" aria-label="Κλείσιμο">
            <X className="h-5 w-5 text-slate-400" />
          </button>
        </div>
        <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-2">
          {/* Πίνακας — standalone */}
          {canSee(HOME.section) && (
            <Link href={HOME.href} onClick={() => setMobileOpen(false)} className={itemCls(pathname === HOME.href)}>
              <HOME.icon className="h-4 w-4" />{HOME.label}
            </Link>
          )}

          {/* Circuits */}
          {GROUPS.map((g) => {
            const items = g.items.filter((n) => canSee(n.section));
            if (!items.length) return null;
            const groupActive = items.some((n) => isActive(n.href));
            const expanded = openGroups[g.label] ?? groupActive;
            const GroupIcon = g.icon;
            return (
              <div key={g.label} className="pt-1">
                <button onClick={() => setOpenGroups((s) => ({ ...s, [g.label]: !expanded }))}
                  className={`flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm ${groupActive ? "font-medium text-indigo-700" : "text-slate-600 hover:bg-slate-50"}`}>
                  <GroupIcon className="h-4 w-4" />
                  <span className="flex-1 text-left">{g.label}</span>
                  {expanded ? <ChevronDown className="h-4 w-4 text-slate-400" /> : <ChevronRight className="h-4 w-4 text-slate-400" />}
                </button>
                {expanded && (
                  <div className="ml-4 mt-0.5 space-y-0.5 border-l border-slate-200 pl-3">
                    {items.map((n) => {
                      const Icon = n.icon;
                      return (
                        <Link key={n.href} href={n.href} onClick={() => setMobileOpen(false)} className={itemCls(isActive(n.href))}>
                          <Icon className="h-4 w-4" />{n.label}
                        </Link>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </nav>
        <div className="border-t border-slate-200 px-5 py-3 text-sm">
          {email && <div className="mb-2 truncate text-slate-500">{email}</div>}
          <button onClick={logout} className="flex items-center gap-2 text-slate-600 hover:text-slate-900">
            <LogOut className="h-4 w-4" /> Αποσύνδεση
          </button>
        </div>
        <PoweredBy />
        <div className="shrink-0 pb-2 text-center text-[10px] text-slate-400">RxVision Admin v{APP_VERSION}</div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-3 border-b border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900 md:hidden">
          <button onClick={() => setMobileOpen(true)} aria-label="Μενού" className="grid h-9 w-9 place-items-center rounded-lg text-slate-600 hover:bg-slate-100">
            <Menu className="h-5 w-5" />
          </button>
          <span className="flex items-center gap-2 font-bold text-slate-900">
            <span className="grid h-6 w-6 place-items-center rounded-md bg-indigo-500 text-[10px] text-white">Cl</span>
            CloudOn Admin
          </span>
        </div>
        <main className="min-w-0 flex-1 p-4 md:p-6">
          {mailHealth?.ok === false && (
            <div className="mx-auto mb-4 w-full max-w-[1600px] rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-200">
              <div className="font-semibold">
                🔴 Η αποστολή email ΔΕΝ λειτουργεί
                {mailHealth.failing_since ? ` από ${new Date(mailHealth.failing_since).toLocaleString("el-GR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" })}` : ""}
              </div>
              <div className="mt-0.5 text-xs">
                Δεν φτάνουν επαναφορές κωδικού, προσκλήσεις πύλης, email χρέωσης και ειδοποιήσεις. Σφάλμα: <span className="font-mono">{mailHealth.error || "—"}</span>
              </div>
              <Link href="/admin/smtp" className="mt-1.5 inline-block text-xs font-semibold underline">Άνοιξε τις Ρυθμίσεις SMTP →</Link>
            </div>
          )}
          {rxCat && (rxCat.ok === false || (rxCat.last_ok_at && Date.now() - +new Date(rxCat.last_ok_at) > 2 * 86_400_000)) && (
            <div className="mx-auto mb-4 w-full max-w-[1600px] rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-200">
              <div className="font-semibold">
                🔴 Ο κατάλογος φαρμάκων ΗΔΥΚΑ δεν ενημερώνεται
                {rxCat.last_ok_at ? ` — τελευταία επιτυχία ${new Date(rxCat.last_ok_at).toLocaleString("el-GR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" })}` : ""}
              </div>
              <div className="mt-0.5 text-xs">
                Οι τιμές των συνταγογραφούμενων στις αποθήκες δεν ακολουθούν τη διατίμηση. Σφάλμα: <span className="font-mono">{rxCat.error || "—"}</span>
              </div>
            </div>
          )}
          <div className="mx-auto w-full max-w-[1600px]">{children}</div>
        </main>
      </div>
    </div>
  );
}
