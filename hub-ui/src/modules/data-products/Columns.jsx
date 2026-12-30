import React, { useState } from "react";
import { Link } from "react-router-dom";
import { Btn, Choice, Empty, Loaded, Panel, Tags, useAct } from "../../shell/ui";
import { AiBar } from "./Ai";
import { at, CLASS_OPTIONS, dps, label, Status } from "./api";

const FEW = 12;
const same = (a, b) => String(a ?? "").trim().toLowerCase() === String(b ?? "").trim().toLowerCase();

// Each table's texts: what is defined now, beside what the AI suggests.
export default function Columns({ c, set, assets, ai, locked, onChange }) {
  const [only, setOnly] = useState("");
  return (
    <>
      <AiBar ai={ai} action={<Choice label="Rows" options={[["", "All"], ["missing", "Missing only"]]} value={only} onChange={setOnly} />} />
      <Loaded q={assets}>{(list) => (list.length ? list.map((a) => (
        <TableTexts key={a.id} a={a} chosen={c.columns[a.id] || []} locked={locked} only={only} suggestions={ai.suggestions.filter((s) => s.asset_id === a.id && s.kind === "METADATA")}
          onChoose={(next) => set("columns")({ ...c.columns, [a.id]: next })} onChange={() => { ai.reload(); onChange(); }} />
      )) : <Empty>Choose tables first.</Empty>)}</Loaded>
    </>
  );
}

function TableTexts({ a, chosen, locked, only, suggestions, onChoose, onChange }) {
  const [all, setAll] = useState(false);
  const [act, busy] = useAct();
  const offered = Object.fromEntries(suggestions.map((s) => [s.field, s]));
  const rows = [
    { field: "description", name: "About the table", value: a.description, source: a.source_description },
    { field: "classification", name: "Classification", value: a.classification },
    { field: "tags", name: "Tags", value: a.tags },
    ...a.columns.map((x) => ({ field: `columns.${x.name}.description`, column: x, value: x.description, source: x.source_description })),
  ].map((r) => ({ ...r, missing: !r.value?.length, s: offered[r.field] && !same(offered[r.field].proposed.value, r.value) ? offered[r.field] : null }));
  const wanted = only ? rows.filter((r) => r.missing) : rows;
  const shown = all || wanted.length <= FEW + 3 ? wanted : wanted.slice(0, FEW + 3);
  // Only what is on the screen can be accepted together, so nobody accepts text they have not seen.
  const bulk = shown.filter((r) => r.missing && r.s?.can_decide && r.field.endsWith("description"));
  const described = a.columns.filter((x) => x.description).length;
  const find = (n) => chosen.find((x) => x.name === n);
  const entry = (x) => find(x.name) || { name: x.name, required: x.nullable === false };
  const toggle = (n) => onChoose(find(n) ? chosen.filter((x) => x.name !== n) : a.columns.filter((x) => x.name === n || find(x.name)).map(entry));
  const everything = chosen.length === a.columns.length;
  const run = async (name, fn, done) => { const ok = await act(name, fn, done); if (ok) onChange(); return ok; };
  const save = (r, value, s) => run(r.field, () => (s
    ? dps.post(`/suggestions/${s.id}/decision`, { action: s.can_decide ? "accept" : "choose", edited: same(value, s.proposed.value) ? undefined : { value } })
    : dps.patch(`/assets/${a.id}`, { row_version: a.row_version, fields: { [r.field]: value } })), s && !s.can_decide ? "Added. A reviewer confirms it." : "Saved.");
  return (
    <Panel h={<><Link className="link" to={at(`assets/${a.id}`)}>{a.display_name || a.name}</Link> <span className="muted">{described} of {a.columns.length} columns described</span></>}
      right={bulk.length > 1 && <Btn sm busy={busy === "bulk"} onClick={() => run("bulk", () => dps.post("/suggestions/accept-descriptions", { ids: bulk.map((r) => r.s.id) }), (r) => `${r.accepted} descriptions saved.`)}>Use the {bulk.length} for missing descriptions</Btn>}>
      <div className="row muted">
        <span>{chosen.length} of {a.columns.length} columns are in the contract. Untick those that consumers must not rely on.</span>
        {!locked && <button type="button" className="link" onClick={() => onChoose(everything ? [] : a.columns.map(entry))}>{everything ? "Untick all" : "Tick all"}</button>}
      </div>
      <div className="texts" role="table" aria-label={`Texts of ${a.name}`}>
        <div className="texts-head" role="row"><span role="columnheader">Column</span><span role="columnheader">Defined now</span><span role="columnheader">AI suggestion</span></div>
        {shown.map((r) => (
          <div className="text" role="row" key={r.field}>
            <div role="rowheader" className="name">
              {r.column ? <label><input type="checkbox" disabled={locked} checked={Boolean(find(r.column.name))} onChange={() => toggle(r.column.name)} aria-label={`${r.column.name} is in the contract`} /><span><span className="mono wrap">{r.column.name}</span><small className="mono">{r.column.type}</small></span></label> : <b>{r.name}</b>}
            </div>
            <Text key={String(r.value) + r.s?.id} r={r} canEdit={a.can_review} busy={busy === r.field} onSave={save} onReject={(s) => run(r.field, () => dps.post(`/suggestions/${s.id}/decision`, { action: "reject" }), "Dismissed.")} />
          </div>
        ))}
        {wanted.length === 0 && <Empty>Nothing is missing.</Empty>}
      </div>
      {shown.length < wanted.length && <Btn onClick={() => setAll(true)}>Show all {wanted.length}</Btn>}
    </Panel>
  );
}

