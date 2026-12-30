import React from "react";
import { Link } from "react-router-dom";
import { useModuleUser } from "../../shell/session";
import { Btn, Empty, LinkBtn, Loaded, Notice, Panel, useAct, when } from "../../shell/ui";
import { at, dps, plural, Status, useCan, useGet } from "./api";

const NEXT = { APPROVED: "Publish", CHANGES_REQUESTED: "Make changes" };

// Shown on the hub's home page: what waits for this person, and messages.
export default function Waiting() {
  const q = useGet("/my-work");
  const user = useModuleUser();
  const can = useCan();
  const [act, busy] = useAct();
  const read = async () => { await act("read", () => dps.post("/notifications/read")); q.reload(); };
  return (
    <>
      {user && !user.roles_verified && <Notice>Your roles could not be checked, so only browsing is available. Try again later.</Notice>}
      <Loaded q={q}>{(w) => (
        <div className="work">
          {!w.approvals && !w.products.length ? (
            <Empty>Nothing is waiting for you. {can("product.edit") ? "Create a data product, or open the catalog." : "Look for data in the marketplace."}</Empty>
          ) : (
            <ul className="tasks">
              {w.approvals > 0 && <li><span className="count">{w.approvals}</span><span className="x">{w.approvals === 1 ? "product waits" : "products wait"} for your approval</span><LinkBtn to={at("approvals")}>Open approvals</LinkBtn></li>}
              {w.products.map((p) => (
                <li key={p.id}>
                  <span className="x"><b>{p.name}</b> <span className="muted">version {p.version}{p.suggestions > 0 && `, ${plural(p.suggestions, "AI suggestion")} to check`}</span></span>
                  <Status s={p.status} /><LinkBtn to={at(`catalog/${p.id}`)}>{NEXT[p.status] || "Continue"}</LinkBtn>
                </li>
              ))}
            </ul>
          )}
          {w.notifications.length > 0 && (
            <Panel h="Messages" right={<Btn sm busy={busy === "read"} onClick={read}>Mark all read</Btn>}>
              <div className="list">{w.notifications.map((n) => (
                <div className="li" key={n.id}><div className="x"><div className="wrap">{n.link ? <Link className="link" to={n.link}>{n.message}</Link> : n.message}</div><div>{when(n.at)}</div></div></div>
              ))}</div>
            </Panel>
          )}
        </div>
      )}</Loaded>
    </>
  );
}
