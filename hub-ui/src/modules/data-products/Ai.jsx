import React, { useCallback, useEffect, useRef } from "react";
import { Btn, I, Tags, useAct, useLoad, when } from "../../shell/ui";
import { dps, plural, useCan, useGet } from "./api";

// The AI's work for one product: values for the product itself, and suggestions for its tables.
export function useAi(p, onDone) {
  const state = useGet(`/product-versions/${p.id}/ai`);
  const key = p.content.asset_ids.join(",");
  const tables = useLoad(useCallback(async () => {
    const pages = await Promise.all((key ? key.split(",") : []).map((id) => dps.get(`/suggestions?asset_id=${id}&limit=200`)));
    return pages.flatMap((x) => x.items);
  }, [key]));
  const meaning = state.data?.meaning || { running: 0, total: 0, ahead: 0, errors: [] };
  const running = (state.data?.running || 0) + meaning.running;
  const before = useRef(0);
  const { reload: again } = state;
  useEffect(() => {
    if (before.current > running) { tables.reload(); if (!running) onDone(); }
    before.current = running;
    if (!running) return undefined;
    const t = setTimeout(again, 3000);
    return () => clearTimeout(t);
  }, [running, state.data]);
  return {
    id: p.id, meaning, running: state.data?.running || 0, ahead: state.data?.ahead || 0, total: state.data?.total || 0, errors: state.data?.errors || [], at: state.data?.at, values: state.data?.values || {},
    suggestions: tables.data || [], start: again, reload: tables.reload,
  };
}

// The same words wherever the AI is at work, so that waiting never looks like nothing is happening.
export function Working({ of }) {
  const done = of.total - of.running;
  return (
    <>
      <b>{of.ahead > 0 ? `Waiting for the AI: ${plural(of.ahead, "other request")} first.` : `The AI is working: ${done} of ${of.total} parts done.`}</b>
      <div className="bar"><i style={{ width: `${(100 * done) / of.total}%` }} /></div>
      <div className="muted">You can carry on or leave this page. Suggestions appear as they are ready.</div>
    </>
  );
}

export function AiBar({ ai, action }) {
  const can = useCan();
  const [act, busy] = useAct();
  const ask = async () => { if (await act("ask", () => dps.post(`/product-versions/${ai.id}/ai`))) await ai.start(); };
  return (
    <div className="aibar" role="status">
      <I n="spark" />
      <div className="x">
        {ai.running > 0 ? <Working of={ai} />
          : <><b>{ai.at ? "AI suggestions are shown beside your values." : "Let the AI suggest the missing values."}</b><div className="muted">Nothing changes until you use a suggestion, and you can edit it afterwards.{ai.at && ` Last asked ${when(ai.at)}.`}</div></>}
        {!ai.running && ai.errors.map((e) => <div className="bad-text wrap" key={e}>{e}</div>)}
      </div>
      {!ai.running && action}
      {can("enrichment.run") && !ai.running && <Btn sm pri={!ai.at} busy={busy === "ask"} onClick={ask}>{ai.at ? "Ask again" : "Fill missing values with AI"}</Btn>}
    </div>
  );
}

const same = (a, b) => String(a).trim().toLowerCase() === String(b).trim().toLowerCase();

// Shown under a field when the AI proposes something other than its present value.
export function AiHint({ value, now, show = (x) => x, onUse }) {
  if (!value?.length || same(value, now)) return null;
  return (
    <div className="aihint full">
      <div className="x"><small>{now.length ? "The AI suggests instead" : "The AI suggests"}</small><div className="wrap">{Array.isArray(value) ? <Tags items={value} /> : show(value)}</div></div>
      {onUse && <Btn sm onClick={onUse}>Use this</Btn>}
    </div>
  );
}
