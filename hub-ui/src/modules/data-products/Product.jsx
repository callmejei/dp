import React, { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Btn, Empty, Field, Head, I, LinkBtn, Loaded, Modal, Notice, Panel, useAct, useLoad } from "../../shell/ui";
import { AiBar, AiHint, useAi, Working } from "./Ai";
import { ApprovalSteps } from "./Approvals";
import { at, CLASS_OPTIONS, dps, label, Status, useCan, useGet } from "./api";
import Columns from "./Columns";
import { Steps, TablePicker } from "./Create";
import { ProductView } from "./Marketplace";
import { OtherPlaces, Place } from "./Places";
import { SuggestionList } from "./Suggestions";

export function Product() {
  const { id } = useParams();
  const q = useGet(`/product-versions/${id}`);
  return <Loaded q={q}>{(p) => (["DRAFT", "CHANGES_REQUESTED"].includes(p.status) ? <Wizard key={p.id + p.status} first={p} reload={q.reload} /> : <Finished p={p} reload={q.reload} />)}</Loaded>;
}

function Finished({ p, reload }) {
  const go = useNavigate();
  const [act, busy] = useAct();
  const can = useCan();
  const [sure, setSure] = useState(null);
  const run = async (action, done) => { setSure(null); if (await act(action, () => dps.post(`/product-versions/${p.id}/${action}`), done)) reload(); };
  const again = async () => { const r = await act("new", () => dps.post(`/products/${p.product_id}/versions`)); if (r) go(at(`catalog/${r.version_id}`)); };
  return (
    <>
      <Head eb={`Version ${p.version}`} title={p.name} desc={p.description}>
        <Status s={p.status} />
        {p.can_publish && p.status === "APPROVED" && <Btn pri busy={busy === "publish"} onClick={() => run("publish", "Published to the marketplace.")}>Publish</Btn>}
        {can("product.edit") && ["IN_REVIEW", "APPROVED"].includes(p.status) && <Btn busy={busy === "withdraw"} onClick={() => run("withdraw", "Moved back to draft.")}>Move back to draft</Btn>}
        {p.status === "PUBLISHED" && <LinkBtn to={at(`marketplace/${p.slug}`)}>See in marketplace</LinkBtn>}
        {can("product.edit") && p.status === "PUBLISHED" && <Btn busy={busy === "new"} onClick={again}>New version</Btn>}
        {p.can_publish && p.status === "PUBLISHED" && <Btn onClick={() => setSure(["deprecate", "Consumers will see that this product is being withdrawn.", "Marked as being withdrawn."])}>Withdraw</Btn>}
        {p.can_publish && ["DEPRECATED", "SUPERSEDED"].includes(p.status) && <Btn onClick={() => setSure(["retire", "This version will no longer be shown anywhere. This cannot be undone.", "Retired."])}>Retire</Btn>}
      </Head>
      <div className="stack">
        <History p={p} />
        <Preview p={p} content={p.content} />
      </div>
      {sure && <Modal title="Are you sure?" onClose={() => setSure(null)}><p>{sure[1]}</p><div className="acts"><Btn onClick={() => setSure(null)}>Cancel</Btn><Btn pri onClick={() => run(sure[0], sure[2])}>Continue</Btn></div></Modal>}
    </>
  );
}

const History = ({ p }) => (
  <>
    {p.history.map((r) => <Panel key={r.id} h={<>Approval <Status s={r.status} /></>}><ApprovalSteps r={r} /></Panel>)}
    {p.versions.length > 1 && <Panel h="Versions"><div className="row">{p.versions.map((v) => <Link key={v.id} className="btn sm" to={at(`catalog/${v.id}`)}>{v.version} <Status s={v.status} /></Link>)}</div></Panel>}
  </>
);

function useAssets(ids) {
  const key = ids.join(",");
  const load = React.useCallback(() => Promise.all((key ? key.split(",") : []).map((i) => dps.get(`/assets/${i}`))), [key]);
  return useLoad(load);
}

