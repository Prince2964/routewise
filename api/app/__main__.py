"""Dev server: `python -m app [--reload] [--port 8000]`.

Same as `uvicorn app.main:app`, except that on Windows it always uses a selector event loop.
Psycopg's async mode can't run on the Proactor loop that uvicorn picks on Windows (without
--reload). Docker and Linux use uvicorn directly.
"""

from __future__ import annotations

import argparse
import sys

import uvicorn


def main(argv: list[str] | None = None) -> None:
    a = argparse.ArgumentParser(prog="python -m app")
    a.add_argument("--host", default="127.0.0.1")
    a.add_argument("--port", type=int, default=8000)
    a.add_argument("--reload", action="store_true")
    args = a.parse_args(argv)
    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        # A custom `loop` is an import path to a zero-argument loop factory.
        loop="asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto",
        access_log=False,  # app.middleware writes the access log
        log_config=None,  # app.log configures logging
    )


if __name__ == "__main__":
    main()
