# Cognito authentication and shared sessions

This runbook covers the N08 increment (node 8: login and server-side sessions). The **backend for frontend (BFF)** completes the OpenID Connect (OIDC) authorization-code exchange on the server. Proof Key for Code Exchange (PKCE) binds that exchange to a server-generated verifier. The browser receives an opaque session cookie; it never receives Cognito identity, access or refresh tokens. Cross-site request forgery (CSRF) protection requires both the exact application origin and a session-bound header for logout.

Local tests with signed test identities and isolated PostgreSQL verify implementation behavior. They are **not real Cognito sign-in evidence**. A real user pool, configured client, trusted HTTPS certificate, approved identity mapping and successful browser smoke remain necessary. This runbook prepares a local procedure and does not authorize AWS provisioning, remote configuration changes or shared-database migration.

## Implemented boundaries

- A single configured Singapore Cognito issuer and hosted domain are trusted. Authorization uses code flow, `openid`, S256 PKCE, a five-minute one-use state and browser binding, and a verified nonce. Provider JSON Web Tokens (JWTs: signed identity assertions) are checked against the configured issuer and audience with trusted issuer keys.
- `users.identity_subject` maps the verified Cognito `sub` (stable subject identifier) to an existing application user. Exactly one current active organization membership is required. The browser cannot supply an organization or role; email is not an authorization key. Membership activation and role are rechecked on each session lookup.
- PostgreSQL holds hashes of session, CSRF, state, nonce and browser-binding values. A pending attempt holds its PKCE verifier only until consumption/expiry cleanup. Provider tokens are neither stored in the browser nor persisted in the database.
- Session cookies use the `__Host-` prefix, Secure, HttpOnly, SameSite=Lax and Path=/, with no Domain. The frontend holds the returned CSRF proof only in memory. Logout first revokes the local session, then navigates to Cognito logout. Other application instances consult the same session rows.
- The default session lifetime is at most one hour and never extends beyond the verified identity token's expiry. There is no refresh-token storage or automatic renewal. Sign in again after expiry.
- The authentication page handles login/session state. The same configured HTTPS server now mounts the scoped read endpoints described in [access control](access-control.md); the page is not a business-object browser. The earlier fixed-identity synthetic demo remains a separate development mode and is disabled in this server.

## Provider prerequisites

An authorized operator must supply an existing user pool and app client in `ap-southeast-1` (AWS Singapore), an eligible test user, and a hosted domain. The adapter currently accepts the ordinary issuer `https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_POOLID` and `https://PREFIX.auth.ap-southeast-1.amazoncognito.com`; custom domains and alternative issuer formats are outside this increment.

Configure the existing client for authorization-code grant and `openid`, with these exact URLs for this local run:

| Setting | Exact value |
| --- | --- |
| Allowed callback URL | `https://localhost:8443/api/auth/callback` |
| Allowed sign-out URL | `https://localhost:8443/auth` |
| Local application origin | `https://localhost:8443` |