const view = (field, v) => (Array.isArray(v) ? <Tags items={v} /> : field === "classification" ? <Status s={v} /> : v);

function Text({ r, canEdit, busy, onSave, onReject }) {
  const [draft, setDraft] = useState(null); // { text, s } while editing
  const list = r.field === "tags";
  const text = (v) => (Array.isArray(v) ? v.join(", ") : v || "");
  const save = async () => {
    const value = list ? draft.text.split(",").map((t) => t.trim()).filter(Boolean) : draft.text.trim();
    if (await onSave(r, value, draft.s)) setDraft(null);
  };
  const title = r.name || r.column.name;
  if (draft) {
    const props = { "aria-label": `Text for ${title}`, value: draft.text, autoFocus: true, onChange: (e) => setDraft({ ...draft, text: e.target.value }) };
    return (
      <div role="cell" className="editing">
        {r.field === "classification" ? <select {...props}><option value="">Not set</option>{CLASS_OPTIONS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select> : <textarea {...props} />}
        <div className="acts"><Btn sm pri busy={busy} disabled={Boolean(draft.s) && !draft.text.trim()} onClick={save}>Save</Btn><Btn sm onClick={() => setDraft(null)}>Cancel</Btn></div>
      </div>
    );
  }
  const { s } = r;
  return (
    <>
      <div role="cell" data-label="Defined now">
        {r.missing ? <span className="missing">Missing</span> : <span className="wrap">{view(r.field, r.value)}</span>}
        {r.source && same(r.source, r.value) && <small className="muted">From dbt or the database</small>}
        {canEdit && <button type="button" className="link" aria-label={`Write the text for ${title}`} onClick={() => setDraft({ text: text(r.value) })}>{r.missing ? "Write it" : "Edit"}</button>}
      </div>
      <div role="cell" data-label="AI suggestion" className={s ? "offer" : ""}>
        {!s ? <span className="muted">None</span> : (
          <>
            <span className="wrap">{view(r.field, s.proposed.value)}</span>
            <small className="muted">{label(s.strength)}{s.outdated && ". The table has changed since"}</small>
            {s.chosen_by && <small className="tag good">✓ Used by {s.chosen_by}</small>}
            {(s.can_decide || s.can_choose) && (
              <div className="acts">
                {(s.can_decide || !s.chosen_by) && <Btn sm busy={busy} onClick={() => onSave(r, s.proposed.value, s)}>Use this</Btn>}
                {r.field !== "classification" && !list && <Btn sm disabled={busy} onClick={() => setDraft({ text: text(s.proposed.value), s })}>Edit first</Btn>}
                <Btn sm disabled={busy} onClick={() => onReject(s)}>Dismiss</Btn>
              </div>
            )}
          </>
        )}
      </div>
    </>
  );
}
