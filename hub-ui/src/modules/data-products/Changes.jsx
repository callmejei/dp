import React, { useState } from "react";
import { Link } from "react-router-dom";
import { Choice, Head, Loaded, Pager, Table, when } from "../../shell/ui";
import { at, query, Status, useGet } from "./api";

export default function Changes() {
  const [f, setF] = useState({ severity: "", offset: 0 });
  const q = useGet("/changes" + query(f));
  return (
    <>
      <Head title="Table changes" desc="Changes in registered tables, and the published products they affect." />
      <div className="toolbar"><Choice label="Severity" value={f.severity} onChange={(severity) => setF({ severity, offset: 0 })} options={[["", "All"], ["BREAKING", "Breaking"], ["POTENTIAL", "Possibly breaking"], ["NON_BREAKING", "Safe"]]} /></div>
      <Loaded q={q}>{(d) => (
        <>
          <Table rows={d.items} empty="No changes found." cols={[
            ["Table", (c) => <Link className="link" to={at(`assets/${c.asset_id}`)}>{c.asset}</Link>],
            ["What changed", (c) => c.detail],
            ["Effect", (c) => <Status s={c.severity} />],
            ["Contracts affected", (c) => c.contracts.join(", ") || <span className="muted">None</span>],
            ["Metrics affected", (c) => c.metrics.join(", ") || <span className="muted">None</span>],
            ["Found", (c) => when(c.at)],
          ]} />
          <Pager total={d.total} limit={50} offset={f.offset} onChange={(offset) => setF({ ...f, offset })} />
        </>
      )}</Loaded>
    </>
  );
}