// Everyone who can read the catalog can look; only people who may edit can type, and stewards can decide on table texts.
function Wizard({ first, reload }) {
  const go = useNavigate();
  const [p, setP] = useState(first); // the latest from the server
  const [base, setBase] = useState(first); // what the typed content started from
  const [c, setC] = useState(first.content);
  const [step, setStep] = useState(first.content.asset_ids.length ? 2 : 1);
  const [note, setNote] = useState("");
  const [act, busy] = useAct();
  const assets = useAssets(p.content.asset_ids);
  const locked = !p.can_edit;
  const dirty = JSON.stringify(c) !== JSON.stringify(base.content);
  const set = (k) => (v) => setC((o) => ({ ...o, [k]: v }));
  // Text decisions on tables change the checks, not the product, so typed changes stay as they are.
  const refresh = async () => { try { setP(await dps.get(`/product-versions/${p.id}`)); } catch { /* the next save reports it */ } assets.reload(); };
  const ai = useAi(p, refresh);
  useEffect(() => {
    if (!dirty) return undefined;
    const warn = (e) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const save = async (next) => {
    if (dirty && !locked) {
      const fresh = await act("save", async () => {
        await dps.put(`/product-versions/${p.id}`, { row_version: base.row_version, content: c });
        return dps.get(`/product-versions/${p.id}`);
      }, "Saved.");
      if (!fresh) return;
      setP(fresh); setBase(fresh);
      setC((now) => (now === c ? fresh.content : now)); // keep what was typed while saving
    }
    if (next) { setStep(next); document.getElementById("main")?.scrollTo(0, 0); }
  };
  const submit = async () => { if (await act("submit", () => dps.post(`/product-versions/${p.id}/submit`, { note }), "Sent for approval.")) { go(at(`catalog/${p.id}`), { replace: true }); reload(); } };
  const stepOk = (n) => { const mine = p.readiness.filter((r) => r.step === n); return n < 6 && mine.length > 0 && mine.every((r) => r.ok); };
  const problems = p.readiness.filter((r) => !r.ok);
  return (
    <>
      <Head eb={`Version ${p.next_version.version}`} title={c.name} desc={p.next_version.reasons.length ? `New major version because ${p.next_version.reasons.join("; ")}.` : p.dbt_project ? `From the dbt project ${p.dbt_project}. Later runs keep its texts up to date, unless a person changed them.` : undefined}>
        <Status s={p.status} />
      </Head>
      <Steps step={step} done={stepOk} onPick={save} />
      <div className="stack">
        {p.status === "CHANGES_REQUESTED" && p.history[0] && <Notice>Changes were requested: {p.history[0].decisions.at(-1)?.comment}</Notice>}
        {locked && <Notice>A data engineer edits the product details. {canHelp(ai) ? "You can still work on the AI suggestions for the tables." : ""}</Notice>}
        {step === 1 && (locked ? <Panel h="Tables"><Loaded q={assets}>{(list) => <div className="list">{list.map((a) => <div className="li" key={a.id}><Link className="link" to={at(`assets/${a.id}`)}>{a.name}</Link><span className="mono muted wrap">{a.location}</span></div>)}</div>}</Loaded></Panel>
          : <TablePicker ids={c.asset_ids} known={assets.data || []} onChange={(ids) => setC((o) => ({ ...o, asset_ids: ids, columns: Object.fromEntries(Object.entries(o.columns).filter(([k]) => ids.includes(k))) }))} />)}
        {step === 2 && <Details p={p} c={c} setC={setC} set={set} ai={ai} locked={locked} />}
        {step === 3 && <Columns c={c} set={set} assets={assets} ai={ai} locked={locked} onChange={refresh} />}
        {step === 4 && <Meaning c={c} set={set} assets={assets} ai={ai} locked={locked} onChange={refresh} />}
        {step === 5 && <Preview p={p} content={c} />}
        {step === 6 && (
          <Panel h="Ready to submit?">
            <div className="list">{p.readiness.map((r) => (
              <div className="li" key={r.label}>
                <span className={`chk ${r.ok ? "y" : "r"}`} aria-hidden="true">{r.ok ? "✓" : "!"}</span>
                <div className="x"><div className="wrap">{r.label}</div>{!r.ok && <div className="wrap">{r.problems.join("; ")}</div>}</div>
                {!r.ok && r.step < 6 && <Btn sm onClick={() => setStep(r.step)}>Fix</Btn>}
              </div>
            ))}</div>
            {!locked && <Field area label="Note for the approvers" value={note} onChange={setNote} />}
          </Panel>
        )}
        <div className="wizbar">
          {step > 1 && <Btn onClick={() => save(step - 1)}>Back</Btn>}<span className="sp" />
          {!locked && <Btn className="btn saved" busy={busy === "save"} disabled={!dirty} onClick={() => save()}>{dirty ? "Save" : "Saved"}</Btn>}
          {step < 6 ? <Btn pri disabled={busy === "save" || !c.asset_ids.length} onClick={() => save(step + 1)}>Continue</Btn>
            : !locked && <Btn pri disabled={problems.length > 0 || dirty} busy={busy === "submit"} onClick={submit}>Send for approval</Btn>}
        </div>
        {p.versions.length > 1 && <History p={p} />}
      </div>
    </>
  );
}

const canHelp = (ai) => ai.suggestions.some((s) => s.can_decide || s.can_choose);

const AI_FIELDS = ["domain", "subdomain", "description", "purpose", "tags", "classification", "allowed_use"];

function Details({ p, c, setC, set, ai, locked }) {
  const f = (k) => ({ value: c[k], onChange: set(k), disabled: locked });
  const offer = ai.values;
  const empty = AI_FIELDS.filter((k) => offer[k]?.length > 0 && !c[k].length && !(k === "subdomain" && c.domain && c.domain.toLowerCase() !== offer.domain?.toLowerCase()));
  const hint = (k, show) => <AiHint value={offer[k]} now={c[k]} show={show} onUse={locked ? null : () => set(k)(offer[k])} />;
  return (
    <>
      <AiBar ai={ai} action={!locked && empty.length > 0 && <Btn sm onClick={() => setC((o) => ({ ...o, ...Object.fromEntries(empty.map((k) => [k, offer[k]])) }))}>Use the {empty.length} for empty fields</Btn>} />
      <Panel h="What it is">
        <div className="form">
          <Field full label="Name" {...f("name")} />
          <div className="pair"><Place value={c} onChange={setC} disabled={locked} /></div>
          {(offer.domain || offer.subdomain) && <div className="pair">{hint("domain")}{hint("subdomain")}</div>}
          <OtherPlaces list={c.also_in} onChange={set("also_in")} disabled={locked} />
          <Field full area label="Description" {...f("description")} />{hint("description")}
          <Field full area label="Purpose" hint="What should people use it for?" {...f("purpose")} />{hint("purpose")}
          <Field full label="Tags" value={c.tags.join(", ")} disabled={locked} onChange={(v) => set("tags")(v.split(",").map((t) => t.trimStart()))} onBlur={() => set("tags")(c.tags.map((t) => t.trim()).filter(Boolean))} hint="Separate with commas." />{hint("tags")}
        </div>
      </Panel>
      <Panel h="Who looks after it">
        <p className="muted">The AI does not suggest people.</p>
        <div className="form">
          <Field label="Business owner" hint={p.owner_approves ? "User name. Approves the product." : "User name. Told when the product is approved."} {...f("business_owner")} />
          {(p.owner_approves || c.owner_delegate) && <Field label="Owner’s delegate" hint="Approves instead when the owner edited this version." {...f("owner_delegate")} />}
          <Field label="Technical owner" hint="User name" {...f("technical_owner")} />
          <Field label="Steward" hint="User name" {...f("steward")} />
          <Field label="Support contact" {...f("support_contact")} />
        </div>
      </Panel>
      <Panel h="Rules for using it">
        <div className="form">
          <Field label="Classification" options={[["", "Choose"], ...CLASS_OPTIONS]} {...f("classification")} />
          <Field label="Who can see it" disabled={locked} options={[["", "Everyone who can sign in"], ["build", "Only people who build products"]]} value={c.visible_to_roles.length ? "build" : ""}
            onChange={(v) => set("visible_to_roles")(v ? ["product_owner", "data_engineer", "steward"] : [])} />
          {hint("classification", label)}
          <Field full area label="Allowed use" {...f("allowed_use")} />{hint("allowed_use")}
          <Field label="How to read the data" hint="For example Trino" {...f("access_method")} />
          <Field label="How often it is refreshed" {...f("refresh")} />
          <Field label="Freshness target" {...f("freshness")} />
          <Field label="Data quality link" hint="An https address in the bank’s data quality tool. Optional." {...f("quality_link")} />
          <Field full label="Compatibility" {...f("compatibility")} />
          <Field full label="Withdrawal" {...f("deprecation")} />
        </div>
      </Panel>
    </>
  );
}

function Meaning({ c, set, assets, ai, locked, onChange }) {
  const can = useCan();
  const metrics = useGet("/definitions?kind=METRIC&status=APPROVED");
  const [act, busy] = useAct();
  const ask = async () => { if (await act("ask", () => dps.post("/enrichment-runs", { asset_ids: c.asset_ids, kinds: ["SEMANTIC", "METRIC"] }))) await ai.start(); };
  const complete = async (id) => { if (await act("ask", () => dps.post("/enrichment-runs", { asset_ids: [id], kinds: ["METRIC"] }))) await ai.start(); };
  const { meaning } = ai;
  const used = Object.fromEntries(ai.suggestions.filter((s) => s.chosen_by && s.field === "concept").map((s) => [s.asset_id, s.proposed.label]));
  const waiting = ai.suggestions.filter((s) => s.kind !== "METADATA");
  const toggle = (k) => set("metric_keys")(c.metric_keys.includes(k) ? c.metric_keys.filter((x) => x !== k) : [...c.metric_keys, k]);
  return (
    <>
      <div className="aibar" role="status">
        <I n="spark" />
        <div className="x">
          {meaning.running > 0 ? <Working of={meaning} /> : <><b>Business concepts and metrics are optional.</b><div className="muted">They connect the tables to words the whole bank shares. What you use goes into this product, and is approved together with it.{meaning.total > 0 && !waiting.length && " The AI has finished, and there is nothing left to choose."}</div></>}
          {!meaning.running && meaning.errors.map((e) => <div className="bad-text wrap" key={e}>{e}</div>)}
        </div>
        {can("enrichment.run") && !meaning.running && <Btn sm busy={busy === "ask"} onClick={ask}>Suggest with AI</Btn>}
      </div>
      <Panel h="Meaning of the tables">
        <Loaded q={assets}>{(list) => <div className="list">{list.map((a) => <div className="li" key={a.id}><div className="x"><div>{a.display_name || a.name}</div></div>{a.concept || used[a.id] ? <span>{used[a.id] || a.concept}</span> : <span className="muted">No concept yet</span>}</div>)}</div>}</Loaded>
      </Panel>
      <SuggestionList items={waiting} onComplete={can("enrichment.run") && !meaning.running ? complete : undefined} onChange={() => { ai.reload(); onChange(); }} />
      <Panel h="Metrics in this product" right={<Link className="link" to={at("glossary?kind=METRIC")}>All metrics</Link>}>
        <Loaded q={metrics}>{(d) => (d.items.length ? <div className="columns">{d.items.map((m) => (
          <label key={m.key}><input type="checkbox" disabled={locked} checked={c.metric_keys.includes(m.key)} onChange={() => toggle(m.key)} /><span className="wrap"><b>{m.label}</b> <span className="muted">{m.data.definition}</span></span></label>
        ))}</div> : <Empty>There are no approved metrics yet.</Empty>)}</Loaded>
      </Panel>
    </>
  );
}

function Preview({ p, content }) {
  const q = useGet(`/product-versions/${p.id}/preview`);
  return <Loaded q={q}>{(snapshot) => <ProductView content={content} snapshot={snapshot} />}</Loaded>;
}
