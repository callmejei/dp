import React, { useState } from "react";
import { Link } from "react-router-dom";
import { Btn, Empty, Field, Head, Loaded, Panel, useAct, when } from "../../shell/ui";
import { at, dps, plural, Status, useGet } from "./api";

export function ApprovalSteps({ r }) {
  return (
    <div className="list">
      {r.steps.map((s, i) => {
        const d = r.decisions.find((x) => x.step === i);
        const text = d ? `${d.decision === "approve" ? "Approved" : "Changes requested"} by ${d.username}, ${when(d.at)}` : r.status === "OPEN" && i === r.current_step ? "Waiting" : "Not reached";
        return (
          <div className="li" key={i}>
            <span className={`chk ${d ? (d.decision === "approve" ? "y" : "r") : "n"}`} aria-hidden="true">{d ? (d.decision === "approve" ? "✓" : "!") : i + 1}</span>
            <div className="x"><div>{s.name}</div><div className="wrap">{text}{d?.comment && `: ${d.comment}`}</div></div>
          </div>
        );
      })}
    </div>
  );
}

export default function Approvals() {
  const q = useGet("/approvals");
  return (
    <>
      <Head title="Approvals" desc="Products waiting for a decision. People who prepared a version cannot approve it." />
      <Loaded q={q}>{(d) => (
        <div className="stack">
          {d.items.length === 0 && <Empty>Nothing is waiting for approval.</Empty>}
          {d.items.map((r) => <Request key={r.id} r={r} onDone={q.reload} />)}
        </div>
      )}</Loaded>
    </>
  );
}

function Request({ r, onDone }) {
  const [comment, setComment] = useState("");
  const [act, busy] = useAct();
  const decide = async (decision, done) => { if (await act(decision, () => dps.post(`/approvals/${r.id}/decision`, { decision, comment }), done)) onDone(); };
  return (
    <Panel h={<><Link className="link" to={at(`catalog/${r.version_id}`)}>{r.name}</Link> <span className="muted">version {r.version}</span></>} right={<Status s={r.classification} />}>
      <p className="muted">Sent by {r.submitted_by}, {when(r.created_at)}{r.note && `. “${r.note}”`}</p>
      <ApprovalSteps r={r} />
      {r.new_meanings.length > 0 && (
        <details open={!r.blocked}>
          <summary>{plural(r.new_meanings.length, "new business meaning")} to approve with this product</summary>
          <div className="list">{r.new_meanings.map((m) => <div className="li" key={m.id}><div className="x"><div>{m.label}</div><div className="wrap">{m.definition}{m.aggregation && ` ${m.aggregation} of ${m.column}. Filter: ${m.filters}. Unit: ${m.unit}.`}</div></div><span className="mono muted">{m.table}</span></div>)}</div>
        </details>
      )}
      {r.blocked ? <p className="muted">{r.blocked}</p> : (
        <>
          <Field area label="Comment" hint="Needed when you ask for changes." value={comment} onChange={setComment} />
          <div className="acts"><Btn disabled={!comment.trim()} busy={busy === "request_changes"} onClick={() => decide("request_changes", "Sent back for changes.")}>Ask for changes</Btn><Btn pri busy={busy === "approve"} onClick={() => decide("approve", "Approved.")}>Approve</Btn></div>
        </>
      )}
    </Panel>
  );
}
