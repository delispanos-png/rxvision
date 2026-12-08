"use client";

/* Αυτοδιόρθωση (08/12/2026): τι είδε ο φύλακας των 5′ και τι έκανε μόνος του.
   Ασφαλή & αναστρέψιμα γίνονται αυτόματα (ευρετήρια, καθάρισμα δίσκου)· ό,τι άλλο → ειδοποίηση.
   Backend: services/self_heal.py · GET/DELETE /platform/cloud/self-heal */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Database, Trash2, AlertTriangle, CheckCircle2, Info } from "lucide-react";
import { adminApi } from "@/lib/adminClient";
import { appAlert, appConfirm } from "@/store/dialogStore";

type Member = { name: string; state: string; health: number; uptime_s: number; lag_s: number | null };
type Ev = { _id: string; at: string; kind: string; severity: "critical" | "warn" | "info"; title: string; detail?: string; action?: string | null };
type Ix = { _id: string; coll: string; name: string; keys: [string, number][]; created_at: string; status: string; evidence?: { n?: number; ms?: number; docs?: number } };
type Slow = { coll: string; op: string; fields: Record<string, string>; n: number; ms: number; max_ms: number; docs: number; ret: number; plan: string; candidate: boolean };
type Data = {
  last_run: string | null;
  result: { members?: { members?: Member[] }; connections?: { current: number; available: number; ratio: number } };
  events: Ev[]; indexes: Ix[]; slow: Slow[];
  rules: Record<string, number>;
};

