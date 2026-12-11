"""Keep capture framing out of request claims and interpret JSON values in context."""
from . import legacy_prompts_v242 as previous
from .legacy_prompts_v242 import DEFAULT_POLICY_NAME, DEFAULT_POLICY_TEXT, PRIMARY_ROLE, VERIFIER_ROLE, policy_reserved_tokens


PROMPT_VERSION = "waf-judgment-v2.43"
FIXED_RULES_VERSION = "waf-system-v2.43"
V3_RULES_VERSIONS = previous.V3_RULES_VERSIONS | {FIXED_RULES_VERSION}
SEMANTIC_RULES_VERSIONS = previous.SEMANTIC_RULES_VERSIONS | {FIXED_RULES_VERSION}

FIXED_INSTRUCTIONS = (previous.FIXED_INSTRUCTIONS
    .replace(
        "서버가 확인한 수집 경계는 요청 문자가 아니며 구간을 접합해 새 구문을 만들지 않는다. 그 외 원문은 임의로 제거/변환하지 않는다. 이스케이프 개행은 실제 HTTP 경계가 아니다.",
        "서버가 확인한 수집 경계는 요청과 근거에서 제외한다. 다른 구간을 붙이거나 변환하지 않는다. 역할이 불명인 표기 자체로 요청 변조나 탐지 우회를 단정하지 않는다.",
    )
    .replace(
        "표준 기능이나 업무 데이터라는 설명과 분류가 맞는지 확인한다.",
        "JSON 값은 키와 요청 문맥에서 맡는 역할로 해석한다. 집계 함수(count(*))나 필터 구분자(|)가 있다는 사실만으로 방향을 정하지 않는다. 이 값을 공격 근거로 쓰려면 업무 값의 역할을 벗어나는 요청 동작이나 조작 정황을 설명한다.",
    )
    .replace(
        "received_tail_submitted=false면 조각 끝을 수신본 끝으로 보지 않는다.",
        "request_tail_submitted가 있으면 수집 경계 제외 후 요청 끝의 전달 여부로 사용한다. 그 외에는 received_tail_submitted를 따른다.",
    )
    .replace(
        "summary_ko는 동작과 보안 의미 1문장으로 판정 선언/확인 지시를 제외한다.",
        "summary_ko는 확인한 요청 동작과 요청 근거가 뒷받침하는 보안 의미를 1문장으로 쓴다. 판정 선언/확인 지시는 제외한다.",
    )
)


def build_role_instructions(policy_text):
    primary, verifier = previous.build_role_instructions(policy_text)
    return (FIXED_INSTRUCTIONS + primary.removeprefix(previous.FIXED_INSTRUCTIONS),
            FIXED_INSTRUCTIONS + verifier.removeprefix(previous.FIXED_INSTRUCTIONS))


BASE_INSTRUCTIONS = FIXED_INSTRUCTIONS + "\n\n" + DEFAULT_POLICY_TEXT
PRIMARY_INSTRUCTIONS, VERIFIER_INSTRUCTIONS = build_role_instructions(DEFAULT_POLICY_TEXT)
