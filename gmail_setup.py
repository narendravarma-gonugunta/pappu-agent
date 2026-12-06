"""One-time Gmail setup. Needs credentials.json (OAuth Desktop credentials
from Google Cloud Console — free, no card). Run: python gmail_setup.py
"""
from gmail_tools import _service

if __name__ == "__main__":
    _service()
    print("Gmail connected. token.json saved — revoke any time at "
          "https://myaccount.google.com/permissions")
