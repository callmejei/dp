import React, { useEffect, useState } from "react";
import { Btn, Empty, Field, Head, KeyValues, Loaded, Modal, Pager, Panel, Search, Table, useAct, when } from "../../shell/ui";
import { dps, query, label, Status, useGet, useSlow, waitForJobs } from "./api";

export function Sources() {
  const q = useGet("/admin/sources");
  const [act, busy] = useAct();
  const [edit, setEdit] = useState(null);
  const [mapping, setMapping] = useState(false);
  const scan = async (s) => { await act(s.id, async () => waitForJobs([(await dps.post(`/admin/sources/${s.id}/scan`)).job_id]), "Scan finished."); q.reload(); };
  return (
    <>
      <Head title="Data sources" desc="Only the listed schemas are read, and only their structure. Passwords stay in the worker’s settings.">
        <Btn onClick={() => setMapping(true)}>Link a Trino catalog</Btn>
        <Btn pri icon="plus" onClick={() => setEdit({ kind: "trino", port: "443", use_tls: true, scopes: [] })}>Add a source</Btn>
      </Head>
      <Loaded q={q}>{(d) => (
        <div className="stack">
          {d.items.length === 0 && <Empty>No sources yet.</Empty>}
          {d.items.map((s) => (
            <Panel key={s.id} h={s.key} right={<div className="acts"><Btn sm onClick={() => setEdit(s)}>Edit</Btn><Btn sm busy={busy === s.id} onClick={() => scan(s)}>Scan now</Btn></div>}>
              <KeyValues items={[
                ["Type", s.kind === "trino" ? "Trino" : "PostgreSQL"], ["Address", <span className="mono wrap">{s.host}:{s.port}</span>], ["Account", s.username], ["Password variable", <span className="mono wrap">{s.password_env}</span>],
                ["Schemas", s.scopes.map((x) => `${x.catalog}.${x.schema_name}`).join(", ")], ["Assets", s.assets],
                ["Last scan", s.last_scan ? <span className="row"><Status s={s.last_scan.status} />{when(s.last_scan.at)} {s.last_scan.error}</span> : "Never"],
              ]} />
            </Panel>
          ))}
          <Panel h="Linked Trino catalogs">
            <p className="muted">These catalogs show the same tables as a PostgreSQL source, so each table is listed once.</p>
            <Table rows={d.mappings} empty="None." cols={[["Trino source", (m) => m.trino], ["Catalog", (m) => m.catalog], ["PostgreSQL source", (m) => m.postgres]]} />
          </Panel>
          {edit && <EditSource s={edit} hosts={d.allowed_hosts} onClose={() => setEdit(null)} onDone={() => { setEdit(null); q.reload(); }} />}
          {mapping && <LinkCatalog items={d.items} onClose={() => setMapping(false)} onDone={() => { setMapping(false); q.reload(); }} />}
        </div>
      )}</Loaded>
    </>
  );
}

function EditSource({ s, hosts, onClose, onDone }) {
  const isNew = !s.id;
  const [v, setV] = useState({ key: "", host: hosts[0] || "", database: "", username: "", password_env: "DPS_SOURCE_", ...s, scopes: s.scopes.map((x) => `${x.catalog}.${x.schema_name}`).join("\n") });
  const [act, busy] = useAct();
  const f = (k) => ({ value: v[k], onChange: (x) => setV({ ...v, [k]: x }) });
  const save = async () => {
    const { key, kind, host, port, database, username, password_env, use_tls } = v;
    const scopes = v.scopes.split("\n").map((x) => x.trim()).filter(Boolean).map((x) => { const i = x.indexOf("."); return { catalog: x.slice(0, i), schema_name: x.slice(i + 1) }; });
    if (await act("save", () => dps.put("/admin/sources", { key, kind, host, port: Number(port), database: kind === "trino" ? "" : database, username, password_env, use_tls, scopes }), "Saved. Scan it to find its tables.")) onDone();
  };
  return (
    <Modal title={isNew ? "Add a source" : s.key} onClose={onClose}>
      <div className="form">
        <Field label="Key" disabled={!isNew} hint="Short name in lower case, for example trino-main" {...f("key")} />
        <Field label="Type" disabled={!isNew} options={[["trino", "Trino"], ["postgres", "PostgreSQL"]]} {...f("kind")} />
        <Field label="Host" options={hosts.length ? hosts : [["", "Set DPS_ALLOWED_HOSTS first"]]} {...f("host")} />
        <Field label="Port" inputMode="numeric" {...f("port")} />
        {v.kind === "postgres" && <Field label="Database" disabled={!isNew} {...f("database")} />}
        <Field label="Account" {...f("username")} />
        <Field label="Password variable" hint="Name of the worker setting that holds the password. Never type the password here." {...f("password_env")} />
        <Field full area label="Schemas" hint={v.kind === "trino" ? "One per line, as catalog.schema" : "One per line, as database.schema"} {...f("scopes")} />
      </div>
      <div className="acts"><Btn onClick={onClose}>Cancel</Btn><Btn pri busy={busy} onClick={save}>Save</Btn></div>
    </Modal>
  );
}

