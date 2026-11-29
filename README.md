# WAF AI Console

WAF 로그를 분석해 정탐, 오탐, 판정 보류와 판단 근거를 제공하는 웹 콘솔입니다.
운영 로그 분석, 테스트 평가, 평가 데이터셋 관리와 모델 설정을 지원합니다.

## 목차

1. [주요 기능](#주요-기능)
2. [주요 화면](#주요-화면)
3. [시스템 구성](#시스템-구성)
4. [설치와 초기 설정](#설치와-초기-설정)
5. [API 연동](#api-연동)
6. [운영](#운영)
7. [개발](#개발)

## 주요 기능

| 기능 | 할 수 있는 일 |
| --- | --- |
| 로그 분석 | 정탐, 오탐과 보류 판정, 심각도, 요청 요약과 분석 이유 확인 |
| 근거 확인 | 공격 요청 근거, 정상 요청 근거와 참고 내용을 원문과 대조. 인코딩된 값의 변환 전후 확인 |
| 테스트와 평가 | 단건, 배치 파일과 평가 데이터셋 분석. 참고 판정 비교, 보류를 포함한 Confusion Matrix와 Accuracy, Precision, Recall, F1 확인 |
| 통계 | 시그니처, 회사와 WAF 조치 등 최대 3개 필드 조합 집계. 조건 필터와 과탐 및 미탐 사례 검색 |
| 평가 데이터 관리 | 분석 사례를 데이터셋에 복사하고 참고 판정 편집. 사람이 승인한 정답으로 공식 테스트 실행 |
| 분석 설정 | 역할별 LLM, 공통 분석 지침, 입력 스키마와 벤더별 파서 규칙 관리 |
| 결과 공유 | PDF 보고서, 검색 조건과 선택 필드를 반영한 Excel 다운로드 |
| 외부 연동 | Production/Test API 키, 이벤트 ID 기반 요청과 조회, 피드백 등록 및 기간별 집계 |

분석 상세에서는 판정과 근거를 입력 정보 옆에 놓고 확인합니다. 근거를 누르면 오른쪽 payload에서 연결된 발췌문을 강조합니다. API, 화면과 보고서는 같은 핵심 근거를 사용합니다.

AI 판정은 분석가의 검토를 돕기 위한 결과입니다. WAF의 허용과 차단을 정답으로 취급하지 않으며, WAF 정책을 자동 변경하지 않습니다. 판정 보류와 실행 실패도 구분합니다.

## 주요 화면

현재 웹 UI의 Light 테마입니다. 화면에는 가상 데이터를 사용했으며 실제 고객사 로그나 운영 성능을 나타내지 않습니다.

### 분석 상세

왼쪽에서 판정과 근거를 읽고 오른쪽에서 입력과 payload를 확인합니다.

![Light 테마 분석 상세: 판정과 근거, 입력 및 payload](assets/screenshots/analysis.png)

### 테스트 평가

참고 판정과 AI 판정을 비교하고, 보류를 포함한 행렬과 평가 지표를 확인합니다.
파란 셀은 판정 일치, 붉은 셀은 불일치를 나타냅니다.

![Light 테마 테스트 평가: Confusion Matrix와 평가 지표](assets/screenshots/evaluation.png)

### 통계 요약

시그니처, 회사와 WAF 조치별 판정 분포를 집계하고 참고 판정과 다른 사례를 찾습니다.

![Light 테마 통계 요약: 필드별 판정 집계와 필터](assets/screenshots/statistics.png)

### 파서 관리

벤더와 로그 형식별 규칙을 관리하고, 선택한 입력의 원문과 추출 결과를 비교합니다.

![Light 테마 파서 관리: 벤더별 규칙과 파싱 결과 비교](assets/screenshots/parser.png)

## 시스템 구성

웹이나 API가 접수한 작업을 DB에 저장하고 별도 worker가 처리합니다. 요청 연결이 끊겨도 이미 접수된 분석은 계속 진행합니다.

```mermaid
%%{init: {"theme":"base","fontFamily":"Arial, sans-serif","themeVariables":{"fontSize":"20px","lineColor":"#8294AD","primaryTextColor":"#172B4D","edgeLabelBackground":"#FFFFFF","clusterBkg":"#F7F9FC","clusterBorder":"#D9E2EF"},"flowchart":{"curve":"basis","nodeSpacing":48,"rankSpacing":36,"padding":18,"diagramPadding":24,"subGraphTitleMargin":{"top":0,"bottom":20},"wrappingWidth":280}}}%%
flowchart TB
    accTitle: WAF AI Console 서비스 구성
    accDescr: 관리자 웹과 로그 수집기가 API에 접수하고, SQLite 작업 큐를 통해 두 worker가 지정된 모델을 호출합니다. API와 worker는 같은 DB에 작업과 결과를 저장합니다.

    Web("관리자 웹<br/>분석과 평가"):::entry
    Client("로그 수집기<br/>서비스 API 연동"):::entry

    subgraph Console["WAF AI Console"]
        API("분석 API<br/>접수와 결과 조회"):::api
        DB[("SQLite WAL<br/>작업 큐와 분석 기록")]:::storage
        Worker("분석 worker<br/>Primary / Verifier<br/>근거 정리"):::worker
        Tester("모델 검증 worker<br/>연결 확인<br/>기능 검증"):::worker

        API --> DB
        DB --> Worker
        DB --> Tester
    end

    LLM("지정된 모델 프로필<br/>내부 vLLM 또는 OpenAI"):::llm

    Web --> API
    Client --> API
    Worker --> LLM
    Tester --> LLM

    classDef entry fill:#F0F5FF,stroke:#BDCEEC,color:#25446B,stroke-width:1.5px;
    classDef api fill:#3567D6,stroke:#2855B7,color:#FFFFFF,stroke-width:1.5px;
    classDef storage fill:#FFF7E8,stroke:#E5C78D,color:#72501B,stroke-width:1.5px;
    classDef worker fill:#ECF8F5,stroke:#A5D4C8,color:#245F52,stroke-width:1.5px;
    classDef llm fill:#F2EEFC,stroke:#C7B7E8,color:#58407D,stroke-width:1.5px;
    style Console fill:#F7F9FC,stroke:#D9E2EF,stroke-width:1.5px,rx:18,ry:18;
    linkStyle default stroke:#8294AD,stroke-width:2px;
```

| 구성 | 사용 기술 |
| --- | --- |
| Backend | FastAPI, SQLAlchemy, Alembic |
| Frontend | React, Vite, Tabulator |
| 작업과 저장 | SQLite WAL, 작업 선점과 lease 기반 복구 |
| AI 실행 | ModuAgent, 구조화 출력 검증과 교정 재시도 |
| 보고서 | Markdown, ReportLab PDF, Excel |
| 배포 | Docker Compose. vLLM과 GPU 서버는 별도 구성 |

분석은 입력 구조 확인과 디코딩 보조 정보 생성 후 Primary가 수행합니다. 정책 조건에 해당하면 Verifier가 같은 입력을 독립적으로 분석하며 Primary의 답변은 전달받지 않습니다. 서버가 두 결과를 결합하고, 설정된 경우 근거 정리 모델이 반복 설명의 대표를 선택합니다.

Verifier가 필요한 분석에서 검증이 실패하거나 판정이 다르면 최종 보류로 처리합니다. 근거 정리 모델은 판정과 심각도를 바꾸지 않습니다.

## 설치와 초기 설정

로컬 확인에는 Docker Engine, Docker Compose 플러그인, Git과 Python 3가 필요합니다. Linux/Bash 기준이며 Windows에서는 WSL을 사용합니다.

```bash
git clone --branch main https://github.com/nagix999/waf-ai-console.git
cd waf-ai-console
```

[설치 안내](deploy/README.md#소스와-환경-파일-준비)에 따라 비밀번호와 암호화 키가 포함된 `.env`를 생성한 뒤 실행합니다. 기존 환경 파일을 덮어쓰지 마세요.

```bash
docker compose up -d --build
docker compose ps
```

웹은 <http://localhost:18080>, Swagger는 <http://localhost:8000/docs>입니다. 로그인은 생성한 환경 파일의 관리자 계정을 사용합니다.

기본 `stub` 모드는 화면과 접수 확인용입니다. 실제 분석은 [모델 연결과 첫 테스트](deploy/README.md#모델-연결과-첫-테스트)에 따라 `moduagent` 모드와 검증된 LLM 프로필을 설정합니다. 프로필 검증은 `stub`에서도 실제 모델을 호출합니다.

운영에는 개발 Compose 대신 [신규 운영 설치 안내](deploy/README.md#신규-운영-설치)를 사용하세요. HTTPS, 프록시, 환경 파일과 볼륨 권한 준비 절차를 포함합니다. 폐쇄망은 승인된 빌드 환경에서 만든 이미지를 반입해 사용할 수 있으며, 운영용 Chromium 설치는 필요하지 않습니다.

## API 연동

**연동 → API 키**에서 Production 또는 Test 키를 발급하고 `X-API-Key` 헤더로 전달합니다. 기본 서비스 키는 없습니다.

| 목적 | 경로 |
| --- | --- |
| 분석 요청 | `POST /api/v1/analyses` |
| 이벤트 ID로 결과 조회 | `GET /api/v1/analyses/by-event?event_id=...` |
| 피드백 등록 | `POST /api/v1/reviews` |

분석 요청은 기본 300초 동안 완료를 기다리며 `wait_seconds`로 0~600초를 지정할 수 있습니다. 기한 내 미완료는 `202`를 반환하고 작업은 계속 진행합니다. 같은 이벤트와 동일한 입력의 재전송은 기존 분석을 확인합니다.

Test 키로 접수한 결과는 테스트에, Production 키로 접수한 결과는 운영 이력에 저장합니다. 키의 연동 범위 밖 분석이나 관리자 전용 원문 및 Agent 입출력은 조회할 수 없습니다.

상세 입력, 응답과 오류는 웹의 **연동 → Production API**, [API 정의서](backend/app/data/production_api.md), 실행 중인 API의 `/docs`와 `/openapi.json`에서 확인하세요.

## 운영

모델, 분석 지침, 입력 스키마와 파서의 운영 변경은 **공식 테스트 → 운영 반영 검토 → 운영에 반영** 순서로 적용합니다. 승인된 Ground Truth 평가와 관리자 검토가 필요하며 AI 분석 결과나 피드백을 정답으로 자동 사용하지 않습니다.

- HTTP payload와 Cookie는 마스킹하지 않습니다. 원문과 Agent 입출력을 암호화 저장하며 관리자 조회 이력을 남깁니다.
- 내부 vLLM은 등록한 사설 IP와 포트만 허용합니다. OpenAI는 공식 API와 명시적 외부 전송 승인이 필요하며 호출 비용이 발생할 수 있습니다.
- DB와 당시 암호화 키를 함께 안전하게 백업합니다. 키를 잃으면 원문을 복구할 수 없습니다.
- SQLite는 단일 호스트의 로컬 디스크에서 사용합니다. 여러 서버나 NFS/SMB로 DB 파일을 공유하지 않습니다.
- 처리 통계는 큐 대기와 실제 처리 경과 시간을 구분합니다. P50/P95/P99와 역할별 재시도, 출력량 및 추가 검증 사유도 확인할 수 있습니다.
- 실패 문항은 기존 이력을 보존하면서 재실행합니다. 동시 처리 수는 모델 서버와 DB 부하를 확인하며 조정합니다.

기존 설치의 재배포는 다음 명령을 사용합니다. DB 백업과 사본 마이그레이션 검사를 거칩니다.

```bash
bash scripts/redeploy.sh --check
bash scripts/redeploy.sh
```

`scripts/deploy.sh`는 GitHub 게시도 함께 수행하므로 재배포만 할 때 사용하지 마세요. [백업과 장애 확인](deploy/README.md#데이터-보호와-장애-확인), [기존 설치 재배포](deploy/README.md#기존-설치-재배포)에서 세부 절차를 확인할 수 있습니다.

## 개발

Python 3.12+와 Node.js 22+를 사용합니다. 테스트에는 가상 데이터만 사용하며 실제 모델 호출과 사내 데이터 전송은 별도 승인 후 수행합니다.

### Backend

```bash
cd backend
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
alembic upgrade head
pytest
```

### Frontend

```bash
cd frontend
npm ci
node --test --test-isolation=none src/*.test.mjs
npm run build
```

개발 서버는 Backend의 `uvicorn app.main:app --reload`와 Frontend의 `npm run dev`로 실행합니다. API와 worker를 함께 확인할 때는 Docker Compose를 사용합니다.

기술 문서: [Agent 처리 구조](backend/app/agent/README.md), [파서 정규화 계약](backend/app/data/parser_payload_v3.md), [시그니처 설명 관리](backend/app/data/signature_explanations.md), [아키텍처 설계 배경](WAF_AI_Analysis_Architecture_v0.1.md), [소스 코드 진단](deploy/sonarqube/README.md).

`backend/app`은 API와 분석 처리, `backend/alembic`은 DB migration, `frontend/src`는 웹 UI, `deploy`와 `scripts`는 배포 및 점검 도구입니다. 루트 `docs/`는 로컬 기록용이며 Git 추적에서 제외합니다.
