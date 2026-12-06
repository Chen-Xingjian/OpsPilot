"""Start an explicitly configured cloud process; never bootstrap or seed data."""

import argparse

from app.cloud.config import TLS_DIRECTORY, CloudConfig


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("api", "worker", "probe-api", "probe-worker"))
    parser.add_argument("--liveness", action="store_true")
    args = parser.parse_args()
    if args.liveness and args.mode != "probe-worker":
        parser.error("Liveness is available only for the worker probe")
    try:
        config = CloudConfig.from_environment()
        from app.cloud import runtime

        if args.mode == "api":
            import uvicorn

            uvicorn.run(
                runtime.api(config),
                host="0.0.0.0",
                port=8000,
                proxy_headers=False,
                access_log=False,
                ssl_certfile=str(TLS_DIRECTORY / "tls.crt"),
                ssl_keyfile=str(TLS_DIRECTORY / "tls.key"),
                limit_concurrency=32,
                timeout_keep_alive=5,
                timeout_graceful_shutdown=15,
            )
        elif args.mode == "worker":
            runtime.run_worker(config)
        elif args.mode == "probe-api":
            if config.role != "api":
                raise ValueError("Cloud API requires its dedicated identity")
            runtime.probe_api()
        else:
            runtime.probe_worker(config, liveness=args.liveness)
    except Exception:
        print("Cloud configuration or dependency is unavailable.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
