import { useEffect, useState } from "react";
import { api, hasToken, setToken, Queue, Row, User } from "./api";

type Source = { citation: string; text: string };
type Page = "queue" | "missed" | "regulations";

function Login({ onDone }: { onDone: (u: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const r = await api<{ token: string; user: User }>("/api/login", { method: "POST", body: JSON.stringify({ username, password }) });
      setToken(r.token); sessionStorage.setItem("ctr_user", JSON.stringify(r.user)); onDone(r.user);
    } catch (err) { setError((err as Error).message); }
  };
  return (<form className="login" onSubmit={submit}><h2>Sign in</h2>
    <input aria-label="Username" placeholder="Username" value={username} onChange={(e) => setUsername(e.target.value)} />
    <input aria-label="Password" placeholder="Password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
    <button type="submit">Sign in</button>{error && <div className="error" role="alert">{error}</div>}</form>);
}

function Field({ label, value }: { label: string; value: unknown }) {
  return <div className="field"><label>{label}</label><div>{String(value ?? "") || "—"}</div></div>;
}

function Sources({ items }: { items: Source[] }) {
  if (!items.length) return <div className="excerpt">No matching passage in the regulation documents on file.</div>;
  return <>{items.map((s, i) => <div key={i}><div className="cite">{s.citation}</div><div className="excerpt">{s.text}</div></div>)}</>;
}

const SECTIONS: [string, string, string][] = [
  ["persons", "Person(s) involved", "partyId"], ["accounts", "Accounts", "accountId"], ["branches", "Financial institution / branches", "branchId"],
  ["relationships", "Relationships", "accountId"], ["transactions", "Transactions", "transactionId"],
];
const READ_ONLY = new Set(["partyId", "accountId", "branchId", "transactionId", "ownerPartyId", "institutionId"]);

function EditForm({ id, onClose }: { id: string; onClose: (saved: boolean) => void }) {
  const [model, setModel] = useState<any>(null);
  const [error, setError] = useState("");
  const [result, setResult] = useState<any>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => { api<any>(`/api/alerts/${encodeURIComponent(id)}/edit`).then(setModel).catch((e) => setError(e.message)); }, [id]);
  if (error && !model) return <div className="error" role="alert">{error}</div>;
  if (!model) return <div>Loading…</div>;
  const hinted = new Set<string>((model.missingHints ?? []).map((h: string[]) => h[1]));
  const set = (section: string, i: number, key: string, value: string) =>
    setModel({ ...model, [section]: model[section].map((r: Row, j: number) => (j === i ? { ...r, [key]: value } : r)) });
  const save = async () => {
    setSaving(true); setError("");
    try {
      const body = Object.fromEntries(SECTIONS.map(([k]) => [k, model[k]]));
      setResult(await api<any>(`/api/alerts/${encodeURIComponent(id)}/edit`, { method: "PUT", body: JSON.stringify(body) }));
    } catch (e) { setError((e as Error).message); } finally { setSaving(false); }
  };
  return (<div className="card"><h3>Edit alert</h3>
    {model.missingHints?.length > 0 && <div className="error">Still needs: {model.missingHints.map((h: string[]) => `${h[1]} – ${h[2]}`).join("; ")}</div>}
    {SECTIONS.map(([key, title, idKey]) => model[key]?.length > 0 && (<div key={key}><h4>{title}</h4>
      {model[key].map((rec: Row, i: number) => (<div className="card" key={i}>
        <b>{rec[idKey]}</b>{hinted.has(rec[idKey]) && <span className="error"> · missing information</span>}
        <div className="grid">{Object.keys(rec).map((f) => (<div className="field" key={f}><label htmlFor={`${key}-${i}-${f}`}>{f}</label>
          <input id={`${key}-${i}-${f}`} style={{ width: "100%" }} disabled={READ_ONLY.has(f)} value={rec[f] ?? ""} onChange={(e) => set(key, i, f, e.target.value)} /></div>))}</div></div>))}</div>))}
    {error && <div className="error" role="alert">{error}</div>}
    {result && (<div role="status" className={result.blockingIssues.length ? "error" : "ok"}>Saved. Status: {result.filingStatus}.
      {result.blockingIssues.length ? ` ${result.blockingIssues.length} validation(s) still open.` : " No validations are open."}</div>)}
    <div className="toolbar"><button onClick={save} disabled={saving}>{saving ? "Saving…" : "Save corrections"}</button><button onClick={() => onClose(result !== null)}>Close</button></div>
  </div>);
}

