"""Run QA02 fixture checks, then the black-box HTTP checks."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_fixtures
import test_http


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print("QA02 run")
    fixture_code = test_fixtures.main()
    try:
        http_code, http_reason = test_http.main()
    except Exception as exc:
        print(f"HTTP_ERROR {type(exc).__name__}: {exc}")
        http_code, http_reason = 1, "error"
    if fixture_code != 0:
        print("EXIT 1 reason=fixtures")
        return 1
    print(f"EXIT {http_code} reason={http_reason}")
    return http_code


if __name__ == "__main__":
    sys.exit(main())