Cognito requires the redirect URI to be registered with the client; this application always uses HTTPS. Its callback value is identical in the authorization request and token exchange. See the official [authorization endpoint](https://docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html) and [token endpoint](https://docs.aws.amazon.com/cognito/latest/developerguide/token-endpoint.html). The local session is revoked before navigating to the registered Cognito [sign-out endpoint](https://docs.aws.amazon.com/cognito/latest/developerguide/logout-endpoint.html).

If the configured app client has a secret, supply it only to the backend's environment or secret provider. Do not copy credentials, authorization codes, callback URLs containing query parameters, or session-cookie values into reports, browser storage, screenshots or command histories.

## Start an isolated local database

Use this only for disposable local proof. The existing `scripts/db-lab.sh` exits by deleting its database and does not export a connection URL; it is not a persistent application database. The procedure below explicitly creates a separate owned container, applies the migrations, imports synthetic users and maps one trusted subject. Neither the API nor the HTTPS startup script migrates or provisions anything.

Open terminal A. Run `bash`, then enter the following from the project root. Docker Desktop must already be running. Obtain the test user's `sub` from the verified user record in the approved Cognito pool; do not obtain it from a submitted email or an unverified token. This local procedure deliberately maps it to synthetic user `syn-actor-a-05`; that user already has one active membership. It creates no customer-facing account.

```bash
cd "$(git rev-parse --show-toplevel)"
source scripts/env.sh
export PYTHONPATH="$OPSPILOT_ROOT/backend:$OPSPILOT_ROOT"
uv run --locked python - <<'PY'
import getpass
import os
import shlex
import threading
import uuid
from pathlib import Path
from sqlalchemy import create_engine, select
from app.db import models as m
from app.db.fixtures import import_fixtures
from app.db.local import database
from app.db.migrate import ROOT, migrate

subject = str(uuid.UUID(getpass.getpass("Verified Cognito sub: ").strip()))
credential_file = ROOT / "qa/n08-database.env"
credential_file.parent.mkdir(parents=True, exist_ok=True)
created_file = False
try:
    with database() as local:
        migrate(local.url)
        engine = create_engine(local.url, hide_parameters=True,
                               connect_args={"hostaddr": "127.0.0.1"})
        try:
            with engine.begin() as connection:
                import_fixtures(connection, ROOT / "data/processed/n05")
                connection.execute(m.users.update()
                    .where(m.users.c.id == "syn-actor-a-05")
                    .values(identity_subject=subject))
                rows = connection.execute(select(m.memberships)
                    .where(m.memberships.c.user_id == "syn-actor-a-05",
                           m.memberships.c.active)).all()
                assert len(rows) == 1
            descriptor = os.open(credential_file,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            created_file = True
            with os.fdopen(descriptor, "w") as output:
                output.write("export OPSPILOT_DATABASE_URL=" +
                             shlex.quote(local.url) + "\n")
            print("Local database ready. Keep this terminal open.")
            print("Use terminal B for HTTPS. Ctrl+C here deletes this database.")
            threading.Event().wait()
        finally:
            engine.dispose()
except KeyboardInterrupt:
    pass
finally:
    if created_file:
        credential_file.unlink(missing_ok=True)
PY
```

The connection URL is written with owner-only file permissions under ignored `qa/`, never printed. Do not display or share this file. If it already exists, the command fails instead of replacing another running lab's credentials. Stop the owning run first; inspect ownership before removing a leftover file. All mappings and sessions disappear when this disposable database is removed. A shared database requires a separate target, review, backup and migration plan.

## Configure and start HTTPS

Open terminal B and run `bash`. Supply a browser-trusted certificate valid for `localhost` and its private key. Certificate issuance and trust installation are operator prerequisites; this script does not change system trust. Never bypass TLS verification to call a test passed.

```bash
cd "$(git rev-parse --show-toplevel)"
source scripts/env.sh
source qa/n08-database.env
export OPSPILOT_ENV=development
export OPSPILOT_DEV_IDENTITY=false
export OPSPILOT_AUTH_ENABLED=true
export OPSPILOT_AUTH_ORIGIN=https://localhost:8443
export OPSPILOT_COGNITO_ISSUER=https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_REPLACE
export OPSPILOT_COGNITO_CLIENT_ID=replacewithactualclientid
export OPSPILOT_COGNITO_DOMAIN=https://replace.auth.ap-southeast-1.amazoncognito.com
export OPSPILOT_TLS_CERT=/absolute/path/to/localhost-certificate.pem
export OPSPILOT_TLS_KEY=/absolute/path/to/localhost-private-key.pem
```

Replace all example provider values and certificate paths. For a client with a secret, enter it without echoing it or putting it in shell history:

```bash
read -r -s -p "Cognito app client secret: " OPSPILOT_COGNITO_CLIENT_SECRET
export OPSPILOT_COGNITO_CLIENT_SECRET
printf '\n'
```

For a public client with no secret, run `unset OPSPILOT_COGNITO_CLIENT_SECRET` instead. Then build the frontend and start the server:

```bash
npm --prefix frontend run build
bash scripts/dev-auth.sh
```

Expect Uvicorn to report `https://127.0.0.1:8443`. Open **https://localhost:8443/auth** in the browser: the public hostname must match the registered origin and certificate even though the server listens only on IPv4 loopback. The script disables proxy-header trust and HTTP access logging so callback query strings do not enter ordinary access logs. It serves the built frontend and API from one origin; do not use the HTTP Vite proxy for this cookie flow.

## Real-login smoke and negative checks

1. Open `/auth` and expect **You are signed out**. Click **Sign in**, complete sign-in at the configured Cognito domain, and return to `/auth`. Expect **You are signed in** with the mapped user, organization and current role. Do not capture the transient callback query.
2. Refresh the page. The server should still recognize the session. In browser developer tools, inspect cookie *attributes* only: `__Host-opspilot-session` must be Secure, HttpOnly, SameSite=Lax and Path=/, with no Domain. Do not record its value. Application local storage and session storage must not contain identity, access, refresh or session tokens.
3. In a signed-in page's browser console, the following same-origin request deliberately omits the CSRF header. It must return `403`, and refreshing the page must still show the original session. The command prints no cookies or tokens:

   ```javascript
   fetch('/api/auth/logout', {method: 'POST', credentials: 'same-origin'})
     .then(response => console.log(response.status))
   ```

4. Click **Sign out**. After local revocation and the Cognito redirect, expect **You are signed out**. Refreshing must remain signed out. If navigation to Cognito fails, local logout may have succeeded but provider logout is unconfirmed; use **Check session** and record those outcomes separately.
5. Open `/api/auth/callback?code=invalid&state=invalid` directly. Expect a generic rejection (`400`) and no authenticated session. This does not replace the automated valid-shaped replay, nonce, PKCE and signature tests.
6. Record the current source revision, sanitized configuration identifiers, date, successful/failed checks and remaining issues. A real identity-provider failure stays failed or not run; signed local test fixtures cannot fill that gap. Formal acceptance also requires the project's genuine non-author technical review.

The reusable security checks are `bash scripts/check-db.sh` (actual isolated PostgreSQL) and `bash scripts/check.sh` (full local checks). Automated cases also cover shared instances, revocation, expiry, callback replay, invalid signatures, mismatched claims and browser storage behavior. Consult the current node evidence for actual results; the commands listed here are not a pass claim.

## Troubleshooting and cleanup

| Symptom | Next action |
| --- | --- |
| Browser certificate error | Use a certificate for `localhost` trusted by that browser. Do not disable certificate checks. |
| Generic `400` after callback | Verify the exact registered callback and application origin, start a fresh login, and confirm browser cookie support. Do not paste the callback URL or token into logs. |
| `403` after otherwise successful provider login | Check the trusted subject mapping and exactly one active membership; do not add a browser-supplied organization as a workaround. |
| `503` or **Session unavailable** | Keep terminal A open, confirm the database is reachable, provider configuration is valid and migrations reached `0004_auth_sessions`. Record sanitized failure categories. |
| **Sign-in is not configured** | Confirm `OPSPILOT_AUTH_ENABLED=true` in the process serving the page. Restart with complete configuration; do not enable the old development identity. |
| Address already in use | Stop the identified process owning local port 8443 or choose a separately reviewed origin/callback configuration. Do not kill unrelated processes. |

Stop terminal B with Ctrl+C, then terminal A with Ctrl+C. Terminal A removes only its owned disposable container and temporary credential file. Close the terminal shells to discard exported credentials. No AWS resources are created or deleted by these commands.

## Migration and rollback contract

`0004_auth_sessions` adds `login_attempts` and nullable `sessions.csrf_hash`. Revisions `0001_business`, `0002_workflow` and `0003_run_identity` remain unchanged. Existing business and session rows survive the upgrade; legacy sessions without a CSRF hash are deliberately rejected by the authentication runtime.

Apply the expansion with the explicit migration command before starting the new runtime, separately from application startup. The local setup above does so against its newly created disposable target only. Runtime startup never migrates automatically. Downgrading removes pending login attempts and CSRF hashes, so it invalidates the authentication capability and loses that auth state; it is not a lossless production rollback. Stop the new runtime first. Re-upgrading does not revive those sessions. Shared-target downgrades or credential provisioning need a specific reviewed operational plan.

## Workbench and explicit local rehearsal

The HTTPS page server now serves `/auth` and `/workbench`, with `/` redirecting to the workbench. Its normal factory retains real Cognito configuration and does not enable a synthetic fallback. The separate `scripts/workbench-lab.sh` command constructs development-only loopback dependencies, an owned database and a one-use in-memory provider substitute; authentication status is explicitly `local_rehearsal`. This retains real local session/cookie/CSRF/authorization behavior but proves no external provider login. Local logout accepts only the same-origin exact `/auth` destination after this explicit mode is established. Production Cognito destination validation is unchanged. See [workbench](workbench.md) for the runnable steps and cleanup.
