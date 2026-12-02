"use client";

import { useEffect } from "react";

/** ΠΟΛΙΤΙΚΗ ΠΡΟΣΒΑΣΗΣ (25/11/2026) — browser που οδηγείται από script/agent (`navigator.webdriver === true`).
 *
 * Οι AI browsers με αναγνωρίσιμο user agent κόβονται ήδη πριν φορτώσει η σελίδα (middleware.ts + backend).
 * Αυτό πιάνει όσους «κρύβουν» τον user agent αλλά τρέχουν μέσω WebDriver/CDP: μόλις υπάρχει token
 * χρήστη, στέλνει beacon → ο server κλειδώνει τον λογαριασμό 24 ώρες και ακυρώνει τις συνεδρίες. Εδώ
 * σβήνουμε τα tokens και ξαναφορτώνουμε → ο χρήστης βλέπει το login (που αρνείται με «κλειδώθηκε»).
 * Ελέγχει ανά 15″, ώστε να πιάσει και τη σύνδεση που γίνεται ΜΕΤΑ το άνοιγμα της σελίδας. */
const SURFACES: { access: string; refresh: string }[] = [
  { access: "access_token", refresh: "refresh_token" },
  { access: "patient_access_token", refresh: "patient_refresh_token" },
  { access: "padmin_access_token", refresh: "padmin_refresh_token" },
];

/** Ελέγχεται ο browser ΕΞΩΤΕΡΙΚΑ μέσω Chrome DevTools Protocol; (02/12/2026)
 *  Οι AI agents-επεκτάσεις (π.χ. «Claude in Chrome») τρέχουν μέσα στον κανονικό Chrome του χρήστη: ίδιος user
 *  agent, συνήθως `navigator.webdriver=false` → ο φραγμός user agent ΔΕΝ τους βλέπει (επιβεβαιώθηκε από τον
 *  ιδιοκτήτη). Για να «διαβάζουν»/«πατούν» συνδέονται στη σελίδα μέσω CDP. Όταν ένας πελάτης CDP έχει ενεργό το
 *  Runtime, κάθε console.* ΣΕΙΡΙΟΠΟΙΕΙΤΑΙ — άρα ο getter `stack` ενός Error καλείται. Χωρίς CDP, ποτέ.
 *  ⚠ Ενεργοποιείται ΚΑΙ με ανοιχτά Developer Tools. Γι' αυτό: ΦΑΣΗ 1 = μόνο καταγραφή (ΚΑΝΕΝΑ κλείδωμα). */
function cdpAttached(): boolean {
  let hit = false;
  try {
    const e = new Error("");
    Object.defineProperty(e, "stack", { configurable: false, get() { hit = true; return ""; } });
    // eslint-disable-next-line no-console
    console.debug(e);
  } catch { /* ignore */ }
  return hit;
}

function CdpProbe() {
  useEffect(() => {
    const sent = new Set<string>();
    const check = () => {
      if (!cdpAttached()) return;
      for (const s of SURFACES) {
        let tok: string | null = null;
        try { tok = window.localStorage.getItem(s.access); } catch { tok = null; }
        if (!tok || sent.has(tok)) continue;
        sent.add(tok);
        fetch("/api/v1/access/beacon", {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${tok}` },
          body: JSON.stringify({ signal: "cdp" }),
          keepalive: true,
        }).catch(() => {});
      }
    };
    check();
    const id = window.setInterval(check, 3000);     // ο agent συνδέεται συνήθως ΑΦΟΥ ανοίξει η σελίδα
    return () => window.clearInterval(id);
  }, []);
  return null;
}

export function AutomationBeacon() {
  return (<><CdpProbe /><WebdriverBeacon /></>);
}

function WebdriverBeacon() {
  useEffect(() => {
    if (typeof navigator === "undefined" || navigator.webdriver !== true) return;
    const sent = new Set<string>();
    const check = () => {
      for (const s of SURFACES) {
        let tok: string | null = null;
        try { tok = window.localStorage.getItem(s.access); } catch { tok = null; }
        if (!tok || sent.has(tok)) continue;
        sent.add(tok);
        fetch("/api/v1/access/beacon", {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${tok}` },
          body: JSON.stringify({ signal: "webdriver" }),
          keepalive: true,
        })
          .then((r) => (r.ok ? r.json() : null))
          .then((d) => {
            if (d?.locked) {
              try {
                window.localStorage.removeItem(s.access);
                window.localStorage.removeItem(s.refresh);
              } catch { /* ignore */ }
              window.location.reload();
            }
          })
          .catch(() => {});
      }
    };
    check();
    const id = window.setInterval(check, 15000);
    return () => window.clearInterval(id);
  }, []);
  return null;
}
