"""The API for the browser tests (started by apps/web/playwright.config.js).

Starts from an empty database, and allows many sign-ins a minute: all tests sign in from one address, and on a fast
machine they pass the real limit of 10. That limit itself is tested in test_api.py.
"""
import os
import pathlib
import sys

import uvicorn

API = pathlib.Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    sys.path.insert(0, str(API))
    # Before the app opens it. A reset anywhere later deletes the database under the running server.
    for name in ("e2e.db", "e2e.db-journal"):
        (API / name).unlink(missing_ok=True)

    # SQLite lets one writer in at a time. The security monitor starts by itself after two minutes and would make a test
    # that is saving at that moment wait past its limit. No browser test uses it; the API tests cover it.
    os.environ["PROOFOS_SECURITY_MONITOR_MINUTES"] = "0"
    from app.core import security
    from app.main import app

    security.login_limiter.max_calls = 1000
    uvicorn.run(app, host="127.0.0.1", port=8018)
