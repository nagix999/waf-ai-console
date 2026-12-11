"""Choose disjoint, source-bound pairs without rewriting evidence text."""


def group_scored_evidence(evidence, comparisons):
    order = {item["evidence_id"]: index for index, item in enumerate(evidence)}
    candidates = sorted(
        (pair for pair in comparisons if pair.get("possible_duplicate") is True),
        key=lambda pair: (-pair["cosine_similarity"], order[pair["primary_evidence_id"]],
                          order[pair["verifier_evidence_id"]]),
    )
    used, groups = set(), []
    for pair in candidates:
        members = {pair["primary_evidence_id"], pair["verifier_evidence_id"]}
        if used.intersection(members):
            continue
        # Preserve the existing canonical explanation and authorship. A match
        # never implies that a third explanation is equivalent by transitivity.
        identifiers = sorted(members, key=order.__getitem__)
        groups.append({"representative_id": identifiers[0], "member_ids": identifiers})
        used.update(members)
    groups.extend({"representative_id": identifier, "member_ids": [identifier]}
                  for identifier in order if identifier not in used)
    return sorted(groups, key=lambda group: order[group["representative_id"]])
