import React, { useEffect, useMemo, useRef, useState } from "react";
import { HashRouter, Link, matchPath, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { MODULES } from "../modules";
import { request } from "./api";
import Home from "./Home";
import { ModuleContext, SessionContext, useSession } from "./session";
import { ErrorBox, I, ModuleBoundary, ToastProvider, useLoad } from "./ui";

const loadSession = () => request("GET", "/hub/session");
const small = window.matchMedia("(max-width:760px)");
const isSmall = () => small.matches;

function NavGroup({ title, icon, links, closed }) {
  const { pathname } = useLocation();
  const inside = links.some((s) => pathname.startsWith(s.to));
  const [open, setOpen] = useState(!closed || inside);
  useEffect(() => { if (inside) setOpen(true); }, [inside]);
  return (
    <div className={`group ${open ? "open" : ""}`}>
      <button type="button" className="ghead" aria-expanded={open} onClick={() => setOpen(!open)}>
        <I n={icon} />
        <span className="lbl">{title}</span>
        <svg className="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>
      </button>
      <div className="sub">{links.map((s) => <NavLink key={s.to} to={s.to}>{s.title}</NavLink>)}</div>
    </div>
  );
}

// Asks each module's backend who the user is. One failing backend does not affect the others.
function useModuleUsers(modules) {
  const [users, setUsers] = useState({});
  useEffect(() => {
    let active = true;
    for (const m of modules) {
      if (!m.loadUser) continue;
      m.loadUser().then((user) => ({ user }), (error) => ({ error }))
        .then((state) => active && setUsers((all) => ({ ...all, [m.id]: state })));
    }
    return () => { active = false; };
  }, [modules]);
  return users;
}

function Shell({ modules }) {
  const session = useSession();
  const { pathname } = useLocation();
  const [collapsed, setCollapsed] = useState(isSmall);
  const showNav = useRef(null), hideNav = useRef(null);
  const users = useModuleUsers(modules);
  const screens = modules.flatMap((m) => m.screens
    .filter((s) => !s.needs || users[m.id]?.user?.permissions.includes(s.needs))
    .map((s) => ({ ...s, module: m, to: `/${m.id}/${s.path}` })));
  const current = screens.find((s) => matchPath(s.to, pathname));
  const parent = current?.hidden && screens.find((s) => s.module === current.module && s.path === (current.parent || current.path.split("/")[0]));
  const waiting = modules.some((m) => m.loadUser && !users[m.id]);
  const title = current?.title || (pathname === "/" ? "Home" : waiting ? "Loading" : "Page not found");

  useEffect(() => { document.title = `${title} · ${session.product_name}`; }, [title, session.product_name]);
  useEffect(() => {
    if (isSmall()) setCollapsed(true);
    document.getElementById("main")?.scrollTo(0, 0);
  }, [pathname]);
  useEffect(() => {
    const resized = () => setCollapsed(small.matches);
    small.addEventListener("change", resized);
    return () => small.removeEventListener("change", resized);
  }, []);
  // On a phone the menu covers the page: Escape closes it, like a tap beside it.
  useEffect(() => {
    if (collapsed || !isSmall()) return undefined;
    const close = (e) => { if (e.key === "Escape") toggle(true); };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [collapsed]);
  const toggle = (hide) => {
    setCollapsed(hide);
    requestAnimationFrame(() => (hide ? showNav : hideNav).current?.focus());
  };

  return (
    <div className={`app ${collapsed ? "collapsed" : ""}`}>
      <nav aria-label="Main navigation" inert={collapsed ? "" : undefined}>
        <div className="brand">
          {session.has_logo && <img className="logo" src="/hub/logo" alt="" />}
          <span className="prod">{session.product_name}</span>
          <span className="sp" />
          <button type="button" className="iconbtn" ref={hideNav} onClick={() => toggle(true)} aria-label="Hide navigation"><I n="panel" /></button>
        </div>
        <div className="scroll">
          <div className="top"><NavLink to="/" end><I n="space" />Home</NavLink></div>
          <div className="sep" />
          {modules.map((m) => {
            const mine = screens.filter((s) => s.module === m && !s.hidden);
            const sections = [...new Set(mine.map((s) => s.section || m.title))];
            return (
              <React.Fragment key={m.id}>
                {sections.map((name) => {
                  const links = mine.filter((s) => (s.section || m.title) === name), icon = m.sectionIcons?.[name] || m.icon;
                  // A section that is one page of the same name is a plain link, without a level to open.
                  return links.length === 1 && links[0].title === name
                    ? <div className="top" key={name}><NavLink to={links[0].to} className={({ isActive }) => (isActive || parent?.to === links[0].to ? "active" : "")}><I n={icon} />{name}</NavLink></div>
                    : <NavGroup key={name} title={name} icon={icon} closed={m.closedSections?.includes(name)} links={links} />;
                })}
                {users[m.id]?.error && <div className="nav-note">{m.title} is not available right now.</div>}
              </React.Fragment>
            );
          })}
        </div>
        <div className="user">
          <div className="av" aria-hidden="true">{session.username.slice(0, 2).toUpperCase()}</div>
          <div className="user-who"><b>{session.username}</b></div>
        </div>
      </nav>
      <div className="nav-back" onClick={() => toggle(true)} />
      <main id="main">
        <div className="topbar">
          <button type="button" className="iconbtn open-nav" ref={showNav} onClick={() => toggle(false)} aria-label="Show navigation"><I n="panel" /></button>
          <div className="crumb">{parent ? <><Link className="link" to={parent.to}>{parent.title}</Link> / </> : current && current.section !== title && `${current.section || current.module.title} / `}<b>{title}</b></div>
        </div>
        <div id="view">
          <ModuleBoundary key={pathname}>
            <Routes>
              <Route path="/" element={<Home modules={modules} screens={screens} users={users} />} />
              {screens.map(({ to, View, module }) => (
                <Route key={to} path={to} element={<ModuleContext.Provider value={users[module.id]?.user}><View /></ModuleContext.Provider>} />
              ))}
              <Route path="*" element={waiting ? <div className="loading">Loading…</div> : <div className="empty">This page does not exist, or you do not have access to it.</div>} />
            </Routes>
          </ModuleBoundary>
        </div>
      </main>
    </div>
  );
}

export default function App() {
  const { data: session, error } = useLoad(loadSession);
  const modules = useMemo(() => MODULES.filter((m) => session?.modules.includes(m.id)), [session]);
  if (error) return <div className="page-msg"><ErrorBox error={error} /></div>;
  if (!session) return <div className="page-msg loading">Loading…</div>;
  return (
    <SessionContext.Provider value={session}>
      <ToastProvider><HashRouter><Shell modules={modules} /></HashRouter></ToastProvider>
    </SessionContext.Provider>
  );
}
