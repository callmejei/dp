import React, { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Btn, Choice, Empty, I, Loaded } from "../../shell/ui";
import { CLASSIFICATIONS, label, plural } from "./api";
import { cap, placeName } from "./Places";

const MANY = 8;
const classLabel = (x) => (x ? label(x) : "Not classified");
const low = (x) => (x || "").trim().toLowerCase();
const placesOf = (p) => [{ domain: p.domain, subdomain: p.subdomain }, ...p.also_in];
const keyOf = (p) => (p.subdomain ? `${low(p.domain)}/${low(p.subdomain)}` : low(p.domain));
const inPlace = (p, key) => placesOf(p).some((x) => low(x.domain) === key || keyOf(x) === key);

// Domains with their sub-domains, as they are used by the products.
function tree(items) {
  const found = new Map();
  for (const p of items) {
    for (const x of placesOf(p)) {
      const key = low(x.domain);
      if (!found.has(key)) found.set(key, { key, name: x.domain ? cap(x.domain) : "No domain yet", subs: new Map() });
      if (x.subdomain) found.get(key).subs.set(keyOf(x), cap(x.subdomain));
    }
  }
  const byName = (a, b) => (!a.key) - (!b.key) || a.name.localeCompare(b.name);
  return [...found.values()].sort(byName).map((d) => ({ ...d, subs: [...d.subs].map(([key, name]) => ({ key, name })).sort(byName) }));
}

/* Search, filters, order and view for a list of products. The address keeps the filters, so Back and shared links work.
   q: the load state; text and onText: the search, done by the caller; statuses: product => [status]. */
export function Browse({ q, name, text, onText, placeholder, statuses, tile, list }) {
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(false); // the filter panel on a phone
  const keep = `dps.${name}.view`;
  const [view, setView] = useState(() => { try { return localStorage.getItem(keep) === "list" ? "list" : "tiles"; } catch { return "tiles"; } });
  const pick = (v) => { setView(v); try { localStorage.setItem(keep, v); } catch { /* storage is blocked */ } };

  // On a wide screen the filter panel can move away to the left; the choice is remembered, and the filters stay on.
  const keepSide = `dps.${name}.filters`;
  const [away, setAway] = useState(() => { try { return localStorage.getItem(keepSide) === "away"; } catch { return false; } });
  const hide = useRef(null), show = useRef(null), moved = useRef(false);
  const slide = (v) => { moved.current = true; setAway(v); try { localStorage.setItem(keepSide, v ? "away" : "shown"); } catch { /* storage is blocked */ } };
  useEffect(() => { if (moved.current) (away ? show : hide).current?.focus({ preventScroll: true }); }, [away]);

  const items = q.data?.items || [];
  const on = { place: params.getAll("place"), status: params.getAll("status"), class: params.getAll("class"), cross: params.getAll("cross") };
  const put = (changes) => {
    const next = new URLSearchParams(params);
    for (const [k, values] of Object.entries(changes)) { next.delete(k); values.forEach((v) => next.append(k, v)); }
    setParams(next, { replace: true });
  };
  const flip = (k, v) => put({ [k]: on[k].includes(v) ? on[k].filter((x) => x !== v) : [...on[k], v] });
  // A domain stands for all its sub-domains, so choosing one of them replaces the domain, and the other way round.
  const flipPlace = (key) => put({ place: on.place.includes(key) ? on.place.filter((x) => x !== key) : [...on.place.filter((x) => !x.startsWith(`${key}/`) && !key.startsWith(`${x}/`)), key] });

  const tests = {
    place: (p) => !on.place.length || on.place.some((k) => inPlace(p, k)),
    status: (p) => !on.status.length || statuses(p).some((x) => on.status.includes(x)),
    class: (p) => !on.class.length || on.class.includes(p.classification || ""),
    cross: (p) => !on.cross.length || p.cross_domain,
  };
  // The number beside an option is what choosing it would show, given the other filters.
  const others = (group) => items.filter((p) => Object.entries(tests).every(([k, t]) => k === group || t(p)));
  const order = params.get("sort") === "name" ? (a, b) => a.name.localeCompare(b.name) : () => 0; // the server sends the latest first
  const shown = others("").sort(order);
  const places = tree(items);
  const statusList = statuses ? [...new Set(items.flatMap(statuses))] : [];
  const placeLabel = (key) => { const d = places.find((x) => key === x.key || key.startsWith(`${x.key}/`)); const s = d?.subs.find((x) => x.key === key); return d ? (s ? `${d.name} / ${s.name}` : d.name) : key; };
  const chips = [
    ...on.place.map((k) => [placeLabel(k), () => flipPlace(k)]),
    ...on.cross.map((k) => ["Cross-domain only", () => flip("cross", k)]),
    ...on.status.map((k) => [label(k), () => flip("status", k)]),
    ...on.class.map((k) => [classLabel(k), () => flip("class", k)]),
  ];
  const clear = () => { onText(""); put({ place: [], status: [], class: [], cross: [] }); };

  return (
    <div className={`browse ${away ? "away" : ""}`}>
      <div className="browse-top">
        <label className="find"><I n="search" /><input type="search" aria-label={placeholder} placeholder={placeholder} value={text} onChange={(e) => onText(e.target.value)} /></label>
        <button type="button" className="btn open-filters" aria-expanded={open} onClick={() => setOpen(!open)}>Filters{chips.length > 0 && ` (${chips.length})`}</button>
        <label className="order"><span>Sort by</span><select value={params.get("sort") || ""} onChange={(e) => put({ sort: e.target.value ? [e.target.value] : [] })}><option value="">Latest</option><option value="name">Name</option></select></label>
        <Choice label="View" options={[["tiles", "Tiles"], ["list", "List"]]} value={view} onChange={pick} />
      </div>
      <div className="side">
        <aside className={`filters ${open ? "open" : ""}`} aria-label="Filters">
          <div className="side-head"><b>Filters</b><button type="button" className="shrink" ref={hide} onClick={() => slide(true)} aria-label="Hide filters" title="Hide filters"><Chevrons /></button></div>
          <Domains places={places} chosen={on.place} onFlip={flipPlace} count={(key) => others("place").filter((p) => inPlace(p, key)).length}>
            {(items.some((p) => p.cross_domain) || on.cross.length > 0) && <Option name="Cross-domain only" checked={on.cross.length > 0} n={others("cross").filter((p) => p.cross_domain).length} onChange={() => flip("cross", "1")} />}
          </Domains>
          {statusList.length > 0 && <Group title="Status">{statusList.map((x) => <Option key={x} name={label(x)} checked={on.status.includes(x)} n={others("status").filter((p) => statuses(p).includes(x)).length} onChange={() => flip("status", x)} />)}</Group>}
          <Group title="Classification">{[...CLASSIFICATIONS, ""].filter((x) => on.class.includes(x) || items.some((p) => (p.classification || "") === x)).map((x) => <Option key={x} name={classLabel(x)} checked={on.class.includes(x)} n={others("class").filter((p) => (p.classification || "") === x).length} onChange={() => flip("class", x)} />)}</Group>
          <div className="done"><Btn pri onClick={() => setOpen(false)}>Show {plural(shown.length, "product")}</Btn></div>
        </aside>
      </div>
      <section className="found-list" aria-label="Products">
        <div className="chips" role="status">
          {away && q.data && <button type="button" className="btn sm unshrink" ref={show} onClick={() => slide(false)}><Chevrons right />Show filters{chips.length > 0 && ` (${chips.length})`}</button>}
          {q.data && <b>{plural(shown.length, "product")}</b>}
          {chips.map(([t, off]) => <button type="button" className="chip" key={t} onClick={off} aria-label={`Remove the filter ${t}`}>{t}<span aria-hidden="true">×</span></button>)}
          {(chips.length > 0 || text) && <button type="button" className="link" onClick={clear}>Clear all</button>}
        </div>
        <Loaded q={q}>{() => (shown.length === 0 ? <Empty>{chips.length || text ? "No products match these filters." : "No data products yet."}</Empty>
          : view === "tiles" ? <ul className="tiles">{shown.map((p) => <li key={p.id}><div className="where">{placeName(p) || "No domain yet"}{p.also_in.length > 0 && ` and ${p.also_in.length} more`}</div>{tile(p)}</li>)}</ul> : list(shown))}</Loaded>
      </section>
    </div>
  );
}

