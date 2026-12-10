"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAddonState } from "@/components/layout/AddonSection";
import { useT } from "@/store/prefStore";
import { ScrollTabs } from "@/components/layout/ScrollTabs";
import { useCountry } from "@/lib/cy";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/apiClient";

/* `module` = η καρτέλα ανήκει σε ΠΡΟΑΙΡΕΤΙΚΟ πρόσθετο.
   Χωρίς αυτό, οι καρτέλες των Ρυθμίσεων φαίνονταν σε ΟΛΟΥΣ και το λουκέτο το ανακάλυπτε ο
   πελάτης αφού πατούσε — ενώ τα κυκλώματα του κύριου μενού κρύβονται σωστά. Ακολουθεί τον ίδιο
   κανόνα: ενεργό ή αγοράσιμο → φαίνεται· μη προσφερόμενο → εξαφανίζεται. */
const TABS: { href: string; el: string; en: string; module?: string; grOnly?: boolean; network?: boolean }[] = [
  { href: "/settings/users", el: "Χρήστες & Ρόλοι", en: "Users & Roles" },
  { href: "/settings/modules", el: "Modules / Πλάνο", en: "Modules / Plan" },
  { href: "/settings/roles", el: "Ρόλοι & Δικαιώματα", en: "Roles & Permissions" },
  { href: "/settings/menus", el: "Μενού ανά ρόλο", en: "Menu per role" },
  { href: "/settings/ingestion", el: "Διασύνδεση ΗΔΥΚΑ", en: "ΗΔΥΚΑ Connection" , grOnly: true },
  { href: "/settings/closing", el: "Κλείσιμο Μήνα", en: "Month Closing" , grOnly: true },
  { href: "/settings/catalog", el: "Ενημέρωση καταλόγου", en: "Catalog updates", module: "catalog_seed" },   // Κύπρος: πηγή PharmacyOne
  { href: "/settings/pharmacy-chat", el: "Συνεργαζόμενα φαρμακεία", en: "Partner pharmacies" },
  { href: "/settings/availability", el: "Ωράριο & Διαθεσιμότητα", en: "Hours & Availability" },
  { href: "/settings/communications", el: "Επικοινωνία", en: "Communications" },
  { href: "/settings/ai-usage", el: "Χρήση AI", en: "AI usage" },
  { href: "/settings/billing", el: "Χρέωση", en: "Billing" },
  { href: "/settings/network", el: "Δίκτυο φαρμακείων", en: "Pharmacy network", network: true },
  { href: "/settings/commercial-system", el: "Εμπορικό πρόγραμμα", en: "Commercial system", grOnly: true },
  { href: "/settings/api-keys", el: "Κλειδιά API", en: "API keys" },
  { href: "/settings/gdpr", el: "GDPR / Απόρρητο", en: "GDPR / Privacy" },
];

export default function SettingsLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const tr = useT();
  const catalog = useAddonState("catalog_seed");
  // Κύπρος: όχι ΗΔΥΚΑ, όχι Κλείσιμο Μήνα (η Κύπρος λειτουργεί αλλιώς), όχι ελληνικός κατάλογος
  const cy = useCountry() === "CY";
  // «Δίκτυο φαρμακείων»: μόνο σε φαρμακεία που ανήκουν σε δίκτυο (network_service)
  const netQ = useQuery({ queryKey: ["network"], queryFn: () => api<{ network: unknown; can_convert?: boolean }>("/network"), staleTime: 300_000, retry: false });
  const inNetwork = !!netQ.data?.network || !!netQ.data?.can_convert;   // + owner που μπορεί να γίνει δίκτυο
  const visible = (m?: string, grOnly?: boolean, net?: boolean) => !(cy && grOnly) && (!net || inNetwork) && (!m || ["on", "offer"].includes(catalog.state));
  return (
    <div>
      <h1 className="mb-4 text-xl font-bold text-slate-900 dark:text-slate-100">{tr("Ρυθμίσεις", "Settings")}</h1>
      <ScrollTabs className="mb-6">
        {TABS.filter((tab) => visible(tab.module, tab.grOnly, tab.network)).map((tab) => {
          const active = pathname === tab.href;
          return (
            <Link
              key={tab.href}
              href={tab.href}
              className={`-mb-px border-b-2 px-4 py-2 text-sm ${
                active
                  ? "border-brand-600 font-medium text-brand-700 dark:text-brand-400"
                  : "border-transparent text-slate-500 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200"
              }`}
            >
              {tr(tab.el, tab.en)}
            </Link>
          );
        })}
      </ScrollTabs>
      {children}
    </div>
  );
}