function LinkCatalog({ items, onClose, onDone }) {
  const names = (kind) => [["", "Choose"], ...items.filter((s) => s.kind === kind).map((s) => s.key)];
  const [v, setV] = useState({ trino: "", catalog: "", postgres: "" });
  const [act, busy] = useAct();
  const save = async () => { if (await act("map", () => dps.post("/admin/catalog-mappings", v), "Linked.")) onDone(); };
  return (
    <Modal title="Link a Trino catalog" onClose={onClose}>
      <p className="muted">Use this when a Trino catalog reads one of your PostgreSQL databases. Link it before you scan it.</p>
      <div className="form">
        <Field label="Trino source" options={names("trino")} value={v.trino} onChange={(trino) => setV({ ...v, trino })} />
        <Field label="Catalog" value={v.catalog} onChange={(catalog) => setV({ ...v, catalog })} />
        <Field label="PostgreSQL source" options={names("postgres")} value={v.postgres} onChange={(postgres) => setV({ ...v, postgres })} />
      </div>
      <div className="acts"><Btn onClick={onClose}>Cancel</Btn><Btn pri busy={busy} disabled={!v.trino || !v.catalog || !v.postgres} onClick={save}>Link</Btn></div>
    </Modal>
  );
}

export function DbtRuns() {
  const q = useGet("/dbt-runs");
  const [act, busy] = useAct();
  const check = async () => { await act("check", async () => waitForJobs([(await dps.post("/dbt-projects/check")).job_id]), "Checked."); q.reload(); };
  return (
    <>
      <Head title="dbt runs" desc="Runs that Dagster published to HDFS. New runs are picked up automatically."><Btn icon="refresh" busy={busy} onClick={check}>Check now</Btn></Head>
      <Loaded q={q}>{(d) => <Table rows={d.items} id={(r) => r.project + r.run_id} empty="No runs found yet." cols={[
        ["Project", (r) => <><b>{r.project}</b><div className="muted">{r.environment}</div></>], ["Run", (r) => <span className="mono">{r.run_id}</span>], ["Status", (r) => <Status s={r.status} />],
        ["Built", (r) => when(r.generated_at)], ["Details", (r) => <span className="wrap">{r.error || `${r.details.assets} assets, dbt ${r.details.dbt_version}`}{r.details.warnings?.length > 0 && `. ${r.details.warnings.join(". ")}`}</span>],
      ]} />}</Loaded>
    </>
  );
}

const ROLE = { platform_admin: "Admin", data_engineer: "Data engineer", steward: "Steward", product_owner: "Owner" };
const CAN = [["Admin", "Everything"], ["Data engineer", "Creates, edits and submits data products"], ["Steward", "Reviews and approves products, business meanings and metrics"], ["Owner", "Publishes and withdraws approved products"], ["Everyone else", "Uses the marketplace and asks for access"]];

export function Roles() {
  const q = useGet("/admin/roles");
  const [v, setV] = useState({ group_name: "", role: "steward", domain: "" });
  const [act, busy] = useAct();
  const add = async () => { if (await act("add", () => dps.post("/admin/roles", v), "Added.")) { setV({ ...v, group_name: "" }); q.reload(); } };
  const remove = async (r) => { if (await act(r.id, () => dps.del(`/admin/roles/${r.id}`), "Removed.")) q.reload(); };
  return (
    <>
      <Head title="Roles" desc="Connects Active Directory groups to roles." />
      <Loaded q={q}>{(d) => (
        <div className="stack">
          <Table rows={d.items} cols={[["AD group", (r) => r.group_name], ["Role", (r) => ROLE[r.role]], ["Domain", (r) => r.domain || "All"], ["", (r) => <Btn sm busy={busy === r.id} onClick={() => remove(r)}>Remove</Btn>]]} />
          <Panel h="What each role can do"><KeyValues items={CAN} /></Panel>
          <Panel h="Add">
            <div className="form">
              <Field label="AD group" value={v.group_name} onChange={(group_name) => setV({ ...v, group_name })} />
              <Field label="Role" value={v.role} onChange={(role) => setV({ ...v, role })} options={d.roles.map((r) => [r, ROLE[r]])} />
              <Field label="Domain" hint="Leave empty for all domains." value={v.domain} onChange={(domain) => setV({ ...v, domain })} />
            </div>
            <div className="acts"><Btn pri disabled={!v.group_name} busy={busy === "add"} onClick={add}>Add</Btn></div>
          </Panel>
        </div>
      )}</Loaded>
    </>
  );
}

