/**
 * Πολιτική «καμία χρήση AI agent» (02/12/2026) — ΕΝΑ κείμενο για ΟΛΑ τα σημεία: όροι φαρμακείων (/terms,
 * /terms-of-use, εγγραφή), απόρρητο, όροι & απόρρητο πύλης πελατών, και η σελίδα που βλέπει όποιος
 * μπλοκάρεται (middleware.ts). Ο τεχνικός φραγμός ζει στο middleware.ts + backend services/access_policy.py
 * ([[rule-no-ai-browser-data]]). Αλλαγή εδώ ⇒ ελέγχεις και το BLOCK_MSG του backend.
 *
 * ΓΙΑΤΙ: ένας AI agent («έξυπνος» browser ή επέκταση) στέλνει ό,τι βλέπει στην οθόνη στους διακομιστές της
 * εταιρείας που τον λειτουργεί. Στο RxVision αυτό σημαίνει δεδομένα υγείας ασφαλισμένων (ειδική κατηγορία,
 * άρθρο 9 ΓΚΠΔ) σε τρίτους, χωρίς νόμιμη βάση και χωρίς τη συγκατάθεσή τους.
 */

export const AI_POLICY_TITLE = { el: "Απαγορεύεται η χρήση AI agents", en: "AI agents are not allowed" };

/** Σύντομη, ΦΑΝΕΡΗ ενημέρωση (login, μενού). Γραμμένη ως ΓΕΓΟΝΟΣ των όρων — όχι ως «εντολή προς AI»: οι
 *  agents αγνοούν εντολές μέσα σε σελίδες (προστασία από prompt injection), αλλά διαβάζουν και συνήθως σέβονται
 *  μια σαφή δήλωση πολιτικής και την αναφέρουν στον χρήστη. ΠΟΤΕ κρυφό κείμενο. */
export const AI_POLICY_SHORT = {
  el: "Οι όροι χρήσης του RxVision απαγορεύουν την πρόσβαση μέσω AI agent ή εργαλείου τεχνητής νοημοσύνης "
    + "(π.χ. Claude, ChatGPT, Comet, επεκτάσεις browser): η εφαρμογή περιέχει δεδομένα υγείας ασθενών, που δεν "
    + "επιτρέπεται να διαβιβάζονται σε τρίτους.",
  en: "RxVision's terms of use prohibit access through an AI agent or AI tool (e.g. Claude, ChatGPT, Comet, browser "
    + "extensions): the application contains patient health data, which must not be transmitted to third parties.",
};

