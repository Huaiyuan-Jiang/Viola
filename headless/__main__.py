"""python -m headless: see headless/cli.py and docs/headless.md. `mcp`, `mcp-entry` and `agent-host` (other AI programs driving the
software, headless/mcp.py) are taken before the usual command line: an MCP server starts with nothing but the protocol on stdout."""
import sys

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] in ('mcp', 'mcp-entry', 'agent-host'):
        from .mcp import command
        sys.exit(command(sys.argv[1:]))
    from .cli import main
    sys.exit(main())
