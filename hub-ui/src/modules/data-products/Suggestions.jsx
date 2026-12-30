import React, { useState } from "react";
import { Btn, Field, Panel, Tags, useAct } from "../../shell/ui";
import { dps, label, plural, Status } from "./api";

const FIELD = { description: "Description", display_name: "Name", domain: "Domain", tags: "Tags", classification: "Classification", concept: "Concept" };
const fieldName = (path) => {
  const [first, name, last] = path.split(".");
  if (first === "columns") return `${name}: ${last === "property" ? "business property" : "description"}`;
  if (first === "relationships") return `Relationship through ${name}`;
  return FIELD[path] || path.replace("metrics.", "Metric ");
};

const DONE = { accept: "Accepted.", reject: "Dismissed.", choose: "Added to the product.", undo: "Taken out of the product." };

// Suggestions grouped by table. What people use goes into the product; a steward approves it together with the product.
export function SuggestionList({ items, onChange, onComplete }) {
  const [act, busy] = useAct();
  const groups = {};
  for (const s of items) (groups[s.asset_id] ||= []).push(s);
  const decide = async (s, action, edited) => {
    if (await act(s.id, () => dps.post(`/suggestions/${s.id}/decision`, { action, edited }), DONE[action])) onChange();
  };
  return Object.entries(groups).map(([id, list]) => (
    <Panel key={id} h={<>AI suggestions for {list[0].asset} <span className="muted">{plural(list.length, "suggestion")}</span></>}>
      {list.map((s) => <Suggestion key={s.id + s.status} s={s} busy={busy === s.id} onDecide={(...a) => decide(s, ...a)} onComplete={onComplete && (() => onComplete(s.asset_id))} />)}
    </Panel>
  ));
}

// What a metric needs besides its definition. "None" and "Not applicable" are valid answers.
const METRIC = [["filters", "Filters", "Write “None” if every row counts."], ["grain", "Grain", "What does one row mean?"], ["additivity", "Can be added up", "Across dates, customers or branches?"],
  ["time_field", "Time field", "Write “Not applicable” if there is none."], ["unit", "Unit", "For example SGD, or number of branches"], ["null_handling", "Empty values", "How are they treated?"]];

function Suggestion({ s, busy, onDecide, onComplete }) {
  const main = s.kind === "METADATA" ? "value" : "definition";
  const metric = s.kind === "METRIC";
  const p = s.proposed;
  const editable = typeof p[main] === "string" && s.field !== "classification";
  const fields = [main, ...(metric ? METRIC.map(([k]) => k) : [])];
  const [draft, setDraft] = useState(null);
  const edit = () => setDraft(Object.fromEntries(fields.map((k) => [k, p[k] || ""])));
  const put = (k) => (v) => setDraft((d) => ({ ...d, [k]: v }));
  const used = Boolean(s.chosen_by);
  const send = (action) => {
    const changed = Object.fromEntries(Object.entries(draft || {}).filter(([k, v]) => v !== (p[k] || "")));
    onDecide(action, Object.keys(changed).length ? changed : undefined);
  };
  const incomplete = metric && (draft ? fields.some((k) => !draft[k].trim()) : s.missing.length > 0);
  // A metric with open questions is completed first, so that it does not come back at the end.
  const use = () => (incomplete && !draft ? edit() : send("choose"));
  return (
    <div className="sug" data-id={s.id}>
      <div>
        <div className="row"><b className="wrap">{fieldName(s.field)}</b>{used && <span className="tag good">✓ In the product</span>}{s.outdated && <span className="tag">The table has changed since</span>}{p.reuse && <span className="tag acc">Already in the glossary</span>}</div>
        {s.kind !== "METADATA" && <p><b>{p.label}</b> <span className="mono muted">{p.key}</span></p>}
        {!draft ? <p className="wrap">{Array.isArray(p[main]) ? <Tags items={p[main]} /> : s.field === "classification" ? label(p[main]) : p[main]}</p>
          : metric ? (
            <div className="form">
              <Field full area label="Definition" value={draft.definition} onChange={put("definition")} />
              {METRIC.map(([k, name, hint]) => <Field key={k} label={name} hint={hint} value={draft[k]} onChange={put(k)} />)}
            </div>
          ) : <textarea aria-label={fieldName(s.field)} value={draft[main]} onChange={(e) => put(main)(e.target.value)} />}
        {metric && <p className="muted">{p.aggregation} of {p.column}{p.dimensions?.length > 0 && `, by ${p.dimensions.join(", ")}`}{!draft && p.filters && `. Filter: ${p.filters}`}</p>}
        {metric && !draft && s.missing.length > 0 && <p className="warn-text wrap">Still to answer: {s.missing.join(", ")}{onComplete && used && <> <button type="button" className="link" onClick={onComplete}>Complete with AI</button></>}</p>}
        {p.join && <p className="mono muted wrap">{p.join} ({p.cardinality})</p>}
        {p.questions?.length > 0 && (!metric || s.missing.length > 0) && <><b>Questions to answer</b><ul>{p.questions.map((x) => <li key={x}>{x}</li>)}</ul></>}
        {s.current != null && <p className="muted wrap">Now: {Array.isArray(s.current) ? s.current.join(", ") : s.current}</p>}
        <div className="row muted"><Status s={s.strength} /><span className="wrap">{s.evidence.map((e) => e.text).join("; ")}{used && `. Used by ${s.chosen_by}${s.reworded ? ", with changes" : ""}`}</span></div>
      </div>
      {(s.can_decide || s.can_choose) && (
        <div className="acts">
          {draft ? <Btn sm onClick={() => setDraft(null)}>Cancel</Btn> : editable && <Btn sm onClick={edit}>Edit</Btn>}
          {!draft && (used && !s.can_decide ? <Btn sm busy={busy} onClick={() => onDecide("undo")}>Take out</Btn> : <Btn sm busy={busy} onClick={() => onDecide("reject")}>Dismiss</Btn>)}
          {s.can_decide ? <Btn sm pri={Boolean(draft)} busy={busy} onClick={() => send("accept")}>{metric && incomplete ? "Start definition" : "Accept"}</Btn>
            : (draft || !used) && <Btn sm pri={Boolean(draft)} busy={busy} disabled={Boolean(draft) && (metric ? incomplete : !draft[main].trim())} onClick={use}>{used ? "Save" : "Use this"}</Btn>}
        </div>
      )}
    </div>
  );
}
