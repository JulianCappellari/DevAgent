"""Run the DevAgent workstation server."""

import argparse
import logging
import secrets

import uvicorn

from .api import create_app
from .config import Settings


def main():
    parser = argparse.ArgumentParser(description="DevAgent local workbench")
    parser.add_argument(
        "--external-worker",
        action="store_true",
        help="Use a separate python -m devagent.worker process",
    )
    args = parser.parse_args()
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logs = logging.getLogger("devagent")
    logs.addHandler(handler)
    logs.setLevel(logging.INFO)
    settings = Settings.from_env()
    code = secrets.token_urlsafe(18)
    print(
        f"\nDevAgent · http://127.0.0.1:{settings.port}\nCódigo de acceso: {code}\n",
        flush=True,
    )
    app = create_app(settings, code, embedded_worker=not args.external_worker)
    uvicorn.run(
        app, host="127.0.0.1", port=settings.port, access_log=False, proxy_headers=False
    )


if __name__ == "__main__":
    main()
