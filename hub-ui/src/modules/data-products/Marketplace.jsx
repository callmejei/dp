import React, { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Btn, Choice, Empty, Field, Head, KeyValues, LinkBtn, Loaded, Modal, Notice, Panel, Table, Tags, useAct, when } from "../../shell/ui";
import { at, dps, plural, query, Status, useGet, useSlow } from "./api";
import { Browse } from "./Browse";
import { placeName } from "./Places";

// The server searches, because it also looks at tables, columns and metrics.
export function Marketplace() {
  const [text, setText] = useState("");
  const q = useGet("/marketplace/products" + query({ q: useSlow(text) }));
  return (
    <>
      <Head title="Marketplace" desc="Approved data products. Being listed here does not give access to the data; you can request it on the product page.">
        <LinkBtn to={at("access")}>My access requests</LinkBtn>
      </Head>
      <Browse q={q} name="marketplace" text={text} onText={setText} placeholder="Search products, tables, columns and metrics" tile={tile} list={(items) => <Results items={items} />} />
    </>
  );
}

const tile = (p) => (
  <>
    <h3><Link className="link" to={at(`marketplace/${p.slug}`)}>{p.name}</Link></h3>
    <p>{p.description}</p>
    <dl><div><dt>Version {p.version}</dt><dd className="row">{p.status === "DEPRECATED" && <Status s={p.status} />}<Status s={p.classification} /></dd></div></dl>
    <div className="facts"><span>{plural(p.assets, "table")}</span>{p.metrics.length > 0 && <span>{plural(p.metrics.length, "metric")}</span>}<span>Owner {p.business_owner}</span></div>
  </>
);

const Results = ({ items }) => (
  <ul className="results">{items.map((p) => (
    <li key={p.id}>
      <div className="x">
        <h3><Link className="link" to={at(`marketplace/${p.slug}`)}>{p.name}</Link></h3>
        <p>{p.description}</p>
        <div className="facts">{!p.cross_domain && <span>{placeName(p)}</span>}<span>{plural(p.assets, "table")}</span><span>Owner {p.business_owner}</span><span>Version {p.version}</span></div>
        {p.metrics.length > 0 && <div className="facts"><span>Metrics: {p.metrics.join(", ")}</span></div>}
        {p.cross_domain && <div className="facts places"><b>Cross-domain</b>{[p, ...p.also_in].map((x) => <span key={placeName(x)}>{placeName(x)}</span>)}</div>}
      </div>
      <div className="acts"><Status s={p.classification} />{p.status === "DEPRECATED" && <Status s={p.status} />}</div>
    </li>
  ))}</ul>
);

export function MarketplaceProduct() {
  const { slug } = useParams();
  const q = useGet(`/marketplace/products/${slug}`);
  const [asking, setAsking] = useState(false);
  return (
    <Loaded q={q}>{(p) => (
      <>
        <Head eb={placeName(p)} title={p.name} desc={p.description}>
          <a className="btn" href={dps.url(`/marketplace/products/${slug}/contract`)} download={`${slug}-${p.version}-contract.json`}>Download contract</a>
          {p.status === "PUBLISHED" && <Btn pri onClick={() => setAsking(true)}>Request access</Btn>}
        </Head>
        {p.status === "DEPRECATED" && <Notice>This product is being withdrawn. {p.content.deprecation}</Notice>}
        <ProductView content={p.content} snapshot={p.snapshot} extra={[["Version", `${p.version}, published ${when(p.published_at)}`]]} />
        {p.versions.length > 1 && <Panel h="Earlier versions"><div className="list">{p.versions.map((v) => <div className="li" key={v.version}><div className="x"><div>{v.version}</div><div>{when(v.published_at)}</div></div><Status s={v.status} /></div>)}</div></Panel>}
        {asking && <Request p={p} onClose={() => setAsking(false)} />}
      </>
    )}</Loaded>
  );
}

const TABS = [["overview", "Overview"], ["data", "Data and contract"], ["metrics", "Metrics"], ["meaning", "Meaning and lineage"]];

const FLOW = { dbt: "dbt", view: "view", declared: "entered by hand", source: "source system" };

