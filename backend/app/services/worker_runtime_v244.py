"""Run compact multipart input selection only for its validated pin."""

import re

from ..agent.legacy_prompts_v244 import FIXED_RULES_VERSION as RULES_VERSION
from . import worker_runtime_v243 as previous
from .prompt_snapshots import PromptSnapshotError, load_analysis_prompt


def execution_rules(analysis, crypto):
    if not analysis.prompt_snapshot_ciphertext:
        return previous.execution_rules(analysis, crypto)
    version = load_analysis_prompt(analysis, crypto).fixed_rules_version
    marker = re.fullmatch(r"waf-system-v2\.(\d+)", version)
    if marker and int(marker[1]) >= 44 and version != RULES_VERSION:
        raise PromptSnapshotError()
    return version


def process_moduagent(db, crypto, analysis, allowed_targets, verifier_confidence_threshold, *, request_check=None):
    if execution_rules(analysis, crypto) == RULES_VERSION:
        from .. import worker_v244
        return worker_v244.process_moduagent(db, crypto, analysis, allowed_targets,
            verifier_confidence_threshold, request_check=request_check)
    return previous.process_moduagent(db, crypto, analysis, allowed_targets,
        verifier_confidence_threshold, request_check=request_check)
