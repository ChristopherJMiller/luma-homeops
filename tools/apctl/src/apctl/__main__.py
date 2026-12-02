"""apctl — the Archer AXE75 access point: status and its DHCP server (tools/apctl/README.md)."""
import sys

from apctl.commands import build_parser
from apctl.errors import ApctlError


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except ApctlError as e:
        print(f"apctl: {e}", file=sys.stderr)
        return e.exit_code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
