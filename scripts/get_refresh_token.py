"""One-time helper: run the Gmail OAuth consent flow and print a refresh token.

Run this ONCE on your own laptop (it opens a browser):

    pip install google-auth-oauthlib
    python scripts/get_refresh_token.py path/to/client_secret.json

Why this exists: GitHub Actions has no browser, so it can't click "Allow".
Instead you consent once here, Google gives you a long-lived refresh token,
and you store that token as a GitHub secret. Each pipeline run trades the
refresh token for a short-lived access token (about an hour).

Requirements on the Google Cloud side (see docs/SETUP.md):
  - OAuth client type: Desktop app
  - Audience: Personal. In "Testing" status refresh tokens die after 7 days,
    and the daily job would start failing a week later.

Keep the printed token secret: with it, anyone can read your Gmail.
Never commit client_secret.json or the token (.gitignore already blocks them).
"""

from __future__ import annotations

import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    secrets_file = Path(sys.argv[1])
    if not secrets_file.exists():
        print(f"File not found: {secrets_file}")
        return 1

    flow = InstalledAppFlow.from_client_secrets_file(str(secrets_file), SCOPES)
    # access_type=offline asks for a refresh token; prompt=consent forces Google
    # to issue a NEW one even if you consented before (otherwise it may omit it).
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")

    if not creds.refresh_token:
        print(
            "Google did not return a refresh token. Revoke the app's access at "
            "myaccount.google.com > Security > Third-party access, then run again."
        )
        return 1

    print("\nSuccess. Add these as GitHub repository secrets (Settings > Secrets > Actions):\n")
    print(f"GMAIL_CLIENT_ID      = {creds.client_id}")
    print("GMAIL_CLIENT_SECRET  = (the client secret from the same JSON file)")
    print(f"GMAIL_REFRESH_TOKEN  = {creds.refresh_token}\n")
    print("Then close this terminal; the token is not saved anywhere by this script.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
