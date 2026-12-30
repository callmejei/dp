import React from "react";
import { backend } from "../../shell/api";
import { useSession } from "../../shell/session";
import { Btn, ErrorBox, Head, KeyValues, Panel, Pill, useLoad } from "../../shell/ui";

const dps = backend("dps");
const check = () => dps.get("/connection-check");

export default function ConnectionCheck() {
  const session = useSession();
  const { data, error, loading, reload } = useLoad(check);
  const same = data && data.user === session.username;
  const status = loading ? <Pill>Checking</Pill>
    : same ? <Pill tone="good">Connected</Pill>
    : <Pill tone="bad">{error ? "Not connected" : "Wrong user"}</Pill>;
  return (
    <>
      <Head title="Connection check"
        desc="Confirms that the hub can reach the data product service, and that the service knows who you are.">
        <Btn icon="refresh" busy={loading} onClick={reload}>Check again</Btn>
      </Head>
      <div className="stack">
        {error && <ErrorBox error={error} />}
        <Panel h="Path" right={status}>
          <div className="path">
            <div className="stop"><b>Browser</b><small>{session.username}</small></div>
            <span aria-hidden="true">→</span>
            <div className="stop"><b>hub-ui</b><small>version {session.version}</small></div>
            <span aria-hidden="true">→</span>
            <div className="stop"><b>dps-api</b><small>{data ? `version ${data.version}` : "no answer yet"}</small></div>
          </div>
        </Panel>
        <Panel h="What the data product service sees">
          <KeyValues items={[
            ["You are", data?.user],
            ["Called by", data && <>{data.caller} <span className="muted">(the hub's own account)</span></>],
          ]} />
        </Panel>
      </div>
    </>
  );
}
