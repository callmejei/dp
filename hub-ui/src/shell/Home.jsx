import React from "react";
import { Head, LinkBtn } from "./ui";
import { ModuleContext, useSession } from "./session";

export default function Home({ modules, screens, users }) {
  const { username } = useSession();
  return (
    <>
      <Head title={`Welcome, ${username}`} desc="What needs your attention, and where to go next." />
      <div className="stack home">
        {modules.map(({ Summary, ...m }) => (
          <section key={m.id} aria-label={m.title}>
            <div className="row"><h2>{m.title}</h2><span className="sp" />{screens.filter((s) => s.module.id === m.id && s.start).map((s) => <LinkBtn key={s.to} sm to={s.to}>{s.title}</LinkBtn>)}</div>
            {Summary && users[m.id]?.user ? <ModuleContext.Provider value={users[m.id].user}><Summary /></ModuleContext.Provider> : <p className="muted">{m.description}</p>}
          </section>
        ))}
      </div>
      {modules.length === 0 && <div className="empty">No functions are switched on. Ask your administrator.</div>}
    </>
  );
}
