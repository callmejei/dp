import React from "react";
import { useSearchParams } from "react-router-dom";
import { Choice } from "../../shell/ui";
import { Audit, DbtRuns, Operations, Roles, Sources, Workflows } from "./Admin";
import { useCan } from "./api";
import ConnectionCheck from "./ConnectionCheck";

const TABS = [
  ["sources", "Data sources", Sources, "admin"],
  ["dbt-runs", "dbt runs", DbtRuns, "admin"],
  ["roles", "Roles", Roles, "admin"],
  ["workflows", "Approval steps", Workflows, "admin"],
  ["operations", "Jobs and health", Operations, "admin"],
  ["audit", "Audit history", Audit, "audit.read"],
  ["connection", "Connection check", ConnectionCheck, "audit.read"],
];

export default function Settings() {
  const can = useCan();
  const [params, setParams] = useSearchParams();
  const tabs = TABS.filter(([, , , needs]) => can(needs));
  const [id, , View] = tabs.find(([x]) => x === params.get("tab")) || tabs[0];
  return (
    <>
      <Choice tabs label="Settings" options={tabs} value={id} onChange={(tab) => setParams({ tab })} />
      <View key={id} />
    </>
  );
}