function WorkItem({ id, onBack }: { id: string; onBack: () => void }) {
  const [d, setD] = useState<any>(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);
  const load = () => api<any>(`/api/alerts/${encodeURIComponent(id)}`).then(setD).catch((e) => setError(e.message));
  useEffect(() => { load(); }, [id]);
  if (error) return <div className="error">{error}</div>;
  if (!d) return <div>Loading…</div>;
  if (editing) return <div><button onClick={onBack}>← Back to queue</button><EditForm id={id} onClose={(saved) => { setEditing(false); if (saved) load(); }} /></div>;
  return (<div>
    <button onClick={onBack}>← Back to queue</button>{d.canEdit && <button style={{ marginLeft: 8 }} onClick={() => setEditing(true)}>Edit alert</button>}
    <h2>Work Items &gt; Currency Transaction Report &gt; {d.alertId}<span className="badge">{d.filingStatus}</span></h2>
    <div className="card grid">
      <Field label="Transaction date" value={d.businessDate} /><Field label="Party" value={d.party} /><Field label="Branch" value={d.branchCode} />
      <Field label="Cash in" value={d.cashIn} /><Field label="Cash out" value={d.cashOut} /><Field label="BSA ID" value={d.bsaId} />
    </div>
    {d.blockingIssues?.length ? <div className="card error" role="alert"><b>{d.blockingIssues.length} validation(s) open</b>
      <ul>{d.blockingIssues.map((v: Row, i: number) => <li key={i}>{v["What is missing"] ?? JSON.stringify(v)}</li>)}</ul></div>
      : <div className="card ok">No validations are blocking this alert.</div>}
    <div className="card"><h3>Why this CTR? Regulation references (advisory)</h3>
      <div className="excerpt">Retrieved from the documents on file. They explain the rules; they did not decide this alert.</div>
      {d.guidance.map((g: any, i: number) => <div key={i}><p><b>{g.topic}</b> — {g.why}</p><Sources items={g.sources} /></div>)}</div>
    <div className="card"><h3>Transactions</h3><div className="scroll"><table><thead><tr>{Object.keys(d.transactions?.[0] ?? {}).map((k) => <th key={k}>{k}</th>)}</tr></thead>
      <tbody>{(d.transactions ?? []).map((t: Row, i: number) => <tr key={i}>{Object.values(t).map((v, j) => <td key={j}>{String(v ?? "")}</td>)}</tr>)}</tbody></table></div></div>
  </div>);
}

