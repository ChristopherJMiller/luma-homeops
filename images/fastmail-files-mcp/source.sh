# shellcheck shell=sh
# The fastmail-mcp source this image is built from: Chris's fork, branch
# `galaxy` (complement mode: Streamable HTTP, token check, read-only Files
# tools, hidden paths). Pinned to one commit; bump FASTMAIL_MCP_REF to rebuild.
# The Deployment pin in cluster/personal-mcp/fastmail-mcp.yaml is a second,
# manual commit (CLAUDE.md sharp edge 6). Read by
# .github/workflows/fastmail-files-mcp-image.yml.
FASTMAIL_MCP_REPO=ChristopherJMiller/fastmail-mcp
FASTMAIL_MCP_REF=ba449a379a9e402e008b90034e3bb262de90b6c8
