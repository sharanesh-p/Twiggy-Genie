"""Safe runner for isolated PostgreSQL migration, concurrency, and API tests.

WARNING: Never pass the live Render production DATABASE_URL.
Set TEST_POSTGRES_URL to an isolated local or staging PostgreSQL server.
"""

import os
import subprocess
import sys


def main() -> int:
    url = os.environ.get("TEST_POSTGRES_URL", "").strip()
    if not url:
        print(
            "ERROR: TEST_POSTGRES_URL is not set.\n"
            "Start an isolated local PostgreSQL instance (e.g. Docker) and set TEST_POSTGRES_URL:\n"
            "  docker run --rm --name twiggy-pg-qa -e POSTGRES_PASSWORD=postgres -p 5432:5432 -d postgres:16\n"
            "  $env:TEST_POSTGRES_URL='postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres'\n"
            "  python scripts/run_postgres_tests.py\n"
            "Never use the production Render PostgreSQL database URL.",
            file=sys.stderr,
        )
        return 2

    cmd = [sys.executable, "-m", "pytest", "-m", "postgres", "tests/test_postgres_integration.py", "-v"]
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
