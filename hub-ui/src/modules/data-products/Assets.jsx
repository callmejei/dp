import React, { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Btn, Empty, Field, Head, KeyValues, LinkBtn, Loaded, Modal, Notice, Pager, Panel, Search, Table, Tags, useAct, when } from "../../shell/ui";
import { at, CLASS_OPTIONS, dps, query, Status, useCan, useGet, useSlow, waitForJobs } from "./api";
import { SuggestionList } from "./Suggestions";

const ORIGIN = { DBT: "dbt", SCAN: "Live scan" };

export function Assets() {
  const can = useCan();
  const [act, busy] = useAct();
  const [text, setText] = useState("");
  const [f, setF] = useState({ state: "", origin: "", source: "", offset: 0 });
  const [picked, setPicked] = useState([]);
  const q = useGet("/assets" + query({ q: useSlow(text), ...f }));
  const sources = useGet("/source-keys");
  const set = (k) => (e) => setF({ ...f, offset: 0, [k]: e.target.value });
  const toggle = (id) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  const register = async () => {
    if (await act("register", () => dps.post("/assets/register", { ids: picked }), (r) => `${r.registered} tables registered.`)) { setPicked([]); q.reload(); }
  };
  return (
    <>
      <Head title="Tables" desc="Every table and view found through dbt, Trino and PostgreSQL. Tables used in a data product are registered automatically.">
        <LinkBtn to={at("changes")}>Table changes</LinkBtn>
        {can("asset.register") && <Btn pri disabled={!picked.length} busy={busy === "register"} onClick={register}>Register {picked.length || ""} selected</Btn>}
      </Head>
      <div className="toolbar">
        <Search label="Search by name, description or column" value={text} onChange={(v) => { setText(v); setF({ ...f, offset: 0 }); }} />
        <select aria-label="State" value={f.state} onChange={set("state")}><option value="">All states</option><option value="DISCOVERED">Found</option><option value="REGISTERED">Registered</option><option value="MISSING">Missing</option></select>
        <select aria-label="Found by" value={f.origin} onChange={set("origin")}><option value="">Found by any</option><option value="DBT">dbt</option><option value="SCAN">Live scan</option></select>
        <select aria-label="Source" value={f.source} onChange={set("source")}><option value="">All sources</option>{sources.data?.items.map((s) => <option key={s}>{s}</option>)}</select>
      </div>
      <Loaded q={q}>{(d) => (
        <>
          <Table rows={d.items} empty="No tables match." cols={[
            ...(can("asset.register") ? [["", (a) => a.state === "DISCOVERED" && <input type="checkbox" aria-label={`Select ${a.name}`} checked={picked.includes(a.id)} onChange={() => toggle(a.id)} />]] : []),
            ["Table", (a) => <><Link className="link" to={at(`assets/${a.id}`)}>{a.display_name || a.name}</Link><div className="mono muted">{a.location}</div></>],
            ["Source", (a) => a.source],
            ["Found by", (a) => <Tags items={a.origins.map((o) => ORIGIN[o])} />],
            ...(d.items.some((a) => a.domain) ? [["Domain", (a) => a.domain]] : []),
            ["Classification", (a) => (a.classification ? <Status s={a.classification} /> : <span className="muted">Not set</span>)],
            ["State", (a) => <Status s={a.state} />],
          ]} />
          <Pager total={d.total} limit={50} offset={f.offset} onChange={(offset) => setF({ ...f, offset })} />
        </>
      )}</Loaded>
    </>
  );
}

const KINDS = [["METADATA", "Descriptions and classification"], ["SEMANTIC", "Business concepts"], ["METRIC", "Metric ideas"]];

