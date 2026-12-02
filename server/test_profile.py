"""Check that an active profile really limits this connection.

Runs offline: no login, no request to the Back Office. Report ids are taken
from the local catalogue rather than hard-coded, so this works on any
installation.

    python server/test_profile.py                      # support-readonly
    python server/test_profile.py my-own-profile       # or your own

Exit code 0 means every check passed.
"""
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

PROFILE_NAME = sys.argv[1] if len(sys.argv) > 1 else "support-readonly"

# Set before importing: the server reads its configuration once, at load time.
os.environ["TR_BO_PROFILE"] = PROFILE_NAME
# Both wide open on purpose. A profile that can be widened by another switch
# is not a profile, and this is the check that says so.
os.environ["TR_BO_ALLOW_WRITES"] = "true"
os.environ["TR_BO_ALLOW_DANGEROUS"] = "true"

import bo_mcp_server as bo  # noqa: E402

failures: list[str] = []


def expect(label: str, condition: bool) -> None:
    print(("  ok   " if condition else "  FAIL ") + label)
    if not condition:
        failures.append(label)


def refusal(method: str, path: str) -> str | None:
    """The refusal message, or None if the call was allowed through."""
    try:
        bo.check_permitted(method, path)
        return None
    except bo.ToolError as exc:
        return str(exc)


bo.PROFILE.load()
if not bo.PROFILE.active:
    sys.exit(f"No profile called '{PROFILE_NAME}' was loaded. Check server/profiles/.")

document = bo.PROFILE.document or {}
print(f"profile: {document.get('name')} — {len(bo.PROFILE.endpoints)} endpoint patterns, "
      f"{len(bo.PROFILE.report_names)} reports\n")

def probe_for(pattern: str) -> str:
    """Turn a profile pattern back into one concrete path that it matches."""
    probe = pattern.lstrip("^").replace("(/|$)", "/1").replace("\\d+", "1")
    probe = re.sub(r"\(([^)]*)\)", lambda m: m.group(1).split("|")[0], probe)
    return probe.replace("\\", "").rstrip("$")


print("--- every listed endpoint answers to GET ---")
for expression, pattern in bo.PROFILE.endpoints:
    probe = probe_for(pattern)
    if not probe.startswith("/"):
        continue
    expect(f"GET {probe}", bo.PROFILE.allows_path(probe))

print("\n--- paths outside the profile are refused ---")
outside = ["/branding", "/kafka/producers", "/tradingWebhooksKeys", "/news",
           "/algorithms", "/passwordBlacklist", "/quotesFilters"]
for path in outside:
    if bo.PROFILE.allows_path(path):
        continue  # this profile covers it deliberately; not a failure
    message = refusal("GET", path)
    expect(f"GET {path}", message is not None and "not part of the" in message)

print("\n--- writes stay blocked with both switches on ---")
for method, path in [("POST", "/reports"), ("PATCH", "/accounts/1"),
                     ("DELETE", "/users/1"), ("PUT", "/orders/1"),
                     ("POST", "/accountOperations")]:
    message = refusal(method, path)
    expect(f"{method} {path}", message is not None and "read-only" in message)

print("\n--- spec templates are judged like real paths ---")
for template, allowed in [("/reports/{reportId}", True),
                          ("/branding/{brandingId}", False)]:
    expect(f"{template} -> {'allowed' if allowed else 'refused'}",
           bo.PROFILE.allows_path(template) == allowed)

print("\n--- reports are matched by name, against this installation ---")
bo.CATALOG.load()
catalogue = (bo.CATALOG.catalog or {}).get("reports") or []
if not catalogue:
    print("  --   skipped: no report catalogue. Build one with build_report_catalog.py")
else:
    inside = [r for r in catalogue if bo.PROFILE.allows_report_name(r.get("name") or "")]
    outside_reports = [r for r in catalogue
                       if not bo.PROFILE.allows_report_name(r.get("name") or "")]
    expect("the profile matches at least one report on this installation", bool(inside))
    for report in inside[:5]:
        identifier = report.get("id")
        expect(f"report {identifier} ({report.get('name')}) allowed",
               refusal("GET", f"/reports/{identifier}") is None
               and bo.check_report_permitted(f"/reports/{identifier}") is None)
    for report in outside_reports[:5]:
        identifier = report.get("id")
        try:
            bo.check_report_permitted(f"/reports/{identifier}")
            blocked = False
        except bo.ToolError:
            blocked = True
        expect(f"report {identifier} ({report.get('name')}) refused", blocked)
    print(f"    in profile: {len(inside)} | outside: {len(outside_reports)}")

print("\n--- search hides what the profile does not cover ---")
if bo.SPEC.load_from_disk():
    found = bo.tool_search_endpoints({"query": "branding", "limit": 25})
    expect("searching for an excluded area returns nothing",
           all(bo.PROFILE.allows_path(r["path"]) for r in found["results"]))
    found = bo.tool_search_endpoints({"query": "order", "limit": 25})
    expect("search returns allowed GETs only",
           found["count"] > 0
           and all(r["method"] == "GET" and bo.PROFILE.allows_path(r["path"])
                   for r in found["results"]))
else:
    print("  --   skipped: no local Swagger cache")

if catalogue:
    reports = bo.tool_search_reports({"query": "", "limit": 100})
    expect("report search returns profile reports only",
           all(bo.PROFILE.allows_report_name(r.get("name") or "")
               for r in reports["results"]))

print("\n--- bo_status says which profile is in force ---")
status = bo.tool_status({})
expect("status.profile.active is true", status["profile"]["active"] is True)
expect("status.permissions.writesAllowed is false",
       status["permissions"]["writesAllowed"] is False)

print()
if failures:
    print(f"{len(failures)} check(s) FAILED:")
    for item in failures:
        print("   ", item)
    sys.exit(1)
print("All checks passed.")
