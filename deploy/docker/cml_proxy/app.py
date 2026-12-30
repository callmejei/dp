"""Stands in for the CML sign-in proxy in local Docker. Test use only.

It copies the behaviour the hub depends on:
- each application has its own subdomain
- browsers must sign in; the user name is added as REMOTE-USER
- an API key signs the caller in as the account that owns the key
- a REMOTE-USER value sent by the caller is always replaced
"""

import html
import os
import secrets

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

APPS = {"hub-ui": "http://hub-ui:8090", "dps-api": "http://dps-api:8080"}
USERS = [
    "platform.admin",
    "data.engineer",
    "product.owner",
    "business.steward",
    "consumer",
]
KEY_OWNERS = {os.environ["CML_SIM_API_KEY"]: os.environ["CML_SIM_KEY_OWNER"]}
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "transfer-encoding",
    "te",
    "trailer",
    "upgrade",
    "content-length",
    "content-encoding",
}
COOKIE = "cml_sim_session"

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
client = httpx.AsyncClient(timeout=60, follow_redirects=False, trust_env=False)
sessions: dict[str, str] = {}


@app.get("/_cml/login")
def login_page():
    buttons = "".join(f'<p><button name="user" value="{html.escape(u)}">{html.escape(u)}</button></p>' for u in USERS)
    return HTMLResponse(f'<h1>Simulated CML sign-in</h1><p>Local testing only.</p><form method="post">{buttons}</form>')


@app.post("/_cml/login")
async def login(request: Request):
    user = (await request.body()).decode().removeprefix("user=")
    if user not in USERS:
        return Response("Unknown user", 400)
    token = secrets.token_urlsafe(24)
    sessions[token] = user
    reply = RedirectResponse("/", 303)
    reply.set_cookie(COOKIE, token, httponly=True, samesite="lax")
    return reply


@app.get("/_cml/logout")
def logout(request: Request):
    sessions.pop(request.cookies.get(COOKIE, ""), None)
    return RedirectResponse("/_cml/login", 303)


@app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def forward(path: str, request: Request):
    target = APPS.get(request.headers.get("host", "").split(":")[0].split(".")[0])
    if not target:
        return Response("Unknown application", 404)
    authorization = request.headers.get("authorization", "")
    if authorization:
        user = KEY_OWNERS.get(authorization.removeprefix("Bearer "))
    else:
        user = sessions.get(request.cookies.get(COOKIE, ""))
    if not user:
        return RedirectResponse("/_cml/login", 302)

    drop = HOP_BY_HOP | {"remote-user", "authorization", "cookie"}
    headers = [(k, v) for k, v in request.headers.items() if k not in drop]
    headers.append(("REMOTE-USER", user))
    url = target + request.scope["raw_path"].decode()
    # Not request.url: it is rebuilt from the decoded path, so an encoded "?" would become a query.
    if query := request.scope["query_string"].decode("latin-1"):
        url += f"?{query}"
    try:
        reply = await client.request(request.method, url, headers=headers, content=await request.body())
    except httpx.HTTPError:
        return HTMLResponse("<h1>Application is not running</h1>", 502)
    kept = {k: v for k, v in reply.headers.items() if k not in HOP_BY_HOP}
    return Response(reply.content, reply.status_code, kept)
