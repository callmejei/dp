import React, { useCallback, useEffect, useState } from "react";
import { backend } from "../../shell/api";
import { useModuleUser } from "../../shell/session";
import { Pill, useLoad } from "../../shell/ui";

export const dps = backend("dps");
export const useGet = (path) => useLoad(useCallback(() => dps.get(path), [path]));
export const useCan = () => {
  const user = useModuleUser();
  return (permission) => Boolean(user?.permissions.includes(permission));
};
export const at = (path) => `/data-products/${path}`;

// Waits until typing stops before searching.
export function useSlow(value) {
  const [slow, setSlow] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setSlow(value), 300);
    return () => clearTimeout(t);
  }, [value]);
  return slow;
}

export const query = (values) => {
  const q = new URLSearchParams(Object.entries(values).filter(([, v]) => v !== "" && v != null && v !== 0));
  return q.size ? `?${q}` : "";
};

export async function waitForJobs(ids) {
  const failed = [], results = [];
  for (const id of ids) {
    for (;;) {
      const job = await dps.get(`/jobs/${id}`);
      if (job.status === "DONE") { results.push(job.result); break; }
      if (job.status === "FAILED") { failed.push(job.error); break; }
      await new Promise((r) => setTimeout(r, 1500));
    }
  }
  if (failed.length) throw new Error(failed[0]);
  return results;
}

export const CLASSIFICATIONS = ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"];
export const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const LABELS = {
  DISCOVERED: ["Found", ""], REGISTERED: ["Registered", "good"], MISSING: ["Missing from source", "bad"], RETIRED: ["Retired", ""],
  DRAFT: ["Draft", ""], IN_REVIEW: ["In review", "warn"], CHANGES_REQUESTED: ["Changes requested", "warn"],
  APPROVED: ["Approved", "good"], PUBLISHED: ["Published", "good"], DEPRECATED: ["Being withdrawn", "warn"], SUPERSEDED: ["Replaced", ""],
  PROPOSED: ["Proposed", "warn"], REPLACED: ["Replaced", ""], REJECTED: ["Rejected", "bad"],
  BREAKING: ["Breaking", "bad"], POTENTIAL: ["Possibly breaking", "warn"], NON_BREAKING: ["Safe", "good"],
  HIGH: ["Strong evidence", "good"], MEDIUM: ["Some evidence", ""], LOW: ["Weak evidence", "warn"],
  SUBMITTING: ["Sending", "warn"], SUBMITTED: ["With the portal", "warn"], GRANTED: ["Granted", "good"], FAILED: ["Failed", "bad"],
  CANCELLED: ["Cancelled", ""], EXPIRED: ["Expired", ""], MANUAL: ["Use the portal", "warn"],
  QUEUED: ["Waiting", ""], RUNNING: ["Running", "warn"], DONE: ["Done", "good"], PARTIAL: ["Partly done", "warn"],
  OPEN: ["Open", "warn"], WITHDRAWN: ["Withdrawn", ""],
  PUBLIC: ["Public", "good"], INTERNAL: ["Internal", ""], CONFIDENTIAL: ["Confidential", "warn"], RESTRICTED: ["Restricted", "bad"],
};
export const label = (s) => LABELS[s]?.[0] || s;
export const CLASS_OPTIONS = CLASSIFICATIONS.map((c) => [c, label(c)]);
export const Status = ({ s }) => {
  if (!s) return null;
  const [text, tone] = LABELS[s.toUpperCase()] || [s, ""];
  return <Pill tone={tone}>{text}</Pill>;
};
