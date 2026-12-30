import React, { useId } from "react";
import { Btn, Field } from "../../shell/ui";
import { useGet } from "./api";

export const cap = (text) => text.charAt(0).toUpperCase() + text.slice(1);
export const placeName = (p) => [p.domain, p.subdomain].filter(Boolean).map(cap).join(" / ");

// Domain and sub-domain, offering the names that are already in use.
export function Place({ value, onChange, ...rest }) {
  const id = useId();
  const { data } = useGet("/domains");
  const known = data?.items || [];
  const subs = known.find((d) => d.domain.toLowerCase() === value.domain.trim().toLowerCase())?.subdomains || [];
  return (
    <>
      <Field label="Domain" list={`${id}-d`} autoComplete="off" value={value.domain} onChange={(domain) => onChange({ ...value, domain })} {...rest} />
      <Field label="Sub-domain" list={`${id}-s`} autoComplete="off" value={value.subdomain} onChange={(subdomain) => onChange({ ...value, subdomain })} {...rest} />
      <datalist id={`${id}-d`}>{known.map((d) => <option key={d.domain} value={d.domain} />)}</datalist>
      <datalist id={`${id}-s`}>{subs.map((x) => <option key={x} value={x} />)}</datalist>
    </>
  );
}

export function OtherPlaces({ list, onChange, disabled }) {
  const put = (i, p) => onChange(list.map((x, n) => (n === i ? p : x)));
  return (
    <div className="f full">
      <b>Also belongs to</b>
      <small>For a cross-domain product. The marketplace shows it under each of these as well. The main domain decides who edits and approves it.</small>
      {list.map((p, i) => (
        <div className="place" key={i}>
          <Place value={p} onChange={(x) => put(i, x)} disabled={disabled} />
          {!disabled && <Btn onClick={() => onChange(list.filter((_, n) => n !== i))} aria-label={`Remove ${placeName(p) || "this domain"}`}>Remove</Btn>}
        </div>
      ))}
      {!disabled && <div><Btn sm icon="plus" onClick={() => onChange([...list, { domain: "", subdomain: "" }])}>Add another domain</Btn></div>}
    </div>
  );
}