export function Workflows() {
  const q = useGet("/admin/workflows");
  return (
    <>
      <Head title="Approval steps" desc="Who approves a product, by classification. Reviews already in progress keep their steps." />
      <Loaded q={q}>{(d) => <div className="stack">{d.items.map((w) => <Workflow key={w.classification + w.version} w={w} onDone={q.reload} />)}</div>}</Loaded>
    </>
  );
}

function Workflow({ w, onDone }) {
  const [steps, setSteps] = useState(w.steps);
  const [act, busy] = useAct();
  const dirty = JSON.stringify(steps) !== JSON.stringify(w.steps);
  const set = (i, k) => (x) => setSteps(steps.map((s, n) => (n === i ? { ...s, [k]: x } : s)));
  const save = async () => { if (await act("save", () => dps.put("/admin/workflows", { classification: w.classification, steps }), "Saved.")) onDone(); };
  return (
    <Panel h={label(w.classification)} right={<div className="acts"><Btn sm onClick={() => setSteps([...steps, { name: "", rule: "steward", group: "" }])}>Add a step</Btn><Btn sm pri disabled={!dirty || !steps.length} busy={busy} onClick={save}>Save</Btn></div>}>
      <div className="stack">{steps.map((s, i) => (
        <div className="form" key={i}>
          <Field label={`Step ${i + 1}`} value={s.name} onChange={set(i, "name")} />
          <Field label="Approved by" value={s.rule} onChange={set(i, "rule")} options={[["steward", "A steward"], ["business_owner", "The business owner"]]} />
          <Field label="AD group" hint="Optional. Limits the step to one group." value={s.group} onChange={set(i, "group")} />
          <div><Btn sm onClick={() => setSteps(steps.filter((_, n) => n !== i))}>Remove step</Btn></div>
        </div>
      ))}</div>
    </Panel>
  );
}

export function Operations() {
  const health = useGet("/admin/health");
  const jobs = useGet("/admin/jobs");
  const [act, busy] = useAct();
  const reload = () => { health.reload(); jobs.reload(); };
  const retry = async (j) => { if (await act(j.id, () => dps.post(`/admin/jobs/${j.id}/retry`), "Waiting to run again.")) reload(); };
  useEffect(() => { const t = setInterval(() => { health.reload(); jobs.reload(); }, 10000); return () => clearInterval(t); }, [health.reload, jobs.reload]);
  return (
    <>
      <Head title="Jobs and health"><Btn icon="refresh" onClick={reload}>Refresh</Btn></Head>
      <Loaded q={health}>{(h) => {
        const alive = h.worker_seen_at && Date.now() - new Date(h.worker_seen_at) < 60000;
        return (
          <div className="stack">
            <div className="stats">
              <div className="stat"><div className="l">Worker</div><div className="v">{alive ? "Running" : "Stopped"}</div><div className="d muted">Last seen {when(h.worker_seen_at) || "never"}</div></div>
              <div className="stat"><div className="l">Waiting jobs</div><div className="v">{h.counts.QUEUED || 0}</div></div>
              <div className="stat"><div className="l">Failed jobs</div><div className="v">{h.counts.FAILED || 0}</div></div>
            </div>
            <Panel h="Settings"><KeyValues items={Object.entries(h.settings)} /></Panel>
          </div>
        );
      }}</Loaded>
      <h3>Latest jobs</h3>
      <Loaded q={jobs}>{(d) => <Table rows={d.items} cols={[
        ["Job", (j) => j.kind.replaceAll("_", " ")], ["Status", (j) => <Status s={j.status} />], ["Tries", (j) => j.attempts], ["Started by", (j) => j.created_by], ["Created", (j) => when(j.created_at)],
        ["Problem", (j) => <span className="wrap">{j.error}</span>], ["", (j) => j.status === "FAILED" && <Btn sm busy={busy === j.id} onClick={() => retry(j)}>Run again</Btn>],
      ]} />}</Loaded>
    </>
  );
}

export function Audit() {
  const [text, setText] = useState("");
  const [offset, setOffset] = useState(0);
  const q = useGet("/audit-events" + query({ q: useSlow(text), offset }));
  return (
    <>
      <Head title="Audit history" desc="Who did what, and when. Entries cannot be changed." />
      <div className="toolbar"><Search label="Search by person, action or item" value={text} onChange={(v) => { setText(v); setOffset(0); }} /></div>
      <Loaded q={q}>{(d) => (
        <>
          <Table rows={d.items} cols={[["When", (e) => when(e.at)], ["Who", (e) => e.username], ["Action", (e) => e.action], ["Item", (e) => e.object_type], ["Details", (e) => <span className="mono wrap">{Object.entries(e.summary).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ")}</span>]]} />
          <Pager total={d.total} limit={50} offset={offset} onChange={setOffset} />
        </>
      )}</Loaded>
    </>
  );
}
