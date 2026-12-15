"""One-time Desktop OAuth helper. Never sends the refresh token to stdout."""

from pathlib import Path
from dotenv import dotenv_values, set_key
from google_auth_oauthlib.flow import InstalledAppFlow


def main():
    env = Path(".env")
    cfg = dotenv_values(env, interpolate=False)
    if not all(
        cfg.get(k) for k in ("GOOGLE_ADS_CLIENT_ID", "GOOGLE_ADS_CLIENT_SECRET")
    ):
        raise SystemExit("Set desktop OAuth client ID and client secret in .env first")
    flow = InstalledAppFlow.from_client_config(
        {
            "installed": {
                "client_id": cfg["GOOGLE_ADS_CLIENT_ID"],
                "client_secret": cfg["GOOGLE_ADS_CLIENT_SECRET"],
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"],
            }
        },
        scopes=["https://www.googleapis.com/auth/adwords"],
        autogenerate_code_verifier=True,
    )
    creds = flow.run_local_server(
        host="127.0.0.1",
        port=0,
        prompt="consent",
        access_type="offline",
        timeout_seconds=300,
    )
    if not creds.refresh_token:
        raise SystemExit("Google did not issue a refresh token")
    set_key(str(env), "GOOGLE_ADS_REFRESH_TOKEN", creds.refresh_token)
    env.chmod(0o600)
    print("Updated local .env. Keep it private.")


if __name__ == "__main__":
    main()