export function ProductView({ content: c, snapshot, extra = [] }) {
  const [tab, setTab] = useState("overview");
  return (
    <div className="stack">
      <Choice tabs label="Part" options={TABS} value={tab} onChange={setTab} />
      {tab === "overview" && (
        <div className="grid g2">
          <Panel h="About"><KeyValues items={[...extra, ["Purpose", c.purpose], ["Domain", placeName(c)], ...(c.also_in?.length ? [["Also belongs to", c.also_in.map(placeName).join(", ")]] : []), ["Business owner", c.business_owner], ["Technical owner", c.technical_owner], ["Steward", c.steward], ["Support", c.support_contact], ["Tags", <Tags items={c.tags} />]]} /></Panel>
          <Panel h="Using it"><KeyValues items={[["Classification", <Status s={c.classification} />], ["Allowed use", c.allowed_use], ["How to read it", c.access_method], ["Refreshed", c.refresh], ["Freshness target", c.freshness || "Not promised"], ["Compatibility", c.compatibility], ["Withdrawal", c.deprecation],
            ["Data quality", c.quality_link ? <a className="link" href={c.quality_link} target="_blank" rel="noreferrer">Open the data quality tool</a> : "No link given"]]} /></Panel>
        </div>
      )}
      {tab === "data" && snapshot.assets.map((a) => (
        <Panel key={a.id} h={a.display_name || a.name} right={<Tags items={[a.system, a.object_type === "VIEW" ? "View" : "Table"]} />}>
          <p className="wrap">{a.description}</p>
          <p className="mono muted wrap">{a.catalog ? `${a.catalog}.${a.schema}.${a.name}` : a.location}</p>
          <Table rows={a.columns} id={(x) => x.name} empty="No columns chosen." cols={[["Column", (x) => <span className="mono">{x.name}</span>], ["Type", (x) => <span className="mono">{x.type}</span>], ["Always filled", (x) => (x.required ? "Yes" : "No")], ["Description", (x) => x.description], ["Business property", (x) => x.property]]} />
        </Panel>
      ))}
      {tab === "metrics" && (snapshot.metrics.length === 0 ? <Empty>This product has no metrics.</Empty> : snapshot.metrics.map((m) => (
        <Panel key={m.key} h={<>{m.label}{m.new && <> <span className="tag acc">New</span></>}</>}>{m.missing?.length > 0 && <p className="warn-text">Still to answer: {m.missing.join(", ")}</p>}<KeyValues items={[["Definition", m.definition], ["Calculation", m.column && `${m.aggregation} of ${m.source}.${m.column}`], ["Grain", m.grain], ["Unit", m.unit], ["Filters", m.filters], ["Can be added up", m.additivity], ["Time field", m.time_field], ["Empty values", m.null_handling]]} /></Panel>
      )))}
      {tab === "meaning" && (
        <div className="grid g2">
          <Panel h="Business concepts">{snapshot.meanings.length === 0 && <Empty>No business meaning is chosen yet.</Empty>}<div className="list">{snapshot.meanings.map((m) => <div className="li" key={m.key}><div className="x"><div>{m.label}{m.new && <> <span className="tag acc">New</span></>}</div><div className="wrap">{m.definition}</div></div><span className="mono muted">{m.key}</span></div>)}</div></Panel>
          <Panel h="Where the data comes from">{snapshot.lineage.length === 0 && <Empty>No lineage is known.</Empty>}<div className="list">{snapshot.lineage.map((e) => <div className="li" key={e.from + e.to}><span className="mono wrap">{e.from} → {e.to}</span><span className="muted">{FLOW[e.kind]}</span></div>)}</div></Panel>
        </div>
      )}
    </div>
  );
}

function Request({ p, onClose }) {
  const [v, setV] = useState({ purpose: "", days: "90", assets: p.snapshot.assets.map((a) => a.id) });
  const [key] = useState(() => crypto.randomUUID?.() || String(Math.random()).slice(2)); // stops a double click making two requests
  const [act, busy] = useAct();
  const [done, setDone] = useState(false);
  const toggle = (id) => setV({ ...v, assets: v.assets.includes(id) ? v.assets.filter((x) => x !== id) : [...v.assets, id] });
  const send = async () => {
    const body = { version_id: p.id, purpose: v.purpose, duration_days: Number(v.days), asset_ids: v.assets };
    if (await act("ask", () => dps.post("/access-requests", body, { "Idempotency-Key": key }))) setDone(true);
  };
  if (done) {
    return (
      <Modal title="Request sent" onClose={onClose}>
        <p>{p.portal_help || "The bank’s access portal decides. You can follow the status on My access requests."}</p>
        <div className="acts"><Btn onClick={onClose}>Close</Btn><LinkBtn pri to={at("access")}>See my requests</LinkBtn></div>
      </Modal>
    );
  }
  return (
    <Modal title={`Request access to ${p.name}`} onClose={onClose}>
      <div className="stack">
        <div className="columns">{p.snapshot.assets.map((a) => <label key={a.id}><input type="checkbox" checked={v.assets.includes(a.id)} onChange={() => toggle(a.id)} /><span className="wrap">{a.display_name || a.name}</span></label>)}</div>
        <Field area label="Why do you need it?" hint="At least 10 characters. The approver reads this." value={v.purpose} onChange={(purpose) => setV({ ...v, purpose })} />
        <Field label="For how long?" value={v.days} onChange={(days) => setV({ ...v, days })} options={[["30", "30 days"], ["90", "90 days"], ["180", "180 days"], ["365", "1 year"]]} />
      </div>
      <div className="acts"><Btn onClick={onClose}>Cancel</Btn><Btn pri busy={busy} disabled={v.purpose.trim().length < 10 || !v.assets.length} onClick={send}>Send request</Btn></div>
    </Modal>
  );
}
