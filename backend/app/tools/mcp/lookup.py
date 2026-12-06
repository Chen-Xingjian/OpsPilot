"""Fixed subprocess entry for a bounded read; never a general command runner."""

import json
import logging
import os
import sys

from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from app.auth.store import SessionStore
from app.authz.service import AuthorizationService, AuthzError
from app.db.migrate import local_url
from app.tools.mcp import CONTRACT_VERSION
from app.tools.mcp.config import TrustedBinding
from app.tools.mcp.schema import OrderInput


def lookup(binding: TrustedBinding, argument: OrderInput) -> dict[str, object]:
    engine = create_engine(
        local_url(binding.database_url),
        connect_args={"connect_timeout": 1, "hostaddr": "127.0.0.1"},
    )
    try:
        order = AuthorizationService(SessionStore(engine)).tool_order(
            binding.session_token, binding.run_id, argument.order_id
        )
        return {
            "contract_version": CONTRACT_VERSION,
            "order": {
                "id": order["id"],
                "status": order["status"],
                "region": order["region"],
                "currency": order["currency"],
                "amount": str(order["amount"]),
            },
        }
    finally:
        engine.dispose()


def main() -> None:
    logging.disable(logging.CRITICAL)
    try:
        binding = TrustedBinding.from_environment(os.environ)
        argument = OrderInput.model_validate_json(sys.stdin.buffer.read(1024))
        output = lookup(binding, argument)
    except AuthzError as error:
        output = {"error": error.code}
    except (ValidationError, ValueError):
        output = {"error": "INVALID_REQUEST"}
    except SQLAlchemyError:
        output = {"error": "TOOL_UNAVAILABLE"}
    except Exception:
        output = {"error": "TOOL_UNAVAILABLE"}
    print(json.dumps(output, separators=(",", ":")))


if __name__ == "__main__":
    main()
