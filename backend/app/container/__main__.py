"""Run the opt-in local N20 container profile with fail-closed safe diagnostics."""

import argparse

from app.container.config import TLS_DIRECTORY, ContainerTarget


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode", choices=("api", "worker", "bootstrap", "probe-api", "probe-worker")
    )
    parser.add_argument("--liveness", action="store_true")
    args = parser.parse_args()
    if args.liveness and args.mode != "probe-worker":
        parser.error("Liveness is available only for the worker probe")
    try:
        target = ContainerTarget.from_environment()
        if args.mode == "bootstrap":
            from app.container.bootstrap import bootstrap

            bootstrap(target)
            print(
                "Owned local-container database initialized; synthetic sessions seeded."
            )
        elif args.mode == "api":
            import uvicorn

            from app.container.runtime import api

            uvicorn.run(
                api(target),
                host="0.0.0.0",
                port=8000,
                proxy_headers=False,
                access_log=False,
                ssl_certfile=str(TLS_DIRECTORY / "tls.crt"),
                ssl_keyfile=str(TLS_DIRECTORY / "tls.key"),
            )
        else:
            from app.container.runtime import probe_api, probe_worker, worker

            if args.mode == "worker":
                worker(target)
            elif args.mode == "probe-api":
                probe_api()
            else:
                probe_worker(target, liveness=args.liveness)
    except Exception:
        print("Local-container configuration or dependency is unavailable.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
