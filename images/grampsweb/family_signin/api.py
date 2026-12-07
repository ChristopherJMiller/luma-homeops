"""The endpoints behind our login page, under /api/signin/."""

import logging
import re
import secrets
import threading

import redis
from flask import Blueprint, abort, current_app, jsonify, redirect, request, session
from gramps_webapi.api.resources.oidc import (
    SESSION_TREE_KEY,
    _get_oidc_client,
    _store_exchange_code,
)
from gramps_webapi.api.resources.token import get_tokens, get_tree_id_and_permissions
from gramps_webapi.auth import add_user
from gramps_webapi.auth.const import ROLE_DISABLED

from . import mail, policy
from .codes import Codes

logger = logging.getLogger(__name__)
bp = Blueprint("family_signin", __name__, url_prefix="/api/signin")

# Our buttons, named by Dex connector, so people skip Dex's own chooser page.
CONNECTORS = {"google", "microsoft"}
EMAIL = re.compile(r"[^\s@<>,;:\"()\[\]\\]+@[a-z0-9.-]+\.[a-z0-9-]+")


def _codes() -> Codes:
    return current_app.extensions["family_signin"]


def _body() -> dict:
    # Insisting on JSON means another site cannot post here without a CORS
    # preflight, which Gramps does not grant.
    data = request.get_json(silent=True) if request.is_json else None
    if not isinstance(data, dict):
        abort(400)
    return data


def _send_later(to: str, code: str) -> None:
    """Send in the background, so a listed address answers as fast as any other."""
    app = current_app._get_current_object()

    def work():
        try:
            mail.send(app.config, to, code)
        except Exception:  # pylint: disable=broad-except
            app.logger.exception("Could not send a sign-in code")

    threading.Thread(target=work, daemon=True).start()


@bp.post("/code")
def send_code():
    """E-mail a code. The answer never says whether the address is listed."""
    email = policy.normalise(_body().get("email"))
    if len(email) > 254 or not EMAIL.fullmatch(email):
        abort(400)
    codes = _codes()
    if not policy.may_use_code(email):
        return jsonify(id=codes.new_id())
    request_id, code = codes.issue(email)
    if code:
        _send_later(email, code)
    else:
        logger.warning("Not sending a sign-in code: the limit has been reached")
    return jsonify(id=request_id)


@bp.post("/verify")
def verify():
    """Swap a code for a sign-in, finished by Gramps' own /oidc/complete page."""
    data = _body()
    email = _codes().redeem(data.get("id"), data.get("code"))
    # Checked again: the lists may have changed since the code went out.
    if email is None or not policy.may_use_code(email):
        abort(403)
    user = policy.account_for(email)
    if user is None:
        role = policy.new_user_role({"email": email})
        if role == ROLE_DISABLED:
            abort(403)
        try:
            add_user(
                name=email, password=secrets.token_urlsafe(32), email=email, role=role
            )
        except ValueError:
            logger.info("Account was created by a simultaneous request")
        user = policy.account_for(email)
        if user is None:
            abort(403)
    tree_id, permissions = get_tree_id_and_permissions(
        user_id=user.id, username=user.name
    )
    tokens = get_tokens(
        user_id=user.id,
        permissions=permissions,
        tree_id=tree_id,
        include_refresh=True,
        fresh=True,
    )
    return jsonify(next=f"/oidc/complete#code={_store_exchange_code(tokens)}")


@bp.get("/with/<connector>")
def sign_in_with(connector):
    """Start a Google or Microsoft sign-in."""
    if connector not in CONNECTORS:
        abort(404)
    client, _ = _get_oidc_client("custom")
    session[SESSION_TREE_KEY] = None  # single-tree, as upstream's login does
    base = current_app.config["BASE_URL"].rstrip("/")
    return client.authorize_redirect(
        f"{base}/api/oidc/callback/custom", connector_id=connector
    )


def init_app(app) -> None:
    """Attach to a Gramps Web app."""
    app.extensions["family_signin"] = Codes(
        redis.Redis.from_url(
            app.config["SIGNIN_REDIS_URI"], socket_timeout=5, socket_connect_timeout=5
        ),
        app.config["SECRET_KEY"],
    )
    app.register_blueprint(bp)
    app.register_error_handler(
        policy.NotOnFamilyList, lambda _: redirect("/login?signin=not-listed")
    )
