"""Who may sign in, and as what.

Two lists of e-mail addresses, mounted from Secrets and read on every sign-in:

  editors  OIDC_NEW_USER_ROLE_EMAILS_FILE  new accounts get OIDC_NEW_USER_ROLE
  viewers  SIGNIN_VIEWER_EMAILS_FILE       new accounts are members: they see
                                           everything and change nothing

An address on neither list cannot sign in at all, by any button. Dex brokers
Google and Microsoft and will authenticate anybody, so this is the authorization
layer: there is no oauth2-proxy in front of it. Every doubtful case is a refusal.
"""

import logging

from flask import current_app
from gramps_webapi.auth.const import (
    ROLE_DISABLED,
    ROLE_EDITOR,
    ROLE_GUEST,
    ROLE_MEMBER,
)

logger = logging.getLogger(__name__)


class NotOnFamilyList(Exception):
    """This person may not sign in.

    Deliberately not a ValueError: the OIDC callback turns those into a bare 400,
    and this one has to reach our error handler, which shows the login page.
    """


def normalise(email) -> str:
    """Return the address in the one form everything here compares."""
    return email.strip().lower() if isinstance(email, str) else ""


def _addresses(config_key: str) -> set[str]:
    path = current_app.config.get(config_key)
    if not path:
        return set()
    try:
        with open(path, encoding="utf-8") as lines:
            return {
                normalise(line)
                for line in lines
                if line.strip() and not line.lstrip().startswith("#")
            }
    except (OSError, UnicodeDecodeError) as exc:
        logger.error("Cannot read %s (%s); treating it as empty", config_key, exc)
        return set()


def _editor_role() -> int:
    configured = current_app.config.get("OIDC_NEW_USER_ROLE", ROLE_DISABLED)
    try:
        role = int(configured)
    except (TypeError, ValueError):
        logger.error("OIDC_NEW_USER_ROLE is %r, which is not an integer", configured)
        return ROLE_DISABLED
    # Owner and admin manage other people's accounts; a list of addresses must
    # never be able to hand that out.
    if not ROLE_GUEST <= role <= ROLE_EDITOR:
        if role != ROLE_DISABLED:
            logger.error("OIDC_NEW_USER_ROLE is %s; only guest..editor allowed", role)
        return ROLE_DISABLED
    return role


def new_user_role(userinfo: dict) -> int:
    """Return the role for a new account, or ROLE_DISABLED if not listed."""
    email = normalise(userinfo.get("email"))
    # Absent is fine (not every connector sends it); present-and-false is not.
    if not email or userinfo.get("email_verified") is False:
        return ROLE_DISABLED
    editor_role = _editor_role()
    if editor_role != ROLE_DISABLED and email in _addresses(
        "OIDC_NEW_USER_ROLE_EMAILS_FILE"
    ):
        return editor_role
    # Not guest, which cannot see private records: the living are marked private,
    # so a guest finds their own family missing from the tree.
    if email in _addresses("SIGNIN_VIEWER_EMAILS_FILE"):
        return ROLE_MEMBER
    return ROLE_DISABLED


def require_listed(userinfo: dict) -> None:
    """Refuse a sign-in by anyone who is on neither list."""
    if new_user_role(userinfo) == ROLE_DISABLED:
        logger.info("Refused a sign-in: the address is not on the family list")
        raise NotOnFamilyList


def account_for(email: str):
    """Return the one account belonging to an address, or None.

    The username is the address for every account a person signs in to, so an
    exact username wins over the e-mail column; two candidates are no answer.
    """
    from gramps_webapi.auth import User, user_db
    from sqlalchemy import func, or_

    email = normalise(email)
    if not email:
        return None
    users = (
        user_db.session.query(User)
        .filter(or_(func.lower(User.name) == email, func.lower(User.email) == email))
        .all()
    )
    named = [user for user in users if user.name.lower() == email]
    candidates = named or users
    return candidates[0] if len(candidates) == 1 else None


def may_use_code(email: str) -> bool:
    """Whether an e-mailed code may sign this address in.

    Never for an owner or admin account: reading one inbox should not be enough
    to manage everybody else's. They use Google or Microsoft.
    """
    if new_user_role({"email": email}) == ROLE_DISABLED:
        return False
    account = account_for(email)
    return account is None or ROLE_GUEST <= account.role <= ROLE_EDITOR


def adopt_account(userinfo: dict) -> str | None:
    """Return the account a new Google/Microsoft identity should join, if any.

    Gramps keys an identity on Dex's `sub`, which encodes the connector, so one
    relative using two buttons used to become two accounts. Joining by address is
    sound here because require_listed() has already accepted that address; owner
    and admin accounts are still left out. A switched-off account stays off
    rather than being sidestepped by pressing the other button.
    """
    account = account_for(userinfo.get("email"))
    if account is None or account.role > ROLE_EDITOR:
        return None
    if account.role < ROLE_GUEST:
        logger.info("Refused a sign-in: the account is disabled")
        raise NotOnFamilyList
    return account.id
