# Gramps Web, plus family sign-in. Not a fork: upstream's image with a small
# add-on, one patch of our own and one backport. docs/gramps.md, "Signing in".
#
#   family_signin/            Python add-on: e-mailed sign-in codes, and the family
#                             lists that decide who may sign in and as what
#   signin/                   our login page (appended to the frontend's config.js)
#   oidc-new-user-role.patch  makes Google/Microsoft sign-ins obey those lists
#
# Why the lists live in here: Dex authenticates anybody with a Google or Microsoft
# account, and there is no oauth2-proxy in front of this host. Until 2026-12 there
# was, which meant signing in twice, every week.
#
# The base is pinned by digest and Renovate bumps it. On EVERY base bump:
#   1. check the new image's GRAMPS_VERSION env (60 today) — desktop Gramps Web
#      Sync breaks unless the server and the laptop agree on Gramps MAJOR.MINOR;
#   2. compare upstream's CMD with ours below;
#   3. merge, let this workflow publish sha-<short>, THEN pin that tag in
#      cluster/gramps/grampsweb.yaml. Argo keeps running the old image until
#      that second commit lands, which is the safe direction to fail.
#
# The patch is applied to the installed package rather than built from source:
# upstream's own build is what produces the frontend bundle, the Gramps addons
# and the venv, and none of that should be reproduced here to change a few lines.
FROM ghcr.io/gramps-project/grampsweb:latest@sha256:bf672745c0428ec37f398f51a89e07a0dabe4f2abc1038fd0952e358ae0228a3

# negative-role-permissions.patch is a BACKPORT, not ours: upstream fixed the
# 500 itself (#998, 2026-09-22) but has not rebuilt the image since, so the fix
# is in their git and not in the digest above. Delete that file on the base bump
# that carries it — the build will fail first, which is the intended reminder.
COPY oidc-new-user-role.patch negative-role-permissions.patch /tmp/
COPY family_signin /tmp/family_signin
COPY signin/config.js signin/family-signin.js /tmp/signin/
COPY signin/fonts /app/static/signin/fonts

# --fuzz=0: a base bump that rewrites either of these functions must FAIL the
# build rather than apply a hunk somewhere approximate. The import checks
# afterwards prove that the result is still loadable Python, since `patch` is
# happy to produce a file that no longer parses, and that the frontend still has
# the two things our login page hooks into.
RUN set -eux; \
    pkgdir="$(ls -d /venv/lib/python3.*/site-packages)"; \
    mv /tmp/family_signin "$pkgdir/"; \
    patch -p1 --fuzz=0 -d "$pkgdir" < /tmp/negative-role-permissions.patch; \
    patch -p1 --fuzz=0 -d "$pkgdir" < /tmp/oidc-new-user-role.patch; \
    cat /tmp/signin/config.js /tmp/signin/family-signin.js > /app/static/config.js; \
    rm -r /tmp/signin /tmp/negative-role-permissions.patch /tmp/oidc-new-user-role.patch; \
    grep -qE '^import ?"\./config\.js"' /app/static/*.js; \
    grep -q 'customElements.define("grampsjs-login"' /app/static/*.js; \
    python3 -c "import family_signin.api"; \
    python3 -c "from gramps_webapi.auth.oidc import _new_user_role, require_listed, adopt_account"; \
    python3 -c "from gramps_webapi.auth.const import PERMISSIONS, ROLE_DISABLED, ROLE_UNCONFIRMED; \
                assert PERMISSIONS[ROLE_DISABLED] == set(); \
                assert PERMISSIONS[ROLE_UNCONFIRMED] == set()"; \
    grep -q "require_listed(userinfo)" "$pkgdir/gramps_webapi/auth/oidc.py"

# Upstream's CMD with our module in place of gramps_webapi.wsgi.
CMD ["/bin/sh", "-c", "gunicorn -w ${GUNICORN_NUM_WORKERS:-8} -b 0.0.0.0:5000 family_signin.wsgi:app --timeout ${GUNICORN_TIMEOUT:-120} --limit-request-line 8190"]
