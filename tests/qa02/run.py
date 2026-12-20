"""Run QA02 fixtures, then HTTP checks against an explicit backend."""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import launch
import test_fixtures
import test_http


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="QA02 black-box acceptance")
    parser.add_argument("--base-url", default=os.environ.get("QA02_BASE_URL", ""))
    parser.add_argument("--self-start", action="store_true")
    args = parser.parse_args(argv)
    print("QA02 run")
    fixture_code = test_fixtures.main()
    if fixture_code != 0:
        print("EXIT 1 reason=fixtures")
        return 1
    base = (args.base_url or "").strip()
    if args.self_start and not base:
        before = launch.listener_pids(8765)
        print("port_8765_pids_before=%s" % (",".join(before) or "(none)"))
        launched, errors = launch.start()
        if launched is None:
            try:
                http_code, http_reason = test_http.run(None, startup_errors=errors)
            except Exception as exc:
                print("HTTP_ERROR %s: %s" % (type(exc).__name__, exc))
                http_code, http_reason = 2, "startup"
            print("data_dir_deleted=yes")
            print("EXIT %s reason=%s" % (http_code, http_reason))
            return http_code
        print("self_start label=%s commit=%s pid=%s port=%s" % (launched.label, launched.commit, launched.pid, launched.port))
        try:
            http_code, http_reason = test_http.run(launched.base_url, launch_info=launched)
        except Exception as exc:
            print("HTTP_ERROR %s: %s" % (type(exc).__name__, exc))
            http_code, http_reason = 1, "error"
        finally:
            deleted = launch.stop(launched)
            after = launch.listener_pids(8765)
            print("data_dir_deleted=%s" % ("yes" if deleted else "no"))
            print("stopped_pid=%s" % launched.pid)
            print("port_8765_pids_after=%s" % (",".join(after) or "(none)"))
        print("EXIT %s reason=%s" % (http_code, http_reason))
        return http_code
    if args.self_start and base:
        print("note=已提供 --base-url，不再自启")
    try:
        http_code, http_reason = test_http.run(base or None)
    except Exception as exc:
        print("HTTP_ERROR %s: %s" % (type(exc).__name__, exc))
        http_code, http_reason = 1, "error"
    print("EXIT %s reason=%s" % (http_code, http_reason))
    return http_code


if __name__ == "__main__":
    sys.exit(main())