const dt = (s?: string | null) => {
  if (!s) return "—";
  const d = new Date(s);
  return isNaN(+d) ? "—" : `${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")}/${d.getFullYear()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
};
const dur = (s: number) => (s >= 86400 ? `${Math.floor(s / 86400)} ημ.` : s >= 3600 ? `${Math.floor(s / 3600)} ώρ.` : `${Math.floor(s / 60)}′`);
const SEV: Record<string, string> = { critical: "bg-rose-100 text-rose-700", warn: "bg-amber-100 text-amber-800", info: "bg-sky-100 text-sky-700" };
const IX_ST: Record<string, string> = { active: "Σε δοκιμή (24ω)", effective: "Βοήθησε", ineffective: "Δεν βοήθησε", removed: "Αφαιρέθηκε" };

export default function SelfHealPage() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["self-heal"], queryFn: () => adminApi<Data>("/platform/cloud/self-heal"), refetchInterval: 60_000 });
  const drop = useMutation({
    mutationFn: (id: string) => adminApi(`/platform/cloud/self-heal/indexes/${encodeURIComponent(id)}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["self-heal"] }),
    onError: (e: Error) => appAlert("Αποτυχία: " + e.message),
  });
  const d = q.data;
  const members = d?.result?.members?.members ?? [];
  const conn = d?.result?.connections;

  return (
    <div className="w-full space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900"><Activity className="h-6 w-6 text-brand-600" /> Αυτοδιόρθωση</h1>
        <p className="mt-1 text-sm text-slate-500">
          Κάθε 5 λεπτά ελέγχεται η βάση και οι servers. Ό,τι είναι ασφαλές και αναστρέψιμο διορθώνεται αυτόματα (ευρετήρια για αργά ερωτήματα,
          καθάρισμα δίσκου). Ό,τι δεν είναι (επανεκκίνηση βάσης, ρυθμίσεις servers, κώδικας) έρχεται ως ειδοποίηση με SMS ή email.
          Τελευταίος έλεγχος: <b>{dt(d?.last_run)}</b>
        </p>
      </div>

      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-700"><Database className="h-4 w-4" /> Βάση δεδομένων</h2>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {members.map((m) => (
            <div key={m.name} className="rounded-xl border border-slate-100 p-3 text-sm">
              <div className="font-mono text-xs text-slate-500">{m.name}</div>
              <div className={`mt-1 font-semibold ${m.health === 1 ? "text-emerald-700" : "text-rose-700"}`}>{m.state === "PRIMARY" ? "Κύρια" : m.state === "SECONDARY" ? "Αντίγραφο" : m.state}</div>
              <div className="text-xs text-slate-500">Σε λειτουργία {dur(m.uptime_s)}{m.lag_s ? ` · καθυστέρηση ${m.lag_s}″` : ""}</div>
            </div>
          ))}
          {conn && (
            <div className="rounded-xl border border-slate-100 p-3 text-sm">
              <div className="text-xs text-slate-500">Συνδέσεις κύριας βάσης</div>
              <div className={`mt-1 font-semibold ${conn.ratio >= (d?.rules.conn_warn ?? 0.7) ? "text-rose-700" : "text-emerald-700"}`}>{conn.current} / {conn.current + conn.available}</div>
              <div className="text-xs text-slate-500">{Math.round(conn.ratio * 100)}% του ορίου · ειδοποίηση από {Math.round((d?.rules.conn_warn ?? 0.7) * 100)}%</div>
            </div>
          )}
        </div>
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="mb-1 text-sm font-semibold text-slate-700">Αυτόματα ευρετήρια</h2>
        <p className="mb-3 text-xs text-slate-500">
          Φτιάχνεται όταν ένα ερώτημα επαναλαμβάνεται τουλάχιστον {d?.rules.idx_min_runs ?? 20} φορές με πάνω από {Math.round((d?.rules.idx_min_ms ?? 10000) / 1000)}″ συνολικά τη μέρα
          και σαρώνει πολύ περισσότερα έγγραφα από όσα επιστρέφει. Το πολύ {d?.rules.idx_per_day ?? 3} τη μέρα, {d?.rules.idx_per_coll_per_day ?? 1} ανά πίνακα. Μετά από 24 ώρες ελέγχεται αν βοήθησε.
        </p>
        <table className="w-full text-sm">
          <thead className="border-b border-slate-200 text-left text-xs text-slate-500"><tr><th className="py-2">Πίνακας · ευρετήριο</th><th>Αιτία</th><th>Δημιουργία</th><th>Κατάσταση</th><th /></tr></thead>
          <tbody>
            {(d?.indexes ?? []).map((ix) => (
              <tr key={ix._id} className="border-b border-slate-100 last:border-0">
                <td className="py-2 font-mono text-xs">{ix.coll} · {ix.keys.map((k) => k[0]).join(", ")}</td>
                <td className="text-xs text-slate-500">{ix.evidence?.n ?? 0} ερωτήματα · {Math.round((ix.evidence?.ms ?? 0) / 1000)}″ · {(ix.evidence?.docs ?? 0).toLocaleString("el-GR")} έγγραφα</td>
                <td className="text-xs tabular-nums">{dt(ix.created_at)}</td>
                <td className="text-xs">{IX_ST[ix.status] ?? ix.status}</td>
                <td className="text-right">
                  {ix.status !== "removed" && (
                    <button type="button" disabled={drop.isPending}
                      onClick={async () => { if (await appConfirm(`Αφαίρεση του ευρετηρίου ${ix.name} από τον πίνακα ${ix.coll};`)) drop.mutate(ix._id); }}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50">
                      <Trash2 className="h-3.5 w-3.5" /> Αφαίρεση
                    </button>
                  )}
                </td>
              </tr>
            ))}
            {(d?.indexes ?? []).length === 0 && <tr><td colSpan={5} className="py-4 text-center text-xs text-slate-400">Δεν χρειάστηκε ακόμη κανένα αυτόματο ευρετήριο.</td></tr>}
          </tbody>
        </table>
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="mb-1 text-sm font-semibold text-slate-700">Αργά ερωτήματα σήμερα</h2>
        <p className="mb-3 text-xs text-slate-500">Ομαδοποιημένα ανά «σχήμα»: φαίνονται μόνο ονόματα πεδίων, ποτέ τιμές. Πάνω από {d?.rules.slowms ?? 200} ms.</p>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 text-left text-xs text-slate-500"><tr><th className="py-2">Πίνακας</th><th>Πεδία</th><th className="text-right">Φορές</th><th className="text-right">Σύνολο</th><th className="text-right">Μέγιστο</th><th className="text-right">Έγγραφα / αποτέλεσμα</th><th /></tr></thead>
            <tbody>
              {(d?.slow ?? []).map((s, i) => (
                <tr key={i} className="border-b border-slate-100 last:border-0">
                  <td className="py-2 font-mono text-xs">{s.coll} <span className="text-slate-400">{s.op}</span></td>
                  <td className="text-xs text-slate-600">{Object.entries(s.fields).map(([f, c]) => `${f}${c === "eq" ? "" : ` (${c})`}`).join(", ") || "—"}</td>
                  <td className="text-right tabular-nums">{s.n}</td>
                  <td className="text-right tabular-nums">{(s.ms / 1000).toFixed(1)}″</td>
                  <td className="text-right tabular-nums">{(s.max_ms / 1000).toFixed(1)}″</td>
                  <td className="text-right tabular-nums">{Math.round(s.docs / Math.max(s.ret, 1)).toLocaleString("el-GR")}</td>
                  <td className="pl-2 text-xs">{s.candidate ? <span className="rounded-full bg-amber-100 px-2 py-0.5 text-amber-800">υποψήφιο</span> : ""}</td>
                </tr>
              ))}
              {(d?.slow ?? []).length === 0 && <tr><td colSpan={7} className="py-4 text-center text-xs text-slate-400">Κανένα αργό ερώτημα σήμερα.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="mb-3 text-sm font-semibold text-slate-700">Ιστορικό</h2>
        <ul className="space-y-2">
          {(d?.events ?? []).map((e) => (
            <li key={e._id} className="flex items-start gap-3 text-sm">
              <span className={`mt-0.5 shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold ${SEV[e.severity] ?? SEV.info}`}>
                {e.severity === "critical" ? <AlertTriangle className="inline h-3 w-3" /> : e.action ? <CheckCircle2 className="inline h-3 w-3" /> : <Info className="inline h-3 w-3" />}
              </span>
              <div>
                <div className="font-medium text-slate-800">{e.title} {e.action && <span className="text-xs font-normal text-emerald-700">· έγινε αυτόματα</span>}</div>
                {e.detail && <div className="text-xs text-slate-500">{e.detail}</div>}
                <div className="text-[11px] text-slate-400">{dt(e.at)}</div>
              </div>
            </li>
          ))}
          {(d?.events ?? []).length === 0 && <li className="text-xs text-slate-400">Κανένα γεγονός ακόμη.</li>}
        </ul>
      </section>
    </div>
  );
}
