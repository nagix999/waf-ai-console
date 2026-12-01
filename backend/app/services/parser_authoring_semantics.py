"""Bounded draft checks only; historical runtime predicate semantics stay fixed."""
from .parser_workbench_diagnostics import WorkbenchOutputError


MATCH_SEMANTICS_POLICY = {"version": "parser-match-semantics-v1"}
MATCH_CONTRADICTION_CODE = "parser_match_conditions_contradictory"


def validate_match_conditions(proposal):
    """Reject incompatible literal prefixes in a schema-validated ``all``.

    Prefixes retain their exact case, whitespace and Unicode representation.
    The schema bounds predicates to eight. Other predicates and ``any`` are
    left untouched: this check neither guesses their meaning nor rewrites a
    proposed conjunction into a disjunction. Source values stay exclusively in
    the existing in-memory/encrypted previous-rule feedback channel.
    """
    prefixes = [item["value"] for item in proposal["match"].get("all", [])
                if item["kind"] == "starts_with"]
    for index, prefix in enumerate(prefixes):
        for other in prefixes[index + 1:]:
            if not prefix.startswith(other) and not other.startswith(prefix):
                raise WorkbenchOutputError(MATCH_CONTRADICTION_CODE, "rule_validation",
                    issues=[{"field": "match.all", "type": MATCH_CONTRADICTION_CODE}],
                    previous_rule=proposal)
