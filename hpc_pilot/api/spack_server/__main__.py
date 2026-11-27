"""Run the loopback-only Spack gateway as a dedicated unprivileged account."""

import argparse
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("Run the Spack server as an unprivileged service account.")
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port.")
    os.umask(0o077)
    import uvicorn

    from hpc_pilot.api.spack_server.app import create_app
    from hpc_pilot.api.spack_server.config import load_settings

    app = create_app(load_settings(args.config))
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=args.port,
        workers=1,
        access_log=False,
        proxy_headers=False,
        limit_concurrency=32,
    )


if __name__ == "__main__":
    main()
