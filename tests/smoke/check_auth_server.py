"""Exercise the real local HTTPS runner without authenticating to Cognito."""

import os
import signal
import ssl
import subprocess
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2 as httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="opspilot-https-") as directory:
        temporary = Path(directory)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        now = datetime.now(UTC)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(minutes=10))
            .add_extension(
                x509.SubjectAlternativeName([x509.DNSName("localhost")]), False
            )
            .sign(key, hashes.SHA256())
        )
        cert_path, key_path = temporary / "certificate.pem", temporary / "private.key"
        cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        key_path.touch(mode=0o600)
        key_path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        environment = {
            **os.environ,
            "OPSPILOT_ENV": "development",
            "OPSPILOT_DEV_IDENTITY": "false",
            "OPSPILOT_AUTH_ENABLED": "true",
            "OPSPILOT_AUTH_ORIGIN": "https://localhost:8443",
            "OPSPILOT_COGNITO_ISSUER": "https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Test",
            "OPSPILOT_COGNITO_CLIENT_ID": "syntheticclient",
            "OPSPILOT_COGNITO_DOMAIN": "https://synthetic.auth.ap-southeast-1.amazoncognito.com",
            "OPSPILOT_DATABASE_URL": "postgresql+psycopg://127.0.0.1:1/opspilot_n07_unused",
            "OPSPILOT_TLS_CERT": str(cert_path),
            "OPSPILOT_TLS_KEY": str(key_path),
        }
        environment.pop("OPSPILOT_COGNITO_CLIENT_SECRET", None)
        with (temporary / "server.log").open("w+") as log:
            process = subprocess.Popen(
                ["bash", "scripts/dev-auth.sh"],
                cwd=ROOT,
                env=environment,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
            try:
                # Trust this temporary certificate only in this test client. No
                # system/browser trust changes and no disabled TLS verification.
                with httpx.Client(
                    base_url="https://localhost:8443",
                    timeout=2,
                    trust_env=False,
                    verify=ssl.create_default_context(cafile=str(cert_path)),
                    follow_redirects=False,
                ) as client:
                    for _ in range(50):
                        if process.poll() is not None:
                            raise AssertionError(
                                "HTTPS server stopped before readiness"
                            )
                        try:
                            result = client.get("/api/health")
                            assert result.status_code == 200
                            break
                        except httpx.ConnectError:
                            time.sleep(0.2)
                    else:
                        raise AssertionError("HTTPS server did not become ready")
                    page = client.get("/auth")
                    assert page.status_code == 200 and 'id="root"' in page.text
                    assert page.headers["cache-control"] == "no-store"
                    assert (
                        "frame-ancestors 'none'"
                        in page.headers["content-security-policy"]
                    )
                    assert client.get("/api/auth/status").json() == {"mode": "cognito"}
                    assert client.get("/api/me").status_code == 401
                    denied = client.get(
                        "/api/auth/callback?code=synthetic-private&state=invalid"
                    )
                    assert denied.status_code == 400
                    assert "synthetic-private" not in denied.text
                    assert (
                        client.get("/api/me", headers={"Host": "evil.test"}).status_code
                        == 400
                    )
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
            log.seek(0)
            assert "synthetic-private" not in log.read()
    print("HTTPS runner/static page/host rejection/redacted logs passed.")
    print(
        "No Cognito requests, successful login, browser trust or cloud proof exercised."
    )


if __name__ == "__main__":
    main()
