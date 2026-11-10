"""Top-level executable entry point for GRIDGUARD AI Operator Console."""

from __future__ import annotations

import sys

from gridguard.server import create_dispatcher_server


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    host = "127.0.0.1"
    server = create_dispatcher_server(host=host, port=port)
    print("\n" + "=" * 62)
    print("  GRIDGUARD AI — Rwanda National Dispatch Operator Console")
    print(f"  Live SCADA UI running at: http://{host}:{port}/")
    print("  Serving 5 Modular Screens, GIS Map & SQLite Audit Ledger")
    print("  Press Ctrl+C to terminate.")
    print("=" * 62 + "\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[GridGuard] Shutting down Dispatcher HTTP server...")
        server.server_close()


if __name__ == "__main__":
    main()
