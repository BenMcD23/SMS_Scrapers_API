"""Named logins for a one-off demo session, where a room of NCOs and staff
each click their own name instead of signing in with Google.

The dev sign-in gives everyone who picks "NCO" the same account, so in a room
of fifteen their drafts, holidays and comments would land on top of each other.
Here each person in the demo file gets an account of their own on the seeded,
made-up data.

Off unless scripts/dev_server.py calls ``enable`` with the file it was given
(DEMO_PEOPLE_FILE), and then only while DEV_FAKE_AUTH=1, which core.config
refuses outside ENV=dev. Nothing in the production start-up reaches this.

The file holds real names, some of them under-18s, and this repository is
public: it is never committed, and the names are only given out for the
passcode. docs/demo.md has the format.
"""

import hashlib
import hmac
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.config import GOOGLE_DOMAIN
from core.ranks import is_nco_rank

TOKEN_PREFIX = "demo-token:"
# The demo is on a public address, so the passcode is all that keeps the names
# in. Short enough to read out to a room.
MIN_PASSCODE = 8
Role = Literal["staff", "snco", "nco"]


class DemoPerson(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    first_name: str = Field(min_length=1)
    last_name: str = Field(min_length=1)
    rank: str = Field(min_length=1)
    role: Role
    # Whether they also get the OC's pages.
    oc: bool = False

    @model_validator(mode="after")
    def _rank_suits_role(self):
        # The likeliest slip in a hand-made list: staff given an NCO's login
        # or the other way round. A CWO is an SNCO though not on the NCO team.
        if self.role != "staff" and not (is_nco_rank(self.rank) or self.rank.lower() in ("cwo", "cadet warrant officer")):
            raise ValueError(f"rank {self.rank!r} isn't a cadet NCO rank (Cpl, Sgt, FS, CWO)")
        if self.oc and self.role != "staff":
            raise ValueError("only staff can be the OC")
        return self

    @property
    def id(self) -> str:
        """From the name, not the position, so adding someone to the file
        doesn't hand a signed-in phone somebody else's account."""
        plain = unicodedata.normalize("NFKD", f"{self.first_name} {self.last_name}")
        plain = plain.encode("ascii", "ignore").decode().lower()
        return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")

    @property
    def email(self) -> str:
        # The Workspace's domain because the portal turns others away. Nothing
        # is ever sent: the demo server runs with EMAIL_DISABLED.
        return f"demo.{self.id}@{GOOGLE_DOMAIN}"


class DemoFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passcode: str = Field(min_length=MIN_PASSCODE)
    people: list[DemoPerson] = Field(min_length=1)

    @model_validator(mode="after")
    def _everyone_distinct(self):
        ids = [p.id for p in self.people]
        clashes = sorted({i for i in ids if not i or ids.count(i) > 1})
        if clashes:
            raise ValueError(f"names must be different and use letters: {', '.join(clashes) or '(blank)'}")
        return self


_active: DemoFile | None = None


def load(path: str | Path) -> DemoFile:
    """The demo file, checked. Raises on anything wrong with it: better the
    server won't start than someone finds they aren't listed on the night."""
    return DemoFile.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))


def enable(file: DemoFile | None) -> None:
    global _active
    _active = file


def _current() -> DemoFile | None:
    return _active if os.environ.get("DEV_FAKE_AUTH") == "1" else None


def enabled() -> bool:
    return _current() is not None


def passcode_ok(passcode: str) -> bool:
    file = _current()
    # As bytes: compare_digest refuses non-ASCII text.
    return file is not None and hmac.compare_digest(passcode.strip().encode(), file.passcode.encode())


def people() -> list[DemoPerson]:
    file = _current()
    return list(file.people) if file else []


def _token(file: DemoFile, person: DemoPerson) -> str:
    # Signed with the passcode, so knowing a name isn't enough to be them, and
    # sign-ins survive a restart.
    signature = hmac.new(file.passcode.encode(), person.id.encode(), hashlib.sha256).hexdigest()
    return f"{TOKEN_PREFIX}{person.id}:{signature}"


def token_for(person_id: str) -> str | None:
    file = _current()
    person = next((p for p in people() if p.id == person_id), None)
    return _token(file, person) if file and person else None


def identity(token: str) -> dict | None:
    """What Google would have said about this token's holder, or None if it
    isn't a sign-in this demo gave out."""
    file = _current()
    if not file:
        return None
    for person in file.people:
        if hmac.compare_digest(token.encode(), _token(file, person).encode()):
            return {
                "email": person.email, "email_verified": True, "hd": GOOGLE_DOMAIN,
                "sub": f"demo-{person.id}", "given_name": person.first_name, "family_name": person.last_name,
            }
    return None


def groups() -> dict[str, set[str]]:
    """The Google Groups the roles come from, as the demo has them."""
    members: dict[str, set[str]] = {"staff": set(), "snco": set(), "nco": set()}
    for person in people():
        members[person.role].add(person.email)
    return members
