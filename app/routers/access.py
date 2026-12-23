"""What the caller may do, for the SMS site to ask at sign-in.

The site used to work roles out itself, which meant a second copy of the group
names and the Workspace service account's private key on its host. The API sends
mail and keeps backups with the same account, so its key now lives only here.
"""

from fastapi import APIRouter, Depends

from core.security import get_role_or_503, is_oc, require_user

router = APIRouter(tags=["access"])


@router.get("/access/me")
def my_access(idinfo: dict = Depends(require_user)) -> dict:
    """{role, is_oc}. Any signed-in user may ask; role is null for someone in
    none of the groups (a cadet), and a 503 when the groups can't be read, so
    the site can tell "no access" from "couldn't check"."""
    email = idinfo["email"]
    return {"role": get_role_or_503(email), "is_oc": is_oc(email)}
