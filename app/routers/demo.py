"""Signing in to the demo by clicking a name (core/demo.py). Only
scripts/dev_server.py mounts this, so these routes don't exist in production."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core import demo
from core.ratelimit import limiter

router = APIRouter(prefix="/demo", tags=["demo"])

# One bucket for everybody: the sites call this from their servers, so callers
# can't be told apart. Room for the whole squadron signing in at once, and far
# too slow to guess a passcode.
_LIMIT = "120/minute"


class PasscodeBody(BaseModel):
    passcode: str


class SignInBody(PasscodeBody):
    person_id: str


def _check(passcode: str) -> None:
    if not demo.enabled():
        raise HTTPException(status_code=404, detail="No demo is running")
    if not demo.passcode_ok(passcode):
        raise HTTPException(status_code=403, detail="That passcode isn't right")


@router.get("")
def demo_status() -> dict:
    """{enabled}. How the sites know to show names and the demo banner."""
    return {"enabled": demo.enabled()}


@router.post("/people")
@limiter.limit(_LIMIT, key_func=lambda request: "demo-passcode")
def list_people(request: Request, body: PasscodeBody) -> list[dict]:
    """Everyone who can sign in, in the file's order. Needs the passcode, as
    these are real people's names."""
    _check(body.passcode)
    return [{"id": p.id, "name": f"{p.first_name} {p.last_name}", "rank": p.rank, "role": p.role}
            for p in demo.people()]


@router.post("/sign-in")
@limiter.limit(_LIMIT, key_func=lambda request: "demo-passcode")
def sign_in(request: Request, body: SignInBody) -> dict:
    """The token that makes the caller this person, for the site to keep in the
    session where Google's would go."""
    _check(body.passcode)
    token = demo.token_for(body.person_id)
    if not token:
        raise HTTPException(status_code=404, detail="Nobody by that name in the demo")
    person = next(p for p in demo.people() if p.id == body.person_id)
    return {"token": token, "email": person.email, "name": f"{person.first_name} {person.last_name}"}
