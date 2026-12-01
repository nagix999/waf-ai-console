"""Closed, content-free projection of contract 10's global authoring view."""
from .parser_iterative_contract import POLICY, PROGRESS_VERSION, STOPS


def project_global(value, authoring_case_ids):
    from .parser_workbench_progress import VERSION, project_progress
    if not isinstance(value, dict) or value.get("schema_version") != PROGRESS_VERSION or value.get("scope") != "authoring":
        return None
    known = set(authoring_case_ids)
    keys = ("total", "target_total", "passed", "failed", "unchecked", "remaining", "round", "max_rounds", "call_count", "call_limit")
    if any(type(value.get(key)) is not int or value[key] < 0 for key in keys):
        return None
    if (value["total"] != len(known) or not value["target_total"] <= value["total"]
            or value["total"] != value["passed"] + value["failed"] + value["unchecked"]
            or value["remaining"] != value["failed"] + value["unchecked"]
            or value["max_rounds"] not in (0, 2) or value["round"] > value["max_rounds"]
            or not value["call_count"] <= value["call_limit"] <= 38
            or value.get("stop_reason") is not None and (not isinstance(value["stop_reason"], str) or value["stop_reason"] not in STOPS)):
        return None
    local = project_progress({"schema_version": VERSION, "sequence": 0, "phase": "checking",
        "total": value["total"], "checked": value["passed"] + value["failed"],
        "passed": value["passed"], "failed": value["failed"], "cases": value.get("cases")}, known)
    if not local or {row["case_id"] for row in local["cases"]} != known:
        return None
    if (sum(row["status"] == "passed" for row in local["cases"]) != value["passed"]
            or sum(row["status"] == "failed" for row in local["cases"]) != value["failed"]):
        return None
    return {"schema_version": PROGRESS_VERSION, "scope": "authoring", **{key: value[key] for key in keys},
        "stop_reason": value.get("stop_reason"), "cases": local["cases"]}


def project_history(value):
    from .parser_workbench_progress import _identifier
    if (not isinstance(value, dict) or value.get("schema_version") != POLICY["version"]
            or not _identifier(value.get("job_id")) or type(value.get("round_count")) is not int
            or not 0 <= value["round_count"] <= 2):
        return None
    raw, stops = value.get("lineage"), value.get("stops")
    if not isinstance(raw, list) or len(raw) > 2 or not isinstance(stops, list) or len(stops) > 64:
        return None
    lineage = []
    for item in raw:
        if (not isinstance(item, dict) or type(item.get("round")) is not int or not 1 <= item["round"] <= 2
                or type(item.get("moved_count")) is not int or not 0 <= item["moved_count"] <= 100):
            return None
        for key, maximum in (("parent_group_ids", 20), ("child_group_ids", 5)):
            identifiers = item.get(key)
            if (not isinstance(identifiers, list) or not 1 <= len(identifiers) <= maximum
                    or any(not _identifier(identifier) for identifier in identifiers) or len(set(identifiers)) != len(identifiers)):
                return None
        lineage.append({key: item[key] for key in ("round", "parent_group_ids", "child_group_ids", "moved_count")})
    checked = []
    for item in stops:
        if (not isinstance(item, dict) or not isinstance(item.get("code"), str) or item["code"] not in STOPS or type(item.get("round")) is not int
                or not 0 <= item["round"] <= 2 or item.get("group_id") is not None and not _identifier(item["group_id"])):
            return None
        checked.append({"round": item["round"], "code": item["code"], "group_id": item.get("group_id")})
    return {"schema_version": POLICY["version"], "job_id": value["job_id"], "round_count": value["round_count"],
        "lineage": lineage, "stops": checked}
