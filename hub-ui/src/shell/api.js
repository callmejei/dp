// All calls go to the hub's own address; the gateway forwards them to the right backend.
export class ApiError extends Error {
  constructor(status, body) {
    super(body?.detail || `The request failed (${status}).`);
    this.status = status;
    this.code = body?.code;
    this.requestId = body?.request_id;
  }
}

export async function request(method, path, data, extra) {
  const headers = { ...extra };
  if (method !== "GET") headers["X-Hub-Request"] = "1";
  if (data !== undefined) headers["Content-Type"] = "application/json";
  let res;
  try {
    res = await fetch(path, { method, headers, body: data === undefined ? undefined : JSON.stringify(data) });
  } catch {
    throw new ApiError(0, { detail: "The hub could not be reached. Check your connection." });
  }
  const type = res.headers.get("content-type") || "";
  if (res.redirected || type.startsWith("text/html")) {
    throw new ApiError(401, { detail: "Your session has ended. Reload the page to sign in again.", code: "session_ended" });
  }
  const body = type.includes("json") ? await res.json() : null;
  if (!res.ok) throw new ApiError(res.status, body);
  return body;
}

// Each module uses the client for its own backend, for example backend("dps").get("/me").
export const backend = (name) => {
  const base = `/api/${name}/v1`;
  return {
    url: (p) => base + p,
    get: (p) => request("GET", base + p),
    post: (p, d = {}, headers) => request("POST", base + p, d, headers),
    put: (p, d = {}) => request("PUT", base + p, d),
    patch: (p, d = {}) => request("PATCH", base + p, d),
    del: (p) => request("DELETE", base + p),
  };
};
