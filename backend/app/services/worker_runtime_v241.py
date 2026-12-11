"""Run the structured body evidence candidate only for its validated prompt pin."""
import re

from ..agent.input_builder_v241 import FIXED_RULES_VERSION as RULES_VERSION
from . import worker_runtime_v240 as previous
from .prompt_snapshots import PromptSnapshotError, load_analysis_prompt


def execution_rules(analysis, crypto):
    if not analysis.prompt_snapshot_ciphertext:
        return previous.execution_rules(analysis, crypto)
    version = load_analysis_prompt(analysis, crypto).fixed_rules_version
    marker = re.fullmatch(r"waf-system-v2\.(\d+)", version)
    if marker and int(marker[1]) >= 41 and version != RULES_VERSION:
        raise PromptSnapshotError()
    return version


def process_moduagent(db, crypto, analysis, allowed_targets, verifier_confidence_threshold, *, request_check=None):
    if execution_rules(analysis, crypto) == RULES_VERSION:
        from .. import worker_v241
        return worker_v241.process_moduagent(db, crypto, analysis, allowed_targets,
            verifier_confidence_threshold, request_check=request_check)
    return previous.process_moduagent(db, crypto, analysis, allowed_targets,
        verifier_confidence_threshold, request_check=request_check)
