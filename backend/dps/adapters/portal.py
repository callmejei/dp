"""Connection to the bank's existing access request portal.

The office API is not known yet, so this is a sample REST format:
  POST /requests                      -> {"reference": "...", "status": "..."}
  GET  /requests?client_request_id=…  -> {"items": [{"reference": "...", "status": "..."}]}
  GET  /requests/{reference}          -> {"reference": "...", "status": "...", "message": "..."}
Change only this file when the real format is known. The portal decides; the Studio never grants access.
"""

import ssl
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from dps.core.jobs import PermanentError
from dps.core.settings import Settings

# Portal words -> Studio status. Unknown words are refused rather than guessed.
STATUS = {
    "PENDING": "SUBMITTED",
    "APPROVED": "APPROVED",
    "GRANTED": "GRANTED",
    "REJECTED": "REJECTED",
    "CANCELLED": "CANCELLED",
    "EXPIRED": "EXPIRED",
}


class PortalUnavailable(Exception):
    """The outcome is unknown. Look the request up before sending it again."""


@dataclass
class PortalStatus:
    reference: str
    status: str
    message: str = ""


class RestPortal:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        context = ssl.create_default_context()
        if settings.ca_bundle:
            context.load_verify_locations(cafile=settings.ca_bundle)
        self.client = httpx.Client(
            base_url=settings.portal_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.portal_token.get_secret_value()}"},
            timeout=20,
            verify=context,
            trust_env=False,
            transport=transport,
        )

    def _call(self, method: str, path: str, **kw) -> dict | None:
        try:
            reply = self.client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise PortalUnavailable(f"The portal did not answer ({type(exc).__name__}).") from exc
        if reply.status_code == 404 and method == "GET":
            return None
        if reply.status_code in (400, 401, 403, 404, 409, 422):
            raise PermanentError(f"The portal refused the request (status {reply.status_code}).")
        if reply.status_code >= 300:
            raise PortalUnavailable(f"The portal returned status {reply.status_code}.")
        try:
            return reply.json()
        except ValueError as exc:
            raise PortalUnavailable("The portal did not return JSON.") from exc

    def _status(self, body: dict) -> PortalStatus:
        try:
            return PortalStatus(str(body["reference"]), STATUS[body["status"]], str(body.get("message") or ""))
        except KeyError as exc:
            raise PermanentError("The portal answered in an unknown format.") from exc

    def find(self, client_request_id: str) -> PortalStatus | None:
        body = self._call("GET", "/requests", params={"client_request_id": client_request_id})
        items = (body or {}).get("items") or []
        return self._status(items[0]) if items else None

    def submit(self, payload: dict) -> PortalStatus:
        return self._status(self._call("POST", "/requests", json=payload))

    def status(self, reference: str) -> PortalStatus | None:
        body = self._call("GET", f"/requests/{quote(reference, safe='')}")
        return self._status(body) if body else None