const Group = ({ title, children }) => React.Children.toArray(children).length > 0 && <fieldset><legend>{title}</legend>{children}</fieldset>;

const Option = ({ name, checked, n, onChange, sub }) => (
  <label className={`opt ${sub ? "subopt" : ""} ${checked ? "on" : ""} ${!n && !checked ? "none" : ""}`}><input type="checkbox" checked={checked} disabled={!n && !checked} onChange={onChange} /><span className="wrap">{name}</span><span className="n">{n}</span></label>
);

const Chevrons = ({ right }) => <svg viewBox="0 0 24 24" aria-hidden="true"><path d={right ? "M6 6l6 6-6 6M13 6l6 6-6 6" : "M18 6l-6 6 6 6M11 6l-6 6 6 6"} /></svg>;

function Domains({ places, chosen, onFlip, count, children }) {
  const [all, setAll] = useState(false);
  const [folded, setFolded] = useState({});
  const active = (d) => chosen.some((k) => k === d.key || k.startsWith(`${d.key}/`));
  const short = places.length <= MANY; // few domains are shown opened, many are shown folded
  const shown = all || short ? places : places.filter((d, i) => i < MANY || active(d));
  return (
    <Group title="Domain">
      {shown.map((d) => {
        const open = folded[d.key] ?? (short || active(d));
        return (
          <div key={d.key || "none"}>
            <div className="dom">
              <Option name={d.name} checked={chosen.includes(d.key)} n={count(d.key)} onChange={() => onFlip(d.key)} />
              {d.subs.length > 0 && <button type="button" className={`fold ${open ? "open" : ""}`} aria-expanded={open} aria-label={`Sub-domains of ${d.name}`} onClick={() => setFolded({ ...folded, [d.key]: !open })}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg></button>}
            </div>
            {open && d.subs.map((s) => <Option sub key={s.key} name={s.name} checked={chosen.includes(s.key)} n={count(s.key)} onChange={() => onFlip(s.key)} />)}
          </div>
        );
      })}
      {shown.length < places.length && <button type="button" className="link" onClick={() => setAll(true)}>Show all {places.length} domains</button>}
      {children}
    </Group>
  );
}
