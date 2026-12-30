import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Btn, Empty, Field, Head, Loaded, Panel, Search, Table, useAct } from "../../shell/ui";
import { at, dps, query, Status, useGet, useSlow } from "./api";
import { Place } from "./Places";

export const STEPS = ["Tables", "Product details", "Columns", "Business meaning", "Preview", "Submit"];

export function Steps({ step, done = () => false, onPick }) {
  return (
    <div className="steps">{STEPS.map((t, i) => {
      const n = i + 1, on = step === n;
      return (
        <button key={t} type="button" className={`step ${on ? "on" : done(n) ? "done" : ""}`} aria-current={on ? "step" : undefined} disabled={!onPick && !on} onClick={() => onPick?.(n)}>
          <b>{done(n) && !on ? "✓" : n}</b><span>{t}</span>
        </button>
      );
    })}</div>
  );
}

// The first step. The next steps open on this same page once the draft exists.
export default function Create() {
  const go = useNavigate();
  const [act, busy] = useAct();
  const [v, setV] = useState({ name: "", domain: "", subdomain: "" });
  const [ids, setIds] = useState([]);
  const save = async () => {
    const made = await act("new", () => dps.post("/products", { ...v, asset_ids: ids }));
    if (made) go(at(`create/${made.version_id}`), { replace: true });
  };
  return (
    <>
      <Head title="Create data product" desc="Choose the tables, then describe the product. The AI can suggest what is missing. You can stop at any time and continue from the catalog." />
      <Steps step={1} />
      <div className="stack">
        <Panel h="Name and place">
          <div className="form">
            <Field label="Name" value={v.name} onChange={(name) => setV({ ...v, name })} hint="At least 3 characters" />
            <Place value={v} onChange={(x) => setV({ ...v, ...x })} />
          </div>
        </Panel>
        <TablePicker ids={ids} onChange={setIds} />
        <div className="wizbar">
          <span className="muted">{ids.length ? `${ids.length} chosen` : "Choose at least one table"}</span><span className="sp" />
          <Btn pri busy={busy} disabled={v.name.trim().length < 3 || !ids.length} onClick={save}>Continue</Btn>
        </div>
      </div>
    </>
  );
}

export function TablePicker({ ids, onChange, known = [] }) {
  const [text, setText] = useState("");
  const [source, setSource] = useState("");
  const [names, setNames] = useState({});
  const q = useGet("/assets" + query({ q: useSlow(text), source, limit: 200 }));
  const sources = useGet("/source-keys");
  useEffect(() => { if (q.data) setNames((o) => ({ ...o, ...Object.fromEntries(q.data.items.map((a) => [a.id, a.name])) })); }, [q.data]);
  const toggle = (id) => onChange(ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);
  const name = (id) => names[id] || known.find((a) => a.id === id)?.name || "Table";
  return (
    <Panel h="Choose the tables">
      {ids.length > 0 && <div className="row chosen">{ids.map((id) => <button type="button" key={id} className="chip" onClick={() => toggle(id)} aria-label={`Remove ${name(id)}`}>{name(id)} <span aria-hidden="true">×</span></button>)}</div>}
      <div className="toolbar">
        <Search label="Search by table, column or description" value={text} onChange={setText} />
        <select aria-label="Source" value={source} onChange={(e) => setSource(e.target.value)}><option value="">All sources</option>{sources.data?.items.map((s) => <option key={s}>{s}</option>)}</select>
      </div>
      <Loaded q={q}>{(d) => {
        const rows = d.items.filter((a) => ["DISCOVERED", "REGISTERED"].includes(a.state));
        return (
          <>
            {rows.length === 0 ? <Empty>No tables match. Tables appear here after their source was scanned.</Empty> : (
              <div><Table rows={rows} cols={[
                ["Use", (a) => <input type="checkbox" aria-label={`Use ${a.name}`} checked={ids.includes(a.id)} onChange={() => toggle(a.id)} />],
                ["Table", (a) => <><b>{a.display_name || a.name}</b><div className="mono muted wrap">{a.location}</div></>],
                ["Source", (a) => a.source],
                ["Found by", (a) => a.origins.map((o) => (o === "DBT" ? "dbt" : "Live scan")).join(", ")],
                ["Classification", (a) => (a.classification ? <Status s={a.classification} /> : <span className="muted">Not set</span>)],
              ]} /></div>
            )}
            {d.total > d.items.length && <p className="muted">Showing {d.items.length} of {d.total}. Search to find the others.</p>}
          </>
        );
      }}</Loaded>
    </Panel>
  );
}
