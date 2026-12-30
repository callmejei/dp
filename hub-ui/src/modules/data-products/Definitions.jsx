import React, { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Btn, Choice, Empty, Field, Head, KeyValues, Loaded, Modal, Panel, Search, useAct } from "../../shell/ui";
import { at, dps, query, Status, useCan, useGet, useSlow } from "./api";

const KINDS = [["CONCEPT", "Concepts"], ["PROPERTY", "Properties"], ["RELATIONSHIP", "Relationships"], ["TERM", "Terms"], ["METRIC", "Metrics"]];
const ONE = { CONCEPT: "concept", PROPERTY: "property", RELATIONSHIP: "relationship", TERM: "term", METRIC: "metric" };

function Definitions({ kind, title, desc, children }) {
  const can = useCan();
  const [text, setText] = useState("");
  const [open, setOpen] = useState(null);
  const q = useGet("/definitions" + query({ kind, q: useSlow(text) }));
  const [act, busy] = useAct();
  const decide = async (d, action, done) => { if (await act(d.id + action, () => dps.post(`/definitions/${d.id}/decision`, { action }), done)) q.reload(); };
  return (
    <>
      <Head title={title} desc={desc}>
        {can("semantics.propose") && <Btn pri icon="plus" onClick={() => setOpen({ kind, data: {} })}>Add a {ONE[kind]}</Btn>}
      </Head>
      {children}
      <div className="toolbar"><Search label="Search" value={text} onChange={setText} /></div>
      <Loaded q={q}>{(d) => (
        <div className="stack">
          {d.items.length === 0 && <Empty>Nothing here yet.</Empty>}
          {d.items.map((x) => (
            <Panel key={x.id} h={<>{x.label} <Status s={x.status} /> <span className="muted">version {x.version}</span></>}
              right={<div className="acts">
                {can("semantics.propose") && ["PROPOSED", "APPROVED"].includes(x.status) && <Btn sm onClick={() => setOpen(x)}>{x.status === "APPROVED" ? "Propose a change" : "Edit"}</Btn>}
                {x.can_approve && x.status === "PROPOSED" && <><Btn sm busy={busy === x.id + "reject"} onClick={() => decide(x, "reject", "Rejected.")}>Reject</Btn><Btn sm pri disabled={x.missing.length > 0} busy={busy === x.id + "approve"} onClick={() => decide(x, "approve", "Approved.")}>Approve</Btn></>}
                {x.can_approve && x.status === "APPROVED" && <Btn sm busy={busy === x.id + "deprecate"} onClick={() => decide(x, "deprecate", "Withdrawn.")}>Withdraw</Btn>}
              </div>}>
              <KeyValues items={[
                ["Key", <span className="mono wrap">{x.key}</span>],
                ["Definition", x.data.definition || "Missing"],
                ...(x.data.join ? [["Join", <span className="mono wrap">{x.data.join} ({x.data.cardinality})</span>]] : []),
                ...(kind === "RELATIONSHIP" ? [["Connects", `${x.data.source} to ${x.data.target}`]] : []),
                ...(kind === "METRIC" ? [["Calculation", `${x.data.aggregation || "?"} of ${x.asset || "?"}.${x.data.column || "?"}`], ["Grain", x.data.grain || "Missing"], ["Unit", x.data.unit || "Missing"], ["Filters", x.data.filters || "Missing"]] : []),
                ...(x.data.questions?.length && x.status === "PROPOSED" ? [["Questions from the AI", <ul>{x.data.questions.map((t) => <li key={t}>{t}</li>)}</ul>]] : []),
                ...(x.missing.length ? [["Still needed", x.missing.join(", ")]] : []),
                ...(x.mapped_to.length ? [["Used in", <span className="row">{x.mapped_to.map((m) => <Link className="link" key={m.text} to={at(`assets/${m.asset_id}`)}>{m.text}</Link>)}</span>]] : []),
              ]} />
              {can("semantics.approve") && x.status === "APPROVED" && ["CONCEPT", "PROPERTY", "TERM"].includes(kind) && <Map item={x} onDone={q.reload} />}
            </Panel>
          ))}
        </div>
      )}</Loaded>
      {open && <Editor item={open} onClose={() => setOpen(null)} onSaved={() => { setOpen(null); q.reload(); }} />}
    </>
  );
}

function Map({ item, onDone }) {
  const [open, setOpen] = useState(false);
  return <>{<Btn sm onClick={() => setOpen(true)}>Use on a table</Btn>}{open && <MapDialog item={item} onClose={() => setOpen(false)} onDone={() => { setOpen(false); onDone(); }} />}</>;
}

