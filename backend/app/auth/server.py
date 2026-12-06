"""Same-origin HTTPS authentication page for an explicitly configured local run."""

from fastapi import FastAPI

from app.auth.config import AuthConfig
from app.auth.pages import mount_frontend
from app.config import Settings


def create_auth_server() -> FastAPI:
    configuration = AuthConfig.from_environment()
    if configuration is None or Settings.from_environment().development_identity:
        raise ValueError(
            "The authentication server requires real identity configuration"
        )
    # Import after startup guards. The application factory owns API configuration.
    from app.main import create_app

    application = create_app()
    mount_frontend(application, configuration.origin)

    return application


app = create_auth_server()
