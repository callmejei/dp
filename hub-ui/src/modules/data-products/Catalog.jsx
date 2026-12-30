import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Btn, Field, Head, LinkBtn, Modal, Notice, Table, day, useAct, when } from "../../shell/ui";
import { at, dps, plural, Status, useCan, useGet, waitForJobs } from "./api";
import { Browse } from "./Browse";
import { Place, placeName } from "./Places";

export function Catalog() {
  const can = useCan();
  const q = useGet("/products");
  const dbt = useGet("/dbt-projects");
  const [act, busy] = useAct();
  const check = async () => { await act("check", async () => waitForJobs([(await dps.post("/dbt-projects/check")).job_id]), "Checked HDFS for new dbt runs."); dbt.reload(); };
  const [text, setText] = useState("");
  const match = (r) => [r.name, r.description, placeName(r), r.business_owner, ...r.tags, ...r.also_in.map(placeName)].join(" ").toLowerCase().includes(text.trim().toLowerCase());
  const rows = q.data && { ...q, data: { items: byProduct(q.data.items).filter(match) } };
  return (
    <>
      <Head title="Data product catalog" desc="Every data product, from first draft to published. Open one to complete it with the help of AI.">
        {dbt.data?.can_register && <Btn icon="refresh" busy={busy === "check"} onClick={check}>Check for new dbt projects</Btn>}
        {can("product.edit") && <LinkBtn pri to={at("create")}>Create data product</LinkBtn>}
      </Head>
      <div className="stack">
        <FromDbt q={dbt} />
        <Browse q={rows || q} name="catalog" text={text} onText={setText} placeholder="Search by name, description, owner or tag" statuses={(r) => [r.next, r.live].filter(Boolean).map((v) => v.status)} tile={tile}
          list={(items) => <Table rows={items} cols={[
            ["Product", (r) => <><Link className="link" to={at(`catalog/${r.main}`)}>{r.name}</Link><div className="muted">{r.from_dbt ? "From dbt" : "Created here"}</div></>],
            ["Domain", (r) => <><span className="wrap">{placeName(r) || <span className="muted">Not set</span>}</span>{r.also_in.map((p) => <div className="muted wrap" key={placeName(p)}>{placeName(p)}</div>)}</>],
            ["In progress", (r) => r.next && <Version p={r.next} />],
            ["Live", (r) => r.live && <Version p={r.live} />],
            ["Owner", (r) => r.business_owner || <span className="muted">Not set</span>],
            ["Updated", (r) => <span className="keep">{day(r.updated_at)}</span>],
          ]} />} />
      </div>
    </>
  );
}

const tile = (r) => (
  <>
    <h3><Link className="link" to={at(`catalog/${r.main}`)}>{r.name}</Link></h3>
    <p>{r.description || "No description yet."}</p>
    <dl>
      {r.next && <div><dt>In progress</dt><dd><Version p={r.next} /></dd></div>}
      {r.live && <div><dt>Live</dt><dd><Version p={r.live} /></dd></div>}
    </dl>
    <div className="facts"><span>{plural(r.assets, "table")}</span>{r.from_dbt && <span>dbt</span>}<span>{r.business_owner ? `Owner ${r.business_owner}` : "No owner yet"}</span><span>{day(r.updated_at)}</span></div>
  </>
);

// One row for each product, with the version being prepared beside the one people use now.
function byProduct(versions) {
  const rows = {};
  for (const v of versions) {
    const row = (rows[v.product_id] ||= {});
    row[["PUBLISHED", "DEPRECATED"].includes(v.status) ? "live" : "next"] ||= v;
  }
  return Object.entries(rows).map(([id, r]) => ({ ...(r.next || r.live), ...r, id, main: (r.next || r.live).id }));
}

const Version = ({ p }) => (
  <>
    <div className="row keep"><Link className="link" to={at(`catalog/${p.id}`)}>{p.version}</Link><Status s={p.status} /></div>
    {p.ready && <div className="muted keep">{p.ready[0] === p.ready[1] ? "Ready to submit" : `${p.ready[0]} of ${p.ready[1]} checks done`}</div>}
  </>
);

// Shown only when a dbt project waits to be registered, or could not be read.
function FromDbt({ q }) {
  const [open, setOpen] = useState(null);
  const waiting = q.data?.items.filter((x) => !x.registered) || [];
  if (q.error || !q.data?.can_register || (!waiting.length && !q.data.problems.length)) return null;
  return (
    <section className="found" aria-label="dbt projects">
      <h2>{waiting.length ? "Found in dbt projects" : "dbt projects"}</h2>
      {waiting.map((x) => (
        <div className="li" key={x.project_id + x.key}>
          <div className="x"><div className="wrap">{x.name}</div><div className="wrap">{x.project} ({x.environment}), {plural(x.tables.length, "table")}, built {when(x.generated_at)}</div></div>
          <Btn sm pri onClick={() => setOpen(x)}>Register</Btn>
        </div>
      ))}
      {q.data.problems[0] && <Notice>A dbt run of {q.data.problems[0].project} could not be read on {when(q.data.problems[0].at)}: {q.data.problems[0].error}</Notice>}
      {open && <Register item={open} onClose={() => setOpen(null)} />}
    </section>
  );
}

function Register({ item, onClose }) {
  const go = useNavigate();
  const [act, busy] = useAct();
  const [v, setV] = useState({ name: item.name, domain: item.values.domain || "", subdomain: item.values.subdomain || "" });
  const [ids, setIds] = useState(item.tables.map((t) => t.id));
  const toggle = (id) => setIds(ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);
  const save = async () => {
    const made = await act("register", () => dps.post(`/dbt-projects/${item.project_id}/register`, { ...v, key: item.key, asset_ids: ids }), "Registered. The draft is in the catalog.");
    if (made) go(at(`catalog/${made.version_id}`));
  };
  return (
    <Modal title={`Register ${item.name}`} onClose={onClose}>
      <div className="stack">
        <span className="muted">This makes a draft data product. Everything written in the dbt project is filled in, and later runs keep it up to date.</span>
        <div className="form"><Field full label="Name" value={v.name} onChange={(name) => setV({ ...v, name })} /><Place value={v} onChange={(x) => setV({ ...v, ...x })} /></div>
        <div><b>Tables</b><div className="columns">{item.tables.map((t) => <label key={t.id}><input type="checkbox" checked={ids.includes(t.id)} onChange={() => toggle(t.id)} /><span className="wrap">{t.name}</span></label>)}</div></div>
      </div>
      <div className="acts"><Btn onClick={onClose}>Cancel</Btn><Btn pri busy={busy} disabled={v.name.trim().length < 3 || !ids.length} onClick={save}>Register</Btn></div>
    </Modal>
  );
}
