"""
Main entry point for TestZeus FastMCP Server.

The server talks JSON-RPC over stdout, so every message here goes to stderr.
"""

import sys


def main() -> None:
    """Main entry point for the TestZeus FastMCP Server."""
    from testzeus_mcp_server.observability import sentry as telemetry

    try:
        telemetry.init()
        from testzeus_mcp_server.server import mcp

        print("Starting TestZeus MCP Server...", file=sys.stderr)
        # FastMCP handles its own async event loop
        mcp.run()
    except KeyboardInterrupt:
        print("\nShutting down TestZeus MCP Server...", file=sys.stderr)
        sys.exit(0)
    except Exception as e:
        telemetry.capture(e)
        print(f"Error running TestZeus MCP Server: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        telemetry.flush()


if __name__ == "__main__":
    main()
