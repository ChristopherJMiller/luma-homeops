"""Behavioural test for family sign-in, run against the built image.

This code decides who gets into the family tree without a human in the loop, and
nothing in front of it filters anybody, so what matters is not that it imports but
that it fails CLOSED: every case below that is not "a listed, verified address and
a sane role" must come back ROLE_DISABLED, and ROLE_DISABLED must not sign in.

Run: docker run --rm --entrypoint /venv/bin/python3 <image> /tmp/smoke_test.py
"""

import sys
from pathlib import Path

from flask import Flask

from gramps_webapi.auth.const import (
    ROLE_ADMIN,
    ROLE_DISABLED,
    ROLE_EDITOR,
    ROLE_MEMBER,
    ROLE_OWNER,
)
from gramps_webapi.auth.oidc import _new_user_role

LIST = Path("/tmp/allowlist")
LIST.write_text("# a comment line\n\nLISTED@Example.COM\nother@example.com\n")

GRANTING = {
    "OIDC_NEW_USER_ROLE": ROLE_EDITOR,
    "OIDC_NEW_USER_ROLE_EMAILS_FILE": str(LIST),
}
LISTED = {"email": "listed@example.com"}

VIEWERS = Path("/tmp/viewers")
VIEWERS.write_text("# a comment line\nAunt@Example.com\nother@example.com\n")
BOTH = {**GRANTING, "SIGNIN_VIEWER_EMAILS_FILE": str(VIEWERS)}

CASES = [
    ("a listed address gets the role", GRANTING, LISTED, ROLE_EDITOR),
    ("case and surrounding space do not matter", GRANTING,
     {"email": "  LiStEd@Example.com  "}, ROLE_EDITOR),
    ("an explicitly verified address still passes", GRANTING,
     {"email": "listed@example.com", "email_verified": True}, ROLE_EDITOR),
    ("a role given as a string (which is how env vars arrive) works",
     {**GRANTING, "OIDC_NEW_USER_ROLE": "3"}, LISTED, ROLE_EDITOR),

    ("an unlisted address stays disabled", GRANTING,
     {"email": "stranger@example.com"}, ROLE_DISABLED),
    ("no email claim stays disabled", GRANTING, {}, ROLE_DISABLED),
    ("an address the provider calls unverified stays disabled", GRANTING,
     {"email": "listed@example.com", "email_verified": False}, ROLE_DISABLED),
    ("a comment line is not an address", GRANTING,
     {"email": "# a comment line"}, ROLE_DISABLED),
    ("a missing allowlist file fails closed",
     {**GRANTING, "OIDC_NEW_USER_ROLE_EMAILS_FILE": "/tmp/does-not-exist"},
     LISTED, ROLE_DISABLED),
    ("a directory where the file should be fails closed",
     {**GRANTING, "OIDC_NEW_USER_ROLE_EMAILS_FILE": "/tmp"},
     LISTED, ROLE_DISABLED),
    ("no allowlist configured fails closed",
     {**GRANTING, "OIDC_NEW_USER_ROLE_EMAILS_FILE": None}, LISTED, ROLE_DISABLED),
    ("a role above editor is refused",
     {**GRANTING, "OIDC_NEW_USER_ROLE": ROLE_ADMIN}, LISTED, ROLE_DISABLED),
    ("a role below guest is refused",
     {**GRANTING, "OIDC_NEW_USER_ROLE": -2}, LISTED, ROLE_DISABLED),
    ("a non-numeric role fails closed",
     {**GRANTING, "OIDC_NEW_USER_ROLE": "editor"}, LISTED, ROLE_DISABLED),
    ("unconfigured is upstream behaviour", {}, LISTED, ROLE_DISABLED),

    ("a viewer is a member", BOTH, {"email": "aunt@example.com"}, ROLE_MEMBER),
    ("someone on both lists is an editor", BOTH,
     {"email": "other@example.com"}, ROLE_EDITOR),
    ("a stranger is on neither list", BOTH,
     {"email": "stranger@example.com"}, ROLE_DISABLED),
    ("an unverified viewer stays disabled", BOTH,
     {"email": "aunt@example.com", "email_verified": False}, ROLE_DISABLED),
    ("a missing viewer list fails closed",
     {**BOTH, "SIGNIN_VIEWER_EMAILS_FILE": "/tmp/does-not-exist"},
     {"email": "aunt@example.com"}, ROLE_DISABLED),
]

app = Flask(__name__)
failures = 0

# negative-role-permissions.patch: without it get_permissions() raises KeyError
# for a disabled account and the callback 500s instead of rendering the review
# page, which is what anyone NOT auto-promoted above would see.
from gramps_webapi.auth.const import PERMISSIONS, ROLE_UNCONFIRMED  # noqa: E402

for role, name in ((ROLE_DISABLED, "disabled"), (ROLE_UNCONFIRMED, "unconfirmed")):
    ok = PERMISSIONS.get(role) == set()
    failures += not ok
    print(f"{'ok  ' if ok else 'FAIL'}  a {name} role resolves to no permissions "
          f"rather than raising: {PERMISSIONS.get(role, 'MISSING KEY')!r}")

