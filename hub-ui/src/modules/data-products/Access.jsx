import React, { useEffect } from "react";
import { Link } from "react-router-dom";
import { Btn, Empty, Head, Loaded, Panel, Table, useAct, when } from "../../shell/ui";
import { at, dps, Status, useGet } from "./api";

export default function Access() {
  const q = useGet("/access-requests");
  const [act, busy] = useAct();
  const { reload } = q;
  useEffect(() => { const t = setInterval(reload, 15000); return () => clearInterval(t); }, [reload]);
  const retry = async (id) => { if (await act(id, () => dps.post(`/access-requests/items/${id}/retry`), "Sending again.")) reload(); };
  return (
    <>
      <Head title="My access requests" desc="The bank’s access portal decides on each request. This page shows its latest answer." />
      <Loaded q={q}>{(d) => (
        <div className="stack">
          {d.items.length === 0 && <Empty>You have not requested anything yet.</Empty>}
          {d.items.map((r) => (
            <Panel key={r.id} h={<Link className="link" to={at(`marketplace/${r.slug}`)}>{r.product}</Link>} right={<span className="muted">{r.summary}</span>}>
              <p className="muted wrap">{when(r.created_at)}, for {r.duration_days} days. {r.purpose}</p>
              <Table rows={r.items} cols={[
                ["Asset", (i) => i.asset], ["Status", (i) => <Status s={i.status} />], ["Portal reference", (i) => <span className="mono">{i.reference}</span>],
                ["Message", (i) => <span className="wrap">{i.message}</span>], ["Checked", (i) => when(i.checked_at)],
                ["", (i) => i.status === "FAILED" && <Btn sm busy={busy === i.id} onClick={() => retry(i.id)}>Send again</Btn>],
              ]} />
            </Panel>
          ))}
        </div>
      )}</Loaded>
    </>
  );
}
