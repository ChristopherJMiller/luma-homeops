# Forgejo Actions runner for git.realliance.net, host mode (no Docker, no Nix).
#
# Built HERE, by GitHub Actions, because the runner has to exist before the forge
# can build anything (spec "Bootstrap"). Toolchain for the forge CI jobs: Go, ko,
# Node (JS actions), git, and gcc + libc (cgo / go test -race).
#
# Every FROM is tag@sha256. Renovate bumps the FROM lines; the Deployment pin
# (sha-<commit>@sha256) is a second, manual re-pin (CLAUDE.md sharp edge 6).

FROM data.forgejo.org/forgejo/runner:13.3.0@sha256:99467ac759767c1e47088d766dc452d70a64cd737b077e9a374cf97927c2f015 AS runner
FROM golang:1.27.4-trixie@sha256:0265811751813d84b20ece57dc7af6c2f9832595c5e8dc3d138f05aca9f9bf28 AS go
FROM node:24.21.0-trixie-slim@sha256:173f125896c3b47ddf056734c7ea789d04595a6a08769a8f78e0df642781fb66 AS node
FROM ghcr.io/ko-build/ko:v0.19.1@sha256:504badc509e58f193a6b9f5527ae8885f8d61b38187b2d9580e15c34d027a082 AS ko

FROM debian:trixie-20261005-slim@sha256:a29215f6a35e51e22adffa17f89e9d2ef06214e64a2bad10d765c46aea49f11f

# libstdc++6: the Node binary links against it.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates git gcc libc6-dev libstdc++6 \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -u 1000 -m runner

COPY --from=runner /bin/forgejo-runner /usr/local/bin/forgejo-runner
COPY --from=go /usr/local/go /usr/local/go
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=ko /ko-app/ko /usr/local/bin/ko

ENV PATH=/usr/local/go/bin:$PATH
USER 1000:1000
WORKDIR /home/runner
ENTRYPOINT ["forgejo-runner"]
