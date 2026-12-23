"""DB session dependency and user lookup helpers."""

from fastapi import Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.security import require_user
from database.database import SessionLocal
from database.models import Cadet, User


def escape_like(text: str) -> str:
    """Escape LIKE wildcards so user input matches literally — pair with
    ``.ilike(pattern, escape="\\")``. Without it a search for "%" or "_"
    matches every row, and a name lookup can land on the wrong cadet."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_or_create_user(db: Session, idinfo: dict) -> User:
    """Fetch the User row for a verified token, creating it on first sight."""
    google_id = idinfo["sub"]
    first_name = idinfo.get("given_name")
    last_name = idinfo.get("family_name")

    user = db.query(User).filter(User.google_id == google_id).first()
    if not user:
        user = User(google_id=google_id, email=idinfo["email"], first_name=first_name, last_name=last_name)
        db.add(user)
        try:
            db.commit()
        except IntegrityError:
            # Someone's first page makes several requests at once and another
            # one of them got here first: use the row it made.
            db.rollback()
            return db.query(User).filter(User.google_id == google_id).one()
        db.refresh(user)
    else:
        changed = False
        # The Workspace address can be renamed (promotion, marriage); emails
        # about their own plans and appraisals go to the one stored here.
        if user.email != idinfo["email"]:
            user.email = idinfo["email"]
            changed = True
        if first_name is not None and user.first_name != first_name:
            user.first_name = first_name
            changed = True
        if last_name is not None and user.last_name != last_name:
            user.last_name = last_name
            changed = True
        # Called on most requests: only pay for a commit when something changed.
        if changed:
            db.commit()
    return user


def get_current_user(
    idinfo: dict = Depends(require_user),
    db: Session = Depends(get_db),
) -> User:
    return get_or_create_user(db, idinfo)


def get_current_cadet(
    idinfo: dict = Depends(require_user),
    db: Session = Depends(get_db),
) -> Cadet:
    """Resolve a token to a Cadet by email — used by the cadet portal."""
    email = idinfo.get("email", "")
    cadet = db.query(Cadet).filter(func.lower(Cadet.email) == email.lower()).first()
    if not cadet:
        raise HTTPException(
            status_code=404,
            detail="You are not registered in the system. Please speak to a member of staff.",
        )
    return cadet