function AssetPicker({ asset, column, onAsset, onColumn, needColumn }) {
  const assets = useGet("/assets?state=REGISTERED&limit=200");
  const detail = useGet(asset ? `/assets/${asset}` : "/me");
  const columns = (asset && detail.data?.columns) || [];
  return (
    <>
      <Field label="Table" value={asset} onChange={onAsset} options={[["", "Choose a table"], ...(assets.data?.items || []).map((a) => [a.id, a.location])]} />
      <Field label="Column" value={column} onChange={onColumn} options={[["", needColumn ? "Choose a column" : "The whole table"], ...columns.map((c) => c.name)]} />
    </>
  );
}

function MapDialog({ item, onClose, onDone }) {
  const [asset, setAsset] = useState("");
  const [column, setColumn] = useState("");
  const [act, busy] = useAct();
  const property = item.kind === "PROPERTY";
  const save = async () => { if (await act("map", () => dps.post("/mappings", { kind: item.kind, key: item.key, asset_id: asset, column }), "Mapped.")) onDone(); };
  return (
    <Modal title={`Use ${item.label}`} onClose={onClose}>
      <div className="form"><AssetPicker asset={asset} column={column} needColumn={property} onAsset={(a) => { setAsset(a); setColumn(""); }} onColumn={setColumn} /></div>
      <div className="acts"><Btn onClick={onClose}>Cancel</Btn><Btn pri busy={busy} disabled={!asset || (property && !column)} onClick={save}>Save</Btn></div>
    </Modal>
  );
}

function Editor({ item, onClose, onSaved }) {
  const isNew = !item.key;
  const [v, setV] = useState({ key: item.key || "", label: item.label || "", domain: item.domain || "", data: { ...item.data } });
  const concepts = useGet("/definitions?kind=CONCEPT&status=APPROVED");
  const [act, busy] = useAct();
  const { kind } = item;
  const data = (k) => ({ value: v.data[k], onChange: (x) => setV((o) => ({ ...o, data: { ...o.data, [k]: x } })) });
  const save = async () => { if (await act("save", () => dps.post("/definitions", { kind, ...v, domain: v.domain || null }), "Saved as a proposal.")) onSaved(); };
  const options = [["", "Choose a concept"], ...(concepts.data?.items || []).map((c) => [c.key, c.label])];
  return (
    <Modal title={isNew ? `Add a ${ONE[kind]}` : item.label} onClose={onClose}>
      <div className="form">
        <Field label="Name" value={v.label} onChange={(label) => setV({ ...v, label })} />
        <Field label="Key" value={v.key} disabled={!isNew} onChange={(key) => setV({ ...v, key })} hint={kind === "METRIC" ? "For example lending.outstanding_balance" : "For example banking:Customer"} />
        <Field full area label="Definition" {...data("definition")} />
        <Field label="Domain" value={v.domain} onChange={(domain) => setV({ ...v, domain })} />
        {kind === "RELATIONSHIP" && <><Field label="From concept" options={options} {...data("source")} /><Field label="To concept" options={options} {...data("target")} /><Field label="Join" {...data("join")} /></>}
        {kind === "METRIC" && (
          <>
            <AssetPicker needColumn asset={v.data.asset_id || ""} column={v.data.column || ""}
              onAsset={(asset_id) => setV({ ...v, data: { ...v.data, asset_id, column: "" } })} onColumn={(column) => setV((o) => ({ ...o, data: { ...o.data, column } }))} />
            <Field label="Aggregation" options={["", "SUM", "AVG", "MIN", "MAX", "COUNT", "COUNT_DISTINCT"]} {...data("aggregation")} />
            <Field label="Grain" hint="What does one row mean?" {...data("grain")} />
            <Field label="Additivity" hint="Can it be added up across dates, customers or branches?" {...data("additivity")} />
            <Field label="Filters" hint="Write “None” if there are none." {...data("filters")} />
            <Field label="Time field" hint="Write “Not applicable” if there is none." {...data("time_field")} />
            <Field label="Unit" hint="For example SGD, or number of loans" {...data("unit")} />
            <Field label="Empty values" hint="How are they treated?" {...data("null_handling")} />
          </>
        )}
      </div>
      <div className="acts"><Btn onClick={onClose}>Cancel</Btn><Btn pri busy={busy} disabled={!v.key || !v.label} onClick={save}>Save proposal</Btn></div>
    </Modal>
  );
}

export default function Glossary() {
  const [params, setParams] = useSearchParams();
  const kind = params.get("kind") || "CONCEPT";
  return (
    <Definitions key={kind} kind={kind} title="Glossary and metrics" desc="Business meaning that is shared by all data products. Each entry is proposed, then approved by a steward.">
      <Choice tabs label="Kind" options={KINDS} value={kind} onChange={(k) => setParams({ kind: k })} />
    </Definitions>
  );
}
