import type { Metadata } from "next";
import Link from "next/link";
import { PORTAL_CONSENT_VERSION } from "@/lib/portalConsent";
import { AI_POLICY_PARAGRAPHS, AI_POLICY_TITLE } from "@/lib/aiAgentPolicy";

export const metadata: Metadata = {
  title: "Όροι χρήσης πύλης πελατών — RxVision",
  description: "Οι όροι χρήσης της πύλης πελατών του φαρμακείου σου.",
};

/* Όροι χρήσης για τους ΠΕΛΑΤΕΣ της πύλης (26/11/2026). Η /terms αφορά τα φαρμακεία (συνδρομητές).
   «[ΠΡΟΣ ΕΠΙΒΕΒΑΙΩΣΗ: …]» = συμπληρώνεται/εγκρίνεται από νομικό. */

function H({ children }: { children: React.ReactNode }) {
  return <h2 className="mt-6 mb-2 text-base font-semibold text-slate-900">{children}</h2>;
}

export default function PortalTerms() {
  return (
    <div className="h-full overflow-y-auto">
      <main className="mx-auto max-w-3xl px-4 py-10 text-sm leading-relaxed text-slate-700">
        <h1 className="text-xl font-bold text-slate-900">Όροι χρήσης της πύλης πελατών</h1>
        <p className="mt-1 text-xs text-slate-500">Έκδοση {PORTAL_CONSENT_VERSION} · Ισχύει για Ελλάδα και Κύπρο</p>

        <H>1. Τι είναι η πύλη</H>
        <p>Υπηρεσία που προσφέρει το φαρμακείο σου μέσω της πλατφόρμας RxVision («[ΠΡΟΣ ΕΠΙΒΕΒΑΙΩΣΗ: νομική επωνυμία]»), για να
          βλέπεις τις συνταγές σου, να στέλνεις αιτήματα, να κλείνεις ραντεβού και να λαμβάνεις ενημερώσεις. Η χρήση είναι δωρεάν.</p>

        <H>2. Δεν αντικαθιστά τον γιατρό ή τον φαρμακοποιό</H>
        <p>Οι πληροφορίες είναι βοηθητικές. Για κάθε απόφαση για τη θεραπεία σου μίλα με τον γιατρό ή τον φαρμακοποιό σου.
          Σε επείγον περιστατικό κάλεσε το 112.</p>

        <H>3. Ο λογαριασμός σου</H>
        <ul className="list-disc space-y-1 pl-5">
          <li>Δίνεις αληθινά στοιχεία και κρατάς μυστικό τον κωδικό σου.</li>
          <li>Ο λογαριασμός ανοίγει μόνο αφού το φαρμακείο επιβεβαιώσει την ταυτότητά σου.</li>
          <li>Λογαριασμό για άλλο άτομο (π.χ. ηλικιωμένο γονιό) ανοίγεις μόνο με τη συναίνεσή του ή ως νόμιμος εκπρόσωπός του.</li>
          <li>Μπορείς να διαγράψεις τον λογαριασμό σου οποτεδήποτε (πύλη → Προφίλ).</li>
        </ul>

        <H>4. Επικοινωνία</H>
        <p>Το φαρμακείο επικοινωνεί μαζί σου μόνο από τα κανάλια που ενέκρινες (email, SMS, Viber, ειδοποιήσεις εφαρμογής).
          Προσφορές λαμβάνεις μόνο αν το δέχτηκες χωριστά. Μηνύματα για την ασφάλεια του λογαριασμού σου (π.χ. αλλαγή κωδικού)
          στέλνονται πάντα.</p>

        <H>4α. {AI_POLICY_TITLE.el}</H>
        {AI_POLICY_PARAGRAPHS.map((p, i) => <p key={i} className={i ? "mt-2" : ""}>{p.el}</p>)}

        <H>5. Προσωπικά δεδομένα</H>
        <p>Δες την <Link href="/portal/privacy" className="text-brand-600 underline">Ενημέρωση απορρήτου</Link>.</p>

        <H>6. Αλλαγές</H>
        <p>Αν αλλάξουν ουσιωδώς οι όροι, θα σε ενημερώσουμε και θα σου ζητήσουμε ξανά αποδοχή.</p>

        <H>7. Εφαρμοστέο δίκαιο</H>
        <p>«[ΠΡΟΣ ΕΠΙΒΕΒΑΙΩΣΗ: δίκαιο και δικαστήρια — Ελλάδα / Κύπρος]».</p>
      </main>
    </div>
  );
}
