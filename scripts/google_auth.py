"""One-time Google OAuth (the Google OAuth box of the diagram).

Opens a browser, asks you to allow Calendar + Gmail access, and saves token.json.
Run from the project root:  python -m scripts.google_auth
"""

from google_auth_oauthlib.flow import InstalledAppFlow

from backend.config import settings
from backend.google_clients import SCOPES


def main() -> None:
    if not settings.credentials_path.exists():
        raise SystemExit(
            f"{settings.credentials_path.name} not found in the project root.\n"
            "Create an OAuth client ID (type: Desktop app) in Google Cloud Console, "
            "download its JSON and save it there."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(settings.credentials_path), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")
    settings.token_path.write_text(creds.to_json())
    print(f"Saved {settings.token_path.name}. The agent can now use Calendar and Gmail.")


if __name__ == "__main__":
    main()