for description, config, userinfo, expected in CASES:
    app.config.update(
        {
            "OIDC_NEW_USER_ROLE": ROLE_DISABLED,
            "OIDC_NEW_USER_ROLE_EMAILS_FILE": None,
            "SIGNIN_VIEWER_EMAILS_FILE": None,
        }
    )
    app.config.update(config)
    with app.app_context():
        got = _new_user_role(userinfo)
    ok = got == expected
    failures += not ok
    print(f"{'ok  ' if ok else 'FAIL'}  {description}: expected {expected}, got {got}")

checks = len(CASES) + 2


def check(description, ok):
    global checks, failures
    checks += 1
    failures += not ok
    print(f"{'ok  ' if ok else 'FAIL'}  {description}")


# ---------------------------------------------------------------- real accounts
from family_signin import policy  # noqa: E402
from family_signin.codes import PER_HOUR, TRIES, Codes  # noqa: E402
from gramps_webapi.auth import User, add_user, get_guid, user_db  # noqa: E402
from gramps_webapi.auth.oidc import create_or_update_oidc_user  # noqa: E402

app = Flask(__name__)
app.config.update(
    BOTH,
    SQLALCHEMY_DATABASE_URI="sqlite://",
    TREE="test",
    TREE_ID="test",
    OIDC_ENABLED=True,
    OIDC_ISSUER="https://dex.example.com",
    OIDC_CLIENT_ID="x",
    OIDC_CLIENT_SECRET="x",
    OIDC_USERNAME_CLAIM="email",
)
user_db.init_app(app)
with app.app_context():
    user_db.create_all()

    def sign_in(sub, email):
        """Sign in as Dex would; None if refused."""
        try:
            return create_or_update_oidc_user(
                {"sub": sub, "email": email}, None, "custom"
            )
        except policy.NotOnFamilyList:
            return None

    def users():
        return user_db.session.query(User).count()

    check("a stranger's sign-in is refused and makes no account",
          sign_in("s", "stranger@example.com") is None and users() == 0)
    aunt = sign_in("google-aunt", "aunt@example.com")
    check("a viewer's sign-in makes a member",
          aunt is not None and policy.account_for("AUNT@example.com").role == ROLE_MEMBER)
    check("another button joins the same account",
          sign_in("microsoft-aunt", "aunt@example.com") == aunt and users() == 1)
    check("a member may use a code", policy.may_use_code("aunt@example.com"))
    check("a listed address with no account may use a code",
          policy.may_use_code("other@example.com"))
    check("a stranger may not use a code",
          not policy.may_use_code("stranger@example.com"))

    VIEWERS.write_text("other@example.com\n")
    check("off the list: an existing account is refused too",
          sign_in("google-aunt", "aunt@example.com") is None
          and not policy.may_use_code("aunt@example.com"))
    VIEWERS.write_text("aunt@example.com\nother@example.com\n")

    for role, title in ((ROLE_OWNER, "owner"), (ROLE_ADMIN, "admin")):
        add_user(name=title, password="x", email="listed@example.com", role=role)
        check(f"an {title} account never gets a code",
              not policy.may_use_code("listed@example.com"))
        check(f"an {title} account is never joined by address",
              sign_in(f"new-{title}", "listed@example.com") != get_guid(title))
        user_db.session.query(User).filter(User.name != "aunt@example.com").delete()
        user_db.session.commit()

    user = policy.account_for("aunt@example.com")
    user.role = ROLE_DISABLED
    user_db.session.commit()
    check("a switched-off account gets no code and cannot be sidestepped",
          not policy.may_use_code("aunt@example.com")
          and sign_in("third-button", "aunt@example.com") is None)


# ------------------------------------------------------------------------ codes
class Store:
    """As much of a redis client as Codes uses."""

    def __init__(self):
        self.data = {}

    def set(self, name, value, ex, nx=False):
        if not (nx and name in self.data):
            self.data[name] = value

    def incr(self, name):
        self.data[name] += 1
        return self.data[name]

    def get(self, name):
        return self.data.get(name)

    def delete(self, name):
        return int(self.data.pop(name, None) is not None)

    def pipeline(self, transaction):
        store, results = self, []

        class Pipe:
            def set(self, *a, **k):
                results.append(store.set(*a, **k))

            def incr(self, name):
                results.append(store.incr(name))

            def execute(self):
                return results

        return Pipe()


def wrong(code):
    return f"{(int(code) + 1) % 1_000_000:06d}"


codes = Codes(Store(), "key")
rid, code = codes.issue("a@example.com")
check("the right code gives the address", codes.redeem(rid, code) == "a@example.com")
check("a code works once", codes.redeem(rid, code) is None)
rid, code = codes.issue("a@example.com")
check("a code needs its own request id", codes.redeem(Codes.new_id(), code) is None)
for _ in range(TRIES):
    codes.redeem(rid, wrong(code))
check("too many wrong tries kill the code", codes.redeem(rid, code) is None)
check("junk is refused",
      all(codes.redeem(a, b) is None for a, b in
          ((None, None), (1, 2), ("x", "123456"), (rid, "12345"), (rid, "１２３４５６"))))
sent = [codes.issue("b@example.com")[1] for _ in range(PER_HOUR + 1)]
check("an address runs out of codes", all(sent[:-1]) and sent[-1] is None)

print(f"\n{checks - failures}/{checks} passed")
sys.exit(1 if failures else 0)
