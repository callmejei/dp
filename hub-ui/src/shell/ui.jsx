/* Shared components for every module. They follow the reference UI. */
import React, { createContext, useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";

export const I = ({ n }) => <svg className="i" aria-hidden="true"><use href={`#i-${n}`} /></svg>;

// Status always has text as well as colour.
export const Pill = ({ tone = "", children }) => <span className={`pill ${tone}`}>{children}</span>;

export function Head({ eb, title, desc, children }) {
  return (
    <div className="vh">
      <div className="t">
        {eb && <div className="eyebrow">{eb}</div>}
        <h1>{title}</h1>
        {desc && <p>{desc}</p>}
      </div>
      <div className="acts">{children}</div>
    </div>
  );
}

export const Btn = ({ pri, sm, icon, children, busy, disabled, ...rest }) => (
  <button type="button" className={`btn ${pri ? "pri" : ""} ${sm ? "sm" : ""}`} disabled={disabled || busy} {...rest}>
    {icon && <I n={icon} />}
    {busy ? "Working…" : children}
  </button>
);

export const Panel = ({ h, right, children }) => (
  <div className="panel">
    {h && <h2>{h}<span className="sp" />{right}</h2>}
    {children}
  </div>
);

export const KeyValues = ({ items }) => (
  <div className="kv">
    {items.map(([k, v]) => <React.Fragment key={k}><div>{k}</div><div>{v ?? "Not available"}</div></React.Fragment>)}
  </div>
);

export const ErrorBox = ({ error }) => (
  <div className="errbox" role="alert">
    {error.message}
    {error.requestId && <> Reference: <span className="mono">{error.requestId}</span></>}
  </div>
);

export const Tags = ({ items = [], acc }) => items.map((x) => <span key={x} className={`tag ${acc ? "acc" : ""}`}>{x}</span>);
export const Empty = ({ children }) => <div className="empty">{children}</div>;
export const Notice = ({ children }) => <div className="notice">{children}</div>;
export const when = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "");
export const day = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" }) : "");
export const LinkBtn = ({ to, pri, sm, children }) => <Link className={`btn ${pri ? "pri" : ""} ${sm ? "sm" : ""}`} to={to}>{children}</Link>;

// cols: [[heading, row => content]]. On phones each row becomes a block, with the headings as labels.
export function Table({ cols, rows, empty = "Nothing here yet.", id = (r) => r.id }) {
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="tw" tabIndex={0}>
      <table>
        <thead><tr>{cols.map(([h], i) => <th key={i} scope="col">{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, n) => <tr key={id(r) ?? n}>{cols.map(([h, cell], i) => <td key={i} data-label={h}>{cell(r)}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

// options: ["A"] or [["value", "Label"]]
export function Field({ label, value, onChange, options, area, hint, full, ...rest }) {
  const id = useId();
  const props = { id, value: value ?? "", onChange: (e) => onChange(e.target.value), "aria-describedby": hint ? `${id}-h` : undefined, ...rest };
  return (
    <div className={`f ${full ? "full" : ""}`}>
      <label htmlFor={id}>{label}</label>
      {options ? (
        <select {...props}>{options.map((o) => { const [v, t] = Array.isArray(o) ? o : [o, o]; return <option key={v} value={v}>{t}</option>; })}</select>
      ) : area ? <textarea {...props} /> : <input {...props} />}
      {hint && <small id={`${id}-h`}>{hint}</small>}
    </div>
  );
}

export const Search = ({ label, value, onChange }) => (
  <input className="search" type="search" aria-label={label} placeholder={label} value={value} onChange={(e) => onChange(e.target.value)} />
);

export const Choice = ({ label, options, value, onChange, tabs }) => (
  <div className={tabs ? "tabs" : "seg"} role="group" aria-label={label}>
    {options.map(([v, t]) => <button key={v} type="button" aria-pressed={v === value} className={v === value ? "on" : ""} onClick={() => onChange(v)}>{t}</button>)}
  </div>
);

export function Modal({ title, onClose, children }) {
  const ref = useRef(null);
  useEffect(() => { ref.current.showModal(); }, []);
  return (
    <dialog ref={ref} className="modal" aria-label={title} onClose={onClose}>
      <h3>{title}</h3>
      {children}
    </dialog>
  );
}

export const Pager = ({ total, limit, offset, onChange }) => total > limit && (
  <div className="row pager">
    <span className="muted">{offset + 1} to {Math.min(offset + limit, total)} of {total}</span><span className="sp" />
    <Btn sm disabled={!offset} onClick={() => onChange(offset - limit)}>Previous</Btn>
    <Btn sm disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Next</Btn>
  </div>
);

// Shows loading and errors, then the content.
export function Loaded({ q, children }) {
  return (
    <>
      {q.error && <ErrorBox error={q.error} />}
      {q.data ? children(q.data) : q.loading && <div className="loading" role="status">Loading…</div>}
    </>
  );
}

const ToastContext = createContext(() => {});
export function ToastProvider({ children }) {
  const [items, setItems] = useState([]);
  const show = useCallback((text, bad) => {
    const id = Math.random();
    setItems((x) => [...x, { id, text, bad }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), bad ? 9000 : 4000);
  }, []);
  return (
    <ToastContext.Provider value={show}>
      {children}
      <div className="toasts" role="status">{items.map((t) => <div key={t.id} className={`toast ${t.bad ? "bad" : ""}`}>{t.text}</div>)}</div>
    </ToastContext.Provider>
  );
}

// const [act, busy] = useAct(); act("name", async () => {...}, "Saved") reports success or failure.
export function useAct() {
  const show = useContext(ToastContext);
  const [busy, setBusy] = useState(null);
  const act = async (name, fn, done) => {
    setBusy(name);
    try {
      const result = await fn();
      if (done) show(typeof done === "function" ? done(result) : done);
      return result ?? true;
    } catch (e) {
      show(e.message, true);
      return undefined;
    } finally {
      setBusy(null);
    }
  };
  return [act, busy];
}

export function useLoad(fn) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const latest = useRef(0);
  const reload = useCallback(async () => {
    const id = ++latest.current;
    setState((s) => ({ ...s, loading: true }));
    let next;
    try {
      next = { data: await fn(), error: null, loading: false };
    } catch (error) {
      next = { data: null, error, loading: false };
    }
    if (id === latest.current) setState(next); // ignore answers to older requests
  }, [fn]);
  useEffect(() => {
    reload();
    return () => { latest.current += 1; };
  }, [reload]);
  return { ...state, reload };
}

// Keeps a failure in one module from taking down the rest of the hub.
export class ModuleBoundary extends React.Component {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (!this.state.failed) return this.props.children;
    return <div className="errbox" role="alert">This screen stopped working. The rest of the hub is still available.</div>;
  }
}