export function Asset() {
  const { id } = useParams();
  const can = useCan();
  const q = useGet(`/assets/${id}`);
  const [act, busy] = useAct();
  const waiting = useGet(`/suggestions?asset_id=${id}&limit=200`);
  const [edit, setEdit] = useState(null); // { field, label, value }
  const register = async () => { await act("register", () => dps.post("/assets/register", { ids: [id] }), "Registered."); q.reload(); };
  const enrich = async (kind) => {
    await act(kind, async () => waitForJobs((await dps.post("/enrichment-runs", { asset_ids: [id], kinds: [kind] })).job_ids), ([r]) => (r.skipped ? r.message : `${r.saved} suggestions to check${r.dropped ? `, ${r.dropped} discarded because they were not valid` : ""}.`));
    q.reload();
    waiting.reload();
  };
  const save = async (value) => {
    const fields = { [edit.field]: edit.field === "tags" ? value.split(",").map((t) => t.trim()).filter(Boolean) : value };
    if (await act("save", () => dps.patch(`/assets/${id}`, { row_version: q.data.row_version, fields }), "Saved.")) { setEdit(null); q.reload(); }
  };
  return (
    <Loaded q={q}>{(a) => {
      const change = (field, label, value) => a.can_review && a.state !== "DISCOVERED" && <button type="button" className="link" onClick={() => setEdit({ field, label, value })} aria-label={`Edit ${label.toLowerCase()}`}>Edit</button>;
      const value = (field, label, v, shown) => <div className="editable"><span className="wrap">{shown || v || <span className="muted">Not set</span>}</span>{change(field, label, v)}</div>;
      return (
        <>
          <Head eb={a.source} title={a.display_name || a.name} desc={a.description || a.source_description || "No description yet."}>
            <Status s={a.state} />
            {a.state === "DISCOVERED" && can("asset.register") && <Btn pri busy={busy === "register"} onClick={register}>Register</Btn>}
          </Head>
          <div className="stack">
            {a.state === "MISSING" && <Notice>This table was not found in the last scan of its source.</Notice>}
            <div className="split r">
              <Panel h="Details">
                <KeyValues items={[
                  ["Location", <span className="mono wrap">{a.location}</span>],
                  ["Name", value("display_name", "Name", a.display_name)],
                  ["Description", value("description", "Description", a.description)],
                  ["Source description", a.source_description || "None"],
                  ["Domain", value("domain", "Domain", a.domain)],
                  ["Classification", value("classification", "Classification", a.classification, a.classification && <Status s={a.classification} />)],
                  ["Tags", value("tags", "Tags", a.tags.join(", "), a.tags.length ? <Tags items={a.tags} /> : undefined)],
                  ["Concept", a.concept || "Not mapped"],
                ]} />
              </Panel>
              <Panel h="Ask the AI">
                {a.state !== "REGISTERED" ? <Empty>Register this table first.</Empty> : !can("enrichment.run") ? <Empty>You do not have permission to start this.</Empty> : (
                  <div className="stack">
                    <span className="muted">The AI only suggests. A person decides what is kept. No table data is sent.</span>
                    {KINDS.map(([k, t]) => <Btn key={k} icon="spark" busy={busy === k} disabled={Boolean(busy)} onClick={() => enrich(k)}>{t}</Btn>)}
                    {a.enrichment[0] && <span className="muted">Last run {when(a.enrichment[0].at)}, {a.enrichment[0].saved} suggestions</span>}
                  </div>
                )}
              </Panel>
            </div>
            <SuggestionList items={waiting.data?.items || []} onChange={() => { q.reload(); waiting.reload(); }} />
            <Panel h={`Columns (${a.columns.length})`}>
              <Table rows={a.columns} id={(c) => c.name} cols={[
                ["Column", (c) => <><span className="mono">{c.name}</span><div className="muted mono">{c.type}{c.nullable === false && ", required"}</div></>],
                ["Description", (c) => <div className="editable"><span className="wrap">{c.description || <span className="muted">{c.source_description ? `From the source: ${c.source_description}` : "None"}</span>}</span>{change(`columns.${c.name}.description`, `Description of ${c.name}`, c.description)}</div>],
                ["Business property", (c) => c.property],
                ["dbt tests", (c) => <Tags items={c.tests} />],
              ]} />
            </Panel>
            <div className="grid g2">
              <Panel h="Where the data comes from">
                {a.upstream.length + a.downstream.length === 0 && <Empty>No lineage is known.</Empty>}
                {[["Built from", a.upstream], ["Used by", a.downstream]].map(([t, list]) => list.length > 0 && (
                  <div key={t}><b>{t}</b><div className="list">{list.map((e) => <div className="li" key={e.name}>{e.asset_id ? <Link className="link" to={at(`assets/${e.asset_id}`)}>{e.name}</Link> : e.name}<span className="sp" /><span className="muted">{e.kind}</span></div>)}</div></div>
                ))}
                {can("lineage.manage") && a.state === "REGISTERED" && <AddLineage asset={a} onDone={q.reload} />}
              </Panel>
              <Panel h="Used in products">
                {a.products.length === 0 && <Empty>Not used yet.</Empty>}
                <div className="list">{a.products.map((p) => <div className="li" key={p.version_id}><Link className="link" to={at(`catalog/${p.version_id}`)}>{p.name}</Link><span className="sp" /><Status s={p.status} /></div>)}</div>
              </Panel>
              <Panel h="Changes">
                {a.changes.length === 0 && <Empty>No changes since it was found.</Empty>}
                <div className="list">{a.changes.map((c, i) => <div className="li" key={i}><div className="x"><div className="wrap">{c.detail}</div><div>{when(c.at)}</div></div><Status s={c.severity} /></div>)}</div>
              </Panel>
              <Panel h="Found by">
                <div className="list">{a.found_by.map((o) => <div className="li" key={o.ref}><div className="x"><div className="mono wrap">{o.ref}</div><div>{ORIGIN[o.kind]}, last seen {when(o.last_seen_at)}{o.git_commit && `, commit ${o.git_commit}`}</div></div></div>)}</div>
              </Panel>
            </div>
            {a.sql && <Panel h="SQL"><div className="code scrolly" tabIndex={0}>{a.sql}</div></Panel>}
          </div>
          {edit && <EditValue {...edit} busy={busy === "save"} onSave={save} onClose={() => setEdit(null)} />}
        </>
      );
    }}</Loaded>
  );
}

function EditValue({ field, label, value, busy, onSave, onClose }) {
  const [v, setV] = useState(value || "");
  const options = field === "classification" ? [["", "Not set"], ...CLASS_OPTIONS] : undefined;
  return (
    <Modal title={label} onClose={onClose}>
      <Field label={label} value={v} onChange={setV} options={options} area={field.endsWith("description")} hint={field === "tags" ? "Separate tags with commas." : undefined} />
      <div className="acts"><Btn onClick={onClose}>Cancel</Btn><Btn pri busy={busy} onClick={() => onSave(v)}>Save</Btn></div>
    </Modal>
  );
}

function AddLineage({ asset, onDone }) {
  const all = useGet("/assets?state=REGISTERED&limit=200");
  const [up, setUp] = useState("");
  const [act, busy] = useAct();
  const add = async () => { if (await act("add", () => dps.post("/lineage", { upstream_id: up, downstream_id: asset.id }), "Added.")) { setUp(""); onDone(); } };
  const options = [["", "Choose a table"], ...(all.data?.items || []).filter((a) => a.id !== asset.id).map((a) => [a.id, a.location])];
  return <div className="stack"><Field label="Add a source of this table" value={up} onChange={setUp} options={options} /><div><Btn sm disabled={!up} busy={busy} onClick={add}>Add</Btn></div></div>;
}
