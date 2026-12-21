#!/usr/bin/env python3
"""Get a Microsoft OAuth2 refresh token for aerc and write it to a file.

For a personal Outlook.com account (IMAP and SMTP, XOAUTH2). aerc reads the
file through source-cred-cmd and outgoing-cred-cmd and exchanges the refresh
token for access tokens itself, see pandora/README.md "Mail (aerc)".

Open the printed URL in any browser and sign in. Microsoft then redirects to
http://127.0.0.1/?code=..., which fails to load: nothing listens there. Paste
that address from the address bar. The code in it is single-use and expires
within minutes.
"""

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

# Thunderbird's public client ID and endpoints, from comm-central
# mailnews/base/src/OAuth2Providers.sys.mjs (issuer login.microsoftonline.com)
CLIENT_ID = "9e5f94bc-e8a4-4e73-b8be-63364c29d753"
AUTHORIZE_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
TOKEN_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
REDIRECT_URI = "http://127.0.0.1"
SCOPES = (
    "https://outlook.office.com/IMAP.AccessAsUser.All "
    "https://outlook.office.com/SMTP.Send "
    "offline_access"
)


def authorize_url(state, challenge, login_hint):
    params = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if login_hint:
        params["login_hint"] = login_hint
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)


def code_from_redirect(redirect, state):
    """Return the authorization code from the pasted redirect address."""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(redirect.strip()).query)
    if "error" in query:
        description = query.get("error_description", [""])[0]
        raise ValueError(f"sign-in refused: {query['error'][0]} {description}".strip())
    if query.get("state", [""])[0] != state:
        raise ValueError("state does not match: paste the address of this run's sign-in")
    if "code" not in query:
        raise ValueError("no code= in the pasted address")
    return query["code"][0]


def redeem(code, verifier):
    """Exchange the authorization code for tokens, return the refresh token."""
    body = urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "code_verifier": verifier,
    }).encode()
    try:
        with urllib.request.urlopen(TOKEN_URL, data=body, timeout=30) as response:
            tokens = json.load(response)
    except urllib.error.HTTPError as err:
        raise ValueError(f"token endpoint answered {err.code}: {err.read().decode(errors='replace')}") from err
    if "refresh_token" not in tokens:
        raise ValueError(f"no refresh_token in the answer, keys: {sorted(tokens)}")
    return tokens["refresh_token"]


def write_private(path, secret):
    """Write secret without a trailing newline, mode 600 also for an existing file."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(secret)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("token_file", help="file to write the refresh token to (mode 600), e.g. ~/.config/aerc/microsoft-token")
    parser.add_argument("--login-hint", help="account address, preselected on the sign-in page")
    args = parser.parse_args()

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)

    print("Open this URL in a browser and sign in:\n", file=sys.stderr)
    print(authorize_url(state, challenge, args.login_hint) + "\n", file=sys.stderr)
    try:
        redirect = input("Address of the page that failed to load (http://127.0.0.1/?code=...): ")
        refresh_token = redeem(code_from_redirect(redirect, state), verifier)
    except (ValueError, urllib.error.URLError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    write_private(args.token_file, refresh_token)
    print(f"refresh token written to {args.token_file} (mode 600)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