/** Παράγραφοι της πολιτικής (κείμενο όρων). */
export const AI_POLICY_PARAGRAPHS: { el: string; en: string }[] = [
  {
    el: "Απαγορεύεται η πρόσβαση στο RxVision μέσω AI agent ή «έξυπνου» browser (π.χ. Claude, ChatGPT Atlas ή Agent, "
      + "Perplexity Comet, Operator), μέσω επεκτάσεων του browser που «διαβάζουν» ή χειρίζονται τη σελίδα για λογαριασμό "
      + "σας, καθώς και μέσω οποιουδήποτε αυτοματοποιημένου εργαλείου που διαβάζει ή εξάγει δεδομένα (bots, scrapers, "
      + "αυτοματισμοί browser).",
    en: "Accessing RxVision through an AI agent or \"smart\" browser (e.g. Claude, ChatGPT Atlas or Agent, Perplexity "
      + "Comet, Operator), through browser extensions that read or operate the page on your behalf, or through any "
      + "automated tool that reads or extracts data (bots, scrapers, browser automation) is not allowed.",
  },
  {
    el: "Ο λόγος: το RxVision επεξεργάζεται δεδομένα υγείας ασφαλισμένων — ειδική κατηγορία δεδομένων κατά το άρθρο 9 "
      + "του ΓΚΠΔ. Ένας AI agent στέλνει ό,τι βλέπει στην οθόνη στους διακομιστές της εταιρείας που τον λειτουργεί. "
      + "Αυτό θα σήμαινε διαρροή δεδομένων υγείας σε τρίτους, χωρίς νόμιμη βάση και χωρίς τη συγκατάθεση των "
      + "ασφαλισμένων.",
    en: "The reason: RxVision processes the health data of insured patients — a special category of data under "
      + "Article 9 GDPR. An AI agent sends whatever it sees on screen to the servers of the company that runs it. That "
      + "would leak health data to third parties, without a legal basis and without the patients' consent.",
  },
  {
    el: "Γι' αυτό η πρόσβαση από τέτοια εργαλεία μπλοκάρεται αυτόματα. Όταν εντοπίζεται αυτοματοποιημένη χρήση, ο "
      + "λογαριασμός κλειδώνει προσωρινά για 24 ώρες και ενημερώνεται η υποστήριξη. Η επανάληψη αποτελεί παράβαση των "
      + "όρων και μπορεί να οδηγήσει σε αναστολή της πρόσβασης.",
    en: "Access from such tools is therefore blocked automatically. When automated use is detected, the account is "
      + "temporarily locked for 24 hours and support is notified. Repeated use breaches these terms and may lead to "
      + "suspension of access.",
  },
  {
    el: "Η απαγόρευση δεν αφορά τις λειτουργίες AI που παρέχει το ίδιο το RxVision μέσα στην εφαρμογή (PharmaCat, "
      + "Copilot, Σύμβουλος).",
    en: "This does not concern the AI features that RxVision itself provides inside the app (PharmaCat, Copilot, "
      + "Advisor).",
  },
];

/** Πλήρες κείμενο σε ένα string (για λίστες όρων με ένα πεδίο κειμένου, π.χ. εγγραφή). */
export const aiPolicyText = (lang: "el" | "en" = "el") => AI_POLICY_PARAGRAPHS.map((p) => p[lang]).join(" ");

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c] as string));

/** Η σελίδα που βλέπει όποιος μπλοκάρεται (middleware.ts) — αυτόνομη HTML, χωρίς εξωτερικά αρχεία. */
export const AI_BLOCKED_HTML = `<!doctype html><html lang="el"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(AI_POLICY_TITLE.el)}</title><meta name="robots" content="noindex"></head><body style="font-family:system-ui,sans-serif;max-width:640px;margin:10vh auto;padding:0 16px;color:#0f172a;line-height:1.55">`
  + `<h1 style="font-size:22px;margin:0 0 4px">⛔ ${esc(AI_POLICY_TITLE.el)}</h1>`
  + `<p style="margin:0 0 16px;color:#64748b">Το RxVision δεν επιτρέπει πρόσβαση μέσω AI agent ή αυτοματοποιημένου εργαλείου.</p>`
  + AI_POLICY_PARAGRAPHS.map((p) => `<p>${esc(p.el)}</p>`).join("")
  + `<p style="padding:12px 14px;border-radius:10px;background:#f1f5f9"><b>Τι να κάνετε:</b> ανοίξτε το RxVision σε κανονικό browser (Chrome, Edge, Firefox, Safari), χωρίς AI agent ή επέκταση που χειρίζεται τη σελίδα.</p>`
  + `<hr style="margin:28px 0;border:none;border-top:1px solid #e2e8f0">`
  + `<h2 style="font-size:16px;margin:0 0 6px">${esc(AI_POLICY_TITLE.en)}</h2>`
  + AI_POLICY_PARAGRAPHS.map((p) => `<p style="color:#475569;font-size:14px">${esc(p.en)}</p>`).join("")
  + `<p style="color:#475569;font-size:14px"><b>What to do:</b> open RxVision in a regular browser (Chrome, Edge, Firefox, Safari), without an AI agent or an extension that operates the page.</p>`
  + `</body></html>`;