function QueuePage() {
  const [q, setQ] = useState(""); const [term, setTerm] = useState("");
  const [status, setStatus] = useState(""); const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(100); const [sort, setSort] = useState("Item ID"); const [order, setOrder] = useState("asc");
  const [data, setData] = useState<Queue | null>(null); const [error, setError] = useState(""); const [open, setOpen] = useState("");
  useEffect(() => {
    const p = new URLSearchParams({ q: term, page: String(page), page_size: String(pageSize), sort, order });
    if (status) p.append("status", status);
    setError(""); api<Queue>(`/api/alerts?${p}`).then(setData).catch((e) => setError(e.message));
  }, [term, status, page, pageSize, sort, order]);
  if (open) return <WorkItem id={open} onBack={() => setOpen("")} />;
  const cols = ["Item ID", "Business date", "Party", "Person name", "Filing status", "Cash in", "Cash out", "Branch", "Validation errors", "Last update date"];
  return (<div>
    <div className="toolbar">
      <input aria-label="Search" style={{ minWidth: 340 }} placeholder="Alert ID, party, date, amount, TIN, transaction" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && (setTerm(q), setPage(1))} />
      <button onClick={() => { setTerm(q); setPage(1); }}>Search</button><button onClick={() => { setQ(""); setTerm(""); setPage(1); }}>Clear</button>
      <select aria-label="Filing status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}><option value="">All statuses</option>{data?.statuses.map((s) => <option key={s}>{s}</option>)}</select>
      <select aria-label="Alerts per page" value={pageSize} onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1); }}>{[100, 500, 1000, 10000, 50000].map((n) => <option key={n}>{n}</option>)}</select>
      <button disabled={page <= 1} onClick={() => setPage(page - 1)}>◂ Previous</button><span>Page {data?.page ?? 1} of {data?.pages ?? 1}</span><button disabled={!data || page >= data.pages} onClick={() => setPage(page + 1)}>Next ▸</button>
      <span>{data ? `${data.total.toLocaleString()} CTRs` : "Loading…"}</span>
    </div>
    {error && <div className="error" role="alert">{error}</div>}
    <div className="scroll"><table><thead><tr>{cols.map((c) => <th key={c} onClick={() => { setOrder(sort === c && order === "asc" ? "desc" : "asc"); setSort(c); }}>{c}{sort === c ? (order === "asc" ? " ▲" : " ▼") : ""}</th>)}</tr></thead>
      <tbody>{data?.rows.map((r) => <tr key={r["Alert ID"]}>{cols.map((c) => <td key={c}>{c === "Item ID" ? <a className="link" onClick={() => setOpen(r["Alert ID"])}>{r[c]}</a> : r[c]}</td>)}</tr>)}</tbody></table></div>
  </div>);
}

function MissedPage() {
  const [d, setD] = useState<any>(null); const [error, setError] = useState("");
  useEffect(() => { api<any>("/api/missed").then(setD).catch((e) => setError(e.message)); }, []);
  if (error) return <div className="error">{error}</div>;
  if (!d) return <div>Loading…</div>;
  if (!d.total) return <div className="ok">No over-threshold totals are missing a CTR alert.</div>;
  return (<div><div className="error">{d.total} over-threshold total(s) across {d.days.length} business day(s) have no CTR alert.</div>
    <div className="scroll"><table><thead><tr>{Object.keys(d.rows[0]).map((k) => <th key={k}>{k}</th>)}</tr></thead>
      <tbody>{d.rows.map((r: Row, i: number) => <tr key={i}>{Object.values(r).map((v, j) => <td key={j}>{String(v)}</td>)}</tr>)}</tbody></table></div></div>);
}

function RegulationsPage() {
  const [q, setQ] = useState(""); const [res, setRes] = useState<Source[] | null>(null); const [error, setError] = useState("");
  const go = () => api<{ results: Source[] }>(`/api/regulations?q=${encodeURIComponent(q)}`).then((r) => setRes(r.results)).catch((e) => setError(e.message));
  return (<div><div className="excerpt">Search the FinCEN guides, eCFR sections and FAQ on file. Results are passages with citations, not decisions.</div>
    <div className="toolbar"><input aria-label="Question" style={{ minWidth: 420 }} placeholder="e.g. multiple branches aggregation, exempt person" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go()} /><button onClick={go}>Search</button></div>
    {error && <div className="error">{error}</div>}{res && <Sources items={res} />}</div>);
}

export function App() {
  const [user, setUser] = useState<User | null>(hasToken() ? JSON.parse(sessionStorage.getItem("ctr_user") ?? "null") : null);
  const [page, setPage] = useState<Page>("queue");
  if (!user) return <><header>CTR Alert Work Items</header><Login onDone={setUser} /></>;
  const pages: [Page, string][] = [["queue", "Alerts"], ["missed", "Missed CTRs"], ["regulations", "Ask the regulations"]];
  return (<><header>CTR Alert Work Items<span>{user.display_name} · {user.role_label} <button onClick={() => { setToken(""); sessionStorage.removeItem("ctr_user"); setUser(null); }}>Log out</button></span></header>
    <main><nav>{pages.map(([k, label]) => <button key={k} className={page === k ? "active" : ""} onClick={() => setPage(k)}>{label}</button>)}</nav>
      {page === "queue" && <QueuePage />}{page === "missed" && <MissedPage />}{page === "regulations" && <RegulationsPage />}</main></>);
}
