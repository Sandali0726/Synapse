"""Command line: `synapse` (serve), `synapse seed`, `synapse ingest FILE`, `synapse mcp`."""

from __future__ import annotations

import argparse
import os
import webbrowser


def main() -> None:
    p = argparse.ArgumentParser(prog="synapse", description="A study companion with graph memory, built on Relate.")
    p.add_argument("--db", help="Path to the Relate store (default: data/synapse.rl)")
    sub = p.add_subparsers(dest="cmd")
    serve = sub.add_parser("serve", help="Start the web app (default)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--open", action="store_true", help="Open a browser tab")
    sub.add_parser("seed", help="Load the sample algorithms course and demo student")
    ing = sub.add_parser("ingest", help="Read a notes file (.md/.txt/.pdf) into the graph (needs Claude)")
    ing.add_argument("file")
    ing.add_argument("--course")
    sub.add_parser("mcp", help="Run the MCP server on stdio (for Claude Desktop / Claude Code)")
    args = p.parse_args()

    if args.db:
        os.environ["SYNAPSE_DB"] = args.db
    from . import db

    store = os.environ.get("SYNAPSE_DB", str(db.DEFAULT_STORE))

    if args.cmd == "seed":
        from .seed import load_course

        with db.Graph(store) as g:
            print(load_course(g))
    elif args.cmd == "ingest":
        from .ingest import ingest_file

        with db.Graph(store) as g:
            print(ingest_file(g, args.file, args.course))
    elif args.cmd == "mcp":
        from .mcp_server import main as mcp_main

        mcp_main()
    else:
        import uvicorn

        host = getattr(args, "host", "127.0.0.1")
        port = getattr(args, "port", 8000)
        if getattr(args, "open", False):
            webbrowser.open(f"http://{host}:{port}")
        print(f"Synapse running at http://{host}:{port}  (store: {store})")
        uvicorn.run("synapse.app:app", host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
