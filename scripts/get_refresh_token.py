"""Optional local helper script to generate a Google Drive OAuth 2.0 refresh token.

Runs locally on your PC and prints GOOGLE_REFRESH_TOKEN to the terminal so you can
paste it directly into Render -> Environment Variables. Does NOT save tokens to disk.

Requirements:
  pip install google-auth-oauthlib

Usage:
  1. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET as environment variables (or enter when prompted).
  2. In Google Cloud Console -> Credentials -> OAuth Client ID, temporarily add:
       http://localhost:8085/
     as an Authorized Redirect URI (or use your web redirect URI).
  3. Run: python scripts/get_refresh_token.py
"""

from __future__ import annotations

import getpass
import os

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def main() -> None:
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip() or input("Enter GOOGLE_CLIENT_ID: ").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip() or getpass.getpass("Enter GOOGLE_CLIENT_SECRET: ").strip()
    if not client_id or not client_secret:
        raise SystemExit("Both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are required.")

    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost:8085/"],
        }
    }
    flow = InstalledAppFlow.from_client_config(client_config, scopes=SCOPES)
    creds = flow.run_local_server(
        host="localhost",
        port=8085,
        access_type="offline",
        prompt="consent",
        include_granted_scopes="false",
    )

    if not creds.refresh_token:
        raise SystemExit(
            "No refresh token received. Revoke this app in Google Account -> Security -> Third-party apps and re-run."
        )

    print("\n" + "=" * 72)
    print("SUCCESS! Copy the value below into Render -> Backend -> Environment:")
    print("Variable Name: GOOGLE_REFRESH_TOKEN")
    print("Value:")
    print(creds.refresh_token)
    print("=" * 72)
    print("\nSECURITY: Do NOT commit this token to GitHub or share it in chat.")
    print("REMINDER: If your OAuth consent screen is in Testing mode, refresh tokens expire in 7 days.")
    print("          Publish your OAuth app to Production to avoid weekly expiration.\n")


if __name__ == "__main__":
    main()
