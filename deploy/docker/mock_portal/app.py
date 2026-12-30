"""Stand-in for the bank's access portal. For local tests only.

Modes: ok, save_then_timeout (saves the request but answers too late), down.
"""

import asyncio
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException

app = FastAPI()
requests: dict[str, dict] = {}
state = {"mode": "ok", "posts": 0}


def token(authorization: Annotated[str, Header()] = ""):
    if authorization != "Bearer local-test-only":
        raise HTTPException(401)
    if state["mode"] == "down":
        raise HTTPException(503)


@app.post("/requests", dependencies=[Depends(token)], status_code=201)
async def create(body: dict):
    state["posts"] += 1
    reference = f"REQ-{len(requests) + 1:05d}"
    requests[reference] = {"reference": reference, "status": "PENDING", "message": "", "request": body}
    if state["mode"] == "save_then_timeout":
        await asyncio.sleep(40)
    return requests[reference]


@app.get("/requests", dependencies=[Depends(token)])
def find(client_request_id: str):
    return {"items": [r for r in requests.values() if r["request"]["client_request_id"] == client_request_id]}


@app.get("/requests/{reference}", dependencies=[Depends(token)])
def read(reference: str):
    if reference not in requests:
        raise HTTPException(404)
    return requests[reference]


@app.post("/_test/mode/{mode}")
def set_mode(mode: Literal["ok", "save_then_timeout", "down"]):
    state["mode"] = mode
    return state


@app.post("/_test/{reference}/{status}")
def decide(reference: str, status: str, message: str = ""):
    requests[reference] |= {"status": status, "message": message}
    return requests[reference]


@app.get("/_test/all")
def everything():
    return {**state, "requests": list(requests.values())}
