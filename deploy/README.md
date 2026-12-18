# 설치와 운영

Linux/Bash 기준입니다. Windows에서는 WSL을 사용하세요. Docker Engine, Docker Compose 플러그인, Git과 Python 3가 필요합니다. GPU와 vLLM 서버는 별도로 준비합니다.

이 문서의 신규 설치 명령은 기존 DB가 없는 환경을 대상으로 합니다. 이미 설치했다면 [기존 설치 재배포](#기존-설치-재배포)부터 확인하세요.

## 소스와 환경 파일 준비

```bash
git clone --branch main https://github.com/nagix999/waf-ai-console.git
cd waf-ai-console
```

아래 함수를 같은 터미널에서 정의합니다. 관리자 비밀번호, 세션 비밀키와 암호화 키를 새로 만들어 환경 파일에만 기록합니다. 기존 파일은 덮어쓰지 않고 파일 권한은 `0600`으로 설정합니다.

```bash
create_waf_env() {
  python3 - "$@" <<'PY'
import base64
import os
import re
import secrets
import sys
from pathlib import Path

template, destination = sys.argv[1:]
content = Path(template).read_text(encoding="utf-8")
values = {
    "WAF_ADMIN_PASSWORD": secrets.token_urlsafe(32) + "Aa1!",
    "WAF_SESSION_SECRET": secrets.token_urlsafe(48),
    "WAF_DATA_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
}
for key, value in values.items():
    content, count = re.subn(r"(?m)^" + key + r"=.*$", key + "=" + value, content)
    if count != 1:
        raise SystemExit("Check template setting: " + key)
flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
with os.fdopen(os.open(destination, flags, 0o600), "w", encoding="utf-8") as output:
    output.write(content)
print("Environment file created; secret values were not printed.")
PY
}
```

환경 파일을 `source`로 실행하거나 내용을 로그에 출력하지 마세요. 관리자 비밀번호는 안전한 편집기로 확인합니다. 운영 환경에서는 개발용 비밀값을 재사용하지 않습니다.

## 로컬 실행

```bash
create_waf_env .env.example .env
docker compose up -d --build
docker compose ps
```

- 웹: <http://localhost:18080>
- Swagger: <http://localhost:8000/docs>
- 로그인: `.env`의 `WAF_ADMIN_USERNAME`과 `WAF_ADMIN_PASSWORD`
- 서비스 API 키: 기본 키는 없습니다. 로그인 후 **연동 → API 키**에서 발급합니다.

기본 `stub` 모드는 접수와 화면 확인용이며 실제 모델 판정이 아닙니다. 실제 분석은 `.env`의 `WAF_AGENT_MODE`를 `moduagent`로 변경하고 API와 두 worker를 함께 재생성합니다.

```bash
docker compose up -d --force-recreate api worker model-tester
```

이후 [모델 연결과 첫 테스트](#모델-연결과-첫-테스트)를 진행합니다. `stub` 모드라도 프로필 연결과 전체 검증은 실제 모델을 호출합니다.

18080 또는 8000 포트가 사용 중이면 `docker-compose.yml`의 호스트 쪽 포트를 변경하세요. `WAF_PUBLIC_ORIGIN`을 지정한다면 브라우저의 정확한 접속 주소와 맞춰야 합니다. 개발 Compose는 운영 배포용이 아닙니다.

## 신규 운영 설치

기존 서비스나 Gateway 코드를 변경하지 않고 독립 Docker Compose로 설치하는 방법입니다. DNS, TLS 인증서, HTTPS reverse proxy와 사내 방화벽 정책을 먼저 준비합니다. 이미지 빌드에는 베이스 이미지, PyPI와 npm 접근이 필요합니다.

### 1. 운영 환경 파일

위 함수를 정의한 터미널에서 새 운영 비밀값을 생성합니다.

```bash
create_waf_env .env.production.example .env.production
```

안전한 편집기로 다음 설정을 확인합니다.

| 설정 | 입력 내용 |
| --- | --- |
| `WAF_ADMIN_USERNAME`, `WAF_ADMIN_PASSWORD` | 운영 관리자 계정과 생성된 비밀번호 |
| `WAF_SESSION_SECRET`, `WAF_DATA_ENCRYPTION_KEY` | 생성된 운영 비밀값. 별도 안전한 위치에 백업 |
| `WAF_ENCRYPTION_KEY_VERSION` | 암호화 키 식별자. 기존 설치에서는 임의 변경 금지 |
| `WAF_PUBLIC_ORIGIN` | 실제 HTTPS 주소. 경로와 끝의 `/` 없이 입력 |
| `WAF_SESSION_HTTPS_ONLY` | `true` 유지 |
| `WAF_AGENT_MODE` | 실제 모델 분석은 `moduagent` |
| `WAF_WEB_PORT` | 호스트 reverse proxy가 연결할 로컬 포트. 기본 `18080` |
| `WAF_PRIVATE_SUBNET`, `WAF_PRIVATE_WEB_IP` | 기존 Docker, 사내망과 VPN 경로에 겹치지 않는 전용 사설망과 웹 컨테이너 IP |
| `WAF_TRUSTED_PROXY_IP` | 웹 컨테이너가 실제로 보는 승인된 프록시의 사설 IPv4 주소 |
| `WAF_BACKEND_IMAGE`, `WAF_FRONTEND_IMAGE` | 이번 소스로 빌드하거나 승인해 반입할 이미지의 고유 태그 |

독립 Compose에서는 `WAF_TEAM_PROJECT_*`와 `WAF_EDGE_*` 설정을 사용하지 않습니다. 컨테이너에서 보는 프록시 주소는 호스트의 `127.0.0.1`과 다를 수 있으므로 실제 네트워크 구성을 확인하세요.

### 2. HTTPS 프록시와 보안 정책

HTTPS 프록시는 `127.0.0.1:18080`으로 전달합니다. Host와 실제 접속 IP를 전달하되, 클라이언트가 보낸 전달 헤더를 그대로 이어 붙이지 않습니다. 다음은 승인된 HTTPS server 블록 안에 넣을 location 예시입니다. 포트를 변경했다면 `proxy_pass`도 맞추세요.

```nginx
location / {
    proxy_pass http://127.0.0.1:18080;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Host $http_host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header Forwarded "";
    proxy_read_timeout 660s;
    client_max_body_size 11m;
}
```

서버의 도메인, 인증서와 접근 제한은 별도로 설정합니다. 분석 원문, Cookie와 인증 헤더가 프록시 로그에 남지 않도록 로그 정책도 확인하세요.

저장소 루트에서 웹 컨테이너용 보안 정책을 생성하고 검사합니다.

```bash
python3 deploy/security/render_proxy.py --env-file .env.production
python3 deploy/security/render_proxy.py --env-file .env.production --check
```

### 3. 이미지와 DB

운영 Compose 파일은 단독으로 사용합니다. 개발 Compose와 합치면 개발용 공개 포트가 남을 수 있습니다.

먼저 `docker volume ls`에서 `waf-ai-console-production-data`가 기존 DB의 볼륨인지 확인합니다. 이미 있다면 신규 설치를 중단하고 기존 배포와 백업을 확인하세요. 볼륨을 삭제하거나 새 이름으로 우회하지 않습니다.

```bash
waf_compose() {
  docker compose --env-file .env.production -p waf-ai-console-prod \
    -f docker-compose.production.yml "$@"
}

waf_compose config --quiet
waf_compose build api waf-web
waf_compose run --rm --no-deps -T api alembic upgrade head
waf_compose run --rm --no-deps -T api alembic current
```

아래 `WAF_RUNTIME_IMAGE`에는 `.env.production`의 `WAF_BACKEND_IMAGE`와 동일한 태그를 넣습니다. 일회성 유지보수 컨테이너가 Nginx 정책과 사이트 설정의 읽기 권한만 준비합니다. DB와 암호화 키는 이 명령에 연결하지 않습니다.

```bash
WAF_RUNTIME_IMAGE=waf-ai-console-api:your-deployment-tag
docker run --rm --pull never --network none --user 0:0 \
  --mount "type=bind,source=$PWD/.local-deploy/production-security,target=/policy" \
  --mount "type=bind,source=$PWD/frontend/nginx.production.conf,target=/site.conf" \
  --entrypoint python "$WAF_RUNTIME_IMAGE" /opt/waf-web-config-permissions.py --prepare
python3 deploy/security/render_proxy.py --env-file .env.production --check
```

정책 폴더는 `0750`, 설정 파일은 `0640`으로 Nginx 그룹에만 읽기를 허용하고 manifest는 `0600`을 유지합니다. 정책을 다시 생성했다면 권한 준비도 다시 실행합니다. API와 worker는 UID/GID `10001`로 실행하며, 신규 데이터 볼륨은 이미지의 디렉터리 권한을 이어받습니다.

### 4. 시작과 접속 확인

```bash
waf_compose up -d --no-build --pull never api waf-web worker model-tester
waf_compose ps
```

브라우저에서 `WAF_PUBLIC_ORIGIN`의 HTTPS 주소로 접속합니다. 운영 모드의 `http://서버:18080` 직접 접속은 로그인 경로가 아닙니다. 접속이 거부되면 주소, TLS, 프록시 IP와 전달 헤더를 확인하고 Origin 검사를 끄지 마세요.

운영 API는 호스트의 8000 포트를 공개하지 않고 HTTPS 주소의 `/api/`로 사용합니다. 서비스 API 키는 관리자 화면에서 발급합니다.

### 폐쇄망 이미지 반입

승인된 빌드 환경에서 같은 소스의 이미지를 준비해 반입하고 `docker image load` 후 정확한 태그를 지정합니다. 이미지가 준비되어 있다면 위 빌드 명령을 생략하고 `--no-build --pull never`로 기동합니다. DB와 키를 이미지에 포함하지 마세요. PDF 생성에 운영용 Chromium 설치나 외부 다운로드는 필요하지 않습니다.

## 모델 연결과 첫 테스트

1. **연동 → vLLM 연결**에서 내부 추론 서버의 사설 IP와 포트를 허용합니다. 호스트명, 공인 IP와 loopback은 허용하지 않습니다.
2. **설정 → LLM 프로필**에서 공급자와 모델 ID를 등록하고 전체 기능 검증을 완료합니다. vLLM 주소 예시는 `http://10.0.0.10:8000/v1`입니다. OpenAI는 공식 HTTPS 주소와 외부 전송 승인이 필요합니다.
3. 테스트 설정에서 Primary, Verifier, 분석 지침, 입력 스키마와 파서를 선택합니다. 근거 정리를 사용할 경우 검증된 임베딩 모델과 유사도 기준도 지정합니다.
4. 가상 데이터로 단건 테스트를 실행하고 판정, 원문 연결과 실행 이력을 확인합니다.
5. 운영 적용 전에는 사람이 승인한 Ground Truth를 고정해 공식 테스트를 실행합니다. 결과와 변경 내용을 **운영 반영 검토**에서 확인한 뒤 관리자가 **운영에 반영**합니다.

OpenAI는 마스킹하지 않은 HTTP 원문과 Cookie를 외부로 전송하며 비용이 발생할 수 있습니다. 프로필 검증에도 비용이 발생하므로 승인된 데이터만 사용하세요. 내부 전용 데이터의 외부 전송이나 다른 공급자로의 자동 대체는 하지 않습니다.

### BGE-M3 근거 정리

1. 내부 BGE-M3 서버에서 1,024차원 벡터를 반환하는 OpenAI 호환 `/v1/embeddings`를 제공하고, 사설 IP와 포트를 **연동 → vLLM 연결**에 등록합니다.
2. **설정 → LLM 프로필 → 임베딩 모델**에서 이름, 내부 서버 주소와 모델 ID를 등록하고 **연결 검증**을 실행합니다. 예시 주소는 `http://10.0.0.10:8001/v1`, 기본 모델 ID는 `BAAI/bge-m3`입니다. 내부 서버가 인증을 요구하면 API 키를 입력합니다.
3. **기본 테스트 설정 → 근거 정리**에서 검증된 모델과 유사도 기준을 지정합니다. 기본 기준은 `0.85`입니다. 새 테스트를 실행할 때도 그 테스트에만 쓸 값을 선택할 수 있습니다.
4. 운영은 **운영 설정 → 운영 후보 설정**에서 변경할 모델과 기준을 선택해 공식 테스트를 진행합니다. 평가와 운영 반영 검토가 끝나면 관리자가 적용합니다. 운영과 테스트 기본값은 각각 관리합니다.

검증에 실패하면 모델 목록에 표시된 이유와 오류 코드를 확인합니다. 모델이나 경로를 찾을 수 없으면 해당 서버의 `/v1/embeddings` 지원 여부와 등록한 모델 ID를 확인하세요. vLLM의 `--served-model-name`에 이름을 여러 개 지정했다면, 임베딩 프로필에는 vLLM이 응답에 사용하는 첫 번째 이름을 등록합니다. [vLLM 모델 이름 설정](https://docs.vllm.ai/en/v0.26.0/cli/serve/)

새 후보는 연결 근거가 달라도 유사도 기준을 충족하면 같은 원문 위치와 분류에 대한 두 설명을 묶습니다. 양쪽에서 참조한 근거는 중복 없이 남습니다. 코드 배포만으로 기존 운영 설정이 바뀌지는 않습니다. 기존과 같은 모델과 기준을 사용하더라도 새 정리 방식을 운영에 적용하려면 4번 절차를 진행하세요.

대상이 있으면 근거 설명만 한 번에 내부 서버로 전달합니다. 설명에도 민감한 값이 들어갈 수 있습니다. 완료된 테스트와 운영 분석 상세에는 모델을 다시 호출하지 않고 저장된 유사도와 묶음 결과를 표시합니다. 운영에서는 과거 기록을 다시 계산할 수 없습니다. 과거 테스트의 수동 비교에는 임베딩 프로필의 기존 비교 설정이 적용되며 저장된 판정과 근거는 바뀌지 않습니다.

기존 설치는 `0036_test_embedding_config`로 마이그레이션합니다. 등록된 프로필과 승인된 운영 설정은 보존되며, 새 근거 정리 설정은 선택 후 접수한 분석부터 사용합니다. 모델 장애 시 기존 근거로 결과를 제공합니다.

## 기존 설치 재배포

```bash
bash scripts/redeploy.sh --check
bash scripts/redeploy.sh
```

기존 배포의 설정과 컨테이너를 확인하고 DB 백업과 사본 마이그레이션 검사를 거쳐 서비스를 기동합니다. 기존 컨테이너가 남아 있는 중지 상태도 지원하지만 누락된 서비스나 설정 불일치 등 안전 조건을 충족하지 않으면 중단합니다.

인자 없는 `scripts/deploy.sh`는 GitHub main 게시와 재배포를 함께 수행합니다. 신규 설치나 재배포만 하려는 경우에는 사용하지 마세요.

SQLite 쓰기 권한 복구가 필요하면 [복구 스크립트](../scripts/docker-compose.sh)의 대상 설정을 먼저 확인하세요. 이 스크립트는 기존 볼륨을 백업한 뒤 권한과 마이그레이션을 준비하며, 호스트 Python 설치 없이 컨테이너 안의 Python을 사용합니다.

## GitHub 업로드와 기여 기록

GitHub에 로그인하거나 push한 계정이 커밋 작성자를 결정하지는 않습니다. 기여 기록은 커밋의 작성자 이메일에 연결된 계정으로 집계됩니다. 다른 계정에 연결된 이메일로 작성했다면 push가 성공해도 원하는 계정에는 나타나지 않습니다.

두 업로드 경로는 사전 검사에서 실제 커밋 작성자와 업로드 브랜치를 보여줍니다. 이 검사는 네트워크에 연결하지 않으므로 이메일이 어느 GitHub 계정에 연결됐는지까지 확인하지는 않습니다.

```bash
# GitHub 업로드만 검사. Docker나 환경 파일이 필요하지 않음
bash scripts/github-upload.sh --check

# GitHub main 업로드와 이 서버의 재배포를 함께 검사
bash scripts/deploy.sh --check
```

GitHub **Settings → Emails**에 연결된 본인 이메일이나, 같은 화면에 표시되는 정확한 GitHub `noreply` 주소를 사용하세요. 저장소 소유자 이름만 보고 주소를 만들어 쓰지 않습니다. 기본 작성자는 해당 저장소의 Git 설정을 따르며 `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL`을 명시했다면 그 값도 반영합니다.

이번 실행에서만 작성자를 바꾸려면 다음 두 옵션을 함께 지정합니다. 두 옵션은 `scripts/deploy.sh`와 `python3 -I -B deploy/github_upload.py`에서도 동일하게 지원합니다. 아래 이름과 이메일은 본인 값으로 바꿔 입력합니다.

```bash
bash scripts/github-upload.sh --check \
  --author-name '본인 GitHub 사용자명' \
  --author-email 'GitHub에 연결된 본인 이메일'

bash scripts/github-upload.sh --branch main -m '변경 내용' \
  --author-name '본인 GitHub 사용자명' \
  --author-email 'GitHub에 연결된 본인 이메일'
```

옵션은 새 커밋의 작성자와 기록자에 모두 적용되며 Git 설정 파일을 수정하지 않습니다. 확인한 작성자를 실행 중 유지하고 새 커밋에도 같은 정보가 기록됐는지 확인한 후 업로드합니다. 이전 커밋의 작성자를 변경하거나 빈 커밋을 만들지는 않습니다.

계속 사용할 작성자는 `git config --local user.name`과 `git config --local user.email`로 이 저장소에만 설정할 수 있습니다. 별도 Git 디렉터리를 쓰는 기존 작업 환경에서는 일반 `.git`이 아니라 실제 메타데이터 경로에 `--git-dir`과 `--work-tree`를 지정해야 합니다. 전역 설정을 바꿀 필요는 없습니다.

업로드 전 다음 조건도 확인합니다.

- `github-upload.sh`는 기본적으로 현재 브랜치에 올립니다. 기본 브랜치에 반영되기 전에는 기여로 집계되지 않을 수 있으며 자동으로 main에 병합하지 않습니다. `deploy.sh`의 통합 배포 대상은 main입니다.
- 기본 브랜치 안내는 로컬의 remote HEAD를 참고합니다. GitHub에서 기본 브랜치를 변경했다면 서버 설정을 별도로 확인해야 합니다.
- fork에만 있는 커밋은 집계 대상이 아니며, 조건을 만족해도 반영에 최대 24시간 걸릴 수 있습니다.
- 과거 커밋의 이메일이 본인 소유이고 다른 계정과 충돌하지 않는다면 GitHub 계정에 그 이메일을 추가해 과거 기록을 연결할 수 있습니다. 이미 다른 계정에 연결된 이메일은 두 계정에 동시에 연결할 수 없습니다. 스크립트는 이메일 이동이나 과거 이력 재작성을 자동으로 수행하지 않습니다.

세부 조건은 GitHub의 [기여 기록 누락 안내](https://docs.github.com/en/account-and-profile/how-tos/contribution-settings/troubleshooting-missing-contributions)와 [커밋 이메일 설정 안내](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address)를 참고하세요.

## 데이터 보호와 장애 확인

- DB와 당시 암호화 키를 별도 안전한 위치에 함께 백업합니다. 키를 잃으면 원문을 복구할 수 없습니다.
- 환경 파일, 공급자 키와 서비스 API 키를 Git이나 일반 로그에 남기지 않습니다. payload와 Cookie도 로그에 기록하지 않습니다.
- 기존 환경 파일, 암호화 키와 볼륨 이름을 임의로 바꾸거나 `docker compose down -v`로 데이터를 삭제하지 않습니다.
- SQLite는 동일 호스트의 로컬 디스크에서 사용합니다. 여러 서버나 NFS/SMB로 DB 파일을 공유하지 않습니다.
- 일반 분석의 동시 처리 수는 운영과 테스트 각각 1~512건이며, 모델 서버별 동시 호출 수는 1~512회입니다. 기본값은 1이며 GPU, 메모리와 DB 부하를 측정해 단계적으로 조정합니다. 설정 상한이 검증된 처리량을 뜻하지 않습니다.
- 접속 문제는 정확한 서비스 주소와 프록시 정책을 먼저 확인합니다. 분석 문제는 해당 실행의 오류 코드, 단계별 시간과 재시도 이력으로 구분합니다. 원문이나 키를 일반 로그로 꺼내지 않습니다.

실행 상태에서 용도를 선택하면 현재 대기와 가장 오래 기다린 시간, 유효하거나 만료된 작업권, 최근 5분의 분당 분석 완료량을 볼 수 있습니다. 분당 완료량은 분석이 끝난 시각을 기준으로 집계하며 보류 판정도 포함합니다. 모델의 실제 실행 수와 결과 준비 시간은 별도의 지표입니다. `0037_analysis_completion_index`는 이 집계의 완료 시각 조회용 인덱스를 추가합니다. 기존 설치는 평소와 같은 백업 및 사본 마이그레이션 절차를 사용합니다.

SQLite 쓰기 잠금 때문에 작업 가져오기를 일시 중지한 경우 worker 기록에 `worker queue waiting reason=sqlite_lock`이 표시됩니다. 잠금 해제 후에는 `worker queue resumed`에서 재시도 횟수와 경과 시간을 확인할 수 있습니다. 실행 중인 작업은 유효한 작업권 안에서만 갱신을 다시 시도합니다. 작업권이 만료되면 이후에 선점한 worker가 이어서 처리합니다.

분석 요청은 기본 300초, 최대 600초까지 완료를 기다립니다. 기한 내 미완료는 `202`이며 서버 작업은 계속 진행합니다. 초기에는 모든 중간 프록시의 read timeout을 660초 이상, 클라이언트를 그보다 여유 있게 두고 실제 지연시간에 맞춰 조정하세요. 같은 이벤트와 동일한 입력의 재전송은 기존 분석을 확인하며, 실패한 작업을 자동으로 재실행하지 않습니다.

### 시간대와 API 연동

API, 워커, 웹 이미지를 모두 다시 빌드해 배포합니다. 시간대 변경에 별도 DB 변환이나 환경 파일 수정은 필요 없습니다.

- API 응답의 시스템 시각은 한국 시간으로 반환합니다. 예를 들어 기존 `2026-12-18T04:23:00Z`와 새 `2026-12-18T13:23:00+09:00`은 같은 시각입니다. 연동 시스템에서는 시차를 포함해 해석합니다. 기존에 9시간을 직접 더했다면 해당 처리를 제거합니다.
- 검색 시각에는 시간대를 포함합니다. URL에 직접 넣는 경우 `+09:00`의 더하기 기호를 `%2B`로 인코딩합니다. 기존 UTC 입력도 계속 사용할 수 있습니다.
- API와 워커의 로그 본문은 한국 시간으로 표시합니다. `docker logs --timestamps`가 로그 앞에 별도로 붙이는 시각과 HTTP Date 헤더는 UTC 기준입니다. 수집 원문과 저장된 모델 입출력의 시각은 변경하지 않습니다.

### 운영 분석 자동 삭제

기존 DB는 백업과 사본 검증 후 `0040_production_retention`까지 업그레이드하고 API, 워커와 웹을 함께 교체합니다. 마이그레이션은 설정, 실행 기록, 일별 통계, 중복 접수 방지 테이블과 참조 확인용 인덱스 3개를 추가합니다. 기존 분석과 설정은 유지됩니다. 자동 삭제는 기본적으로 꺼져 있습니다.

1. 관리자가 **설정 → 데이터 보관**에서 자동 삭제를 선택하고 기간과 실행 시각을 지정합니다. 기본값은 접수 후 30일, 통계는 접수일 기준 365일, 매일 03:00 KST입니다. 통계 기간은 상세 기간 이상이어야 합니다.
2. **삭제 대상 미리보기**에서 다음 실행 때 삭제할 건수와 보류 건수, 사본 수, 통계로도 남지 않을 건수를 확인합니다. 실행 시점에 대상이 달라질 수 있습니다. 확인 후 저장해야 첫 예약이 생깁니다. 확인은 10분 동안 유효합니다.
3. **최근 실행 기록**에서 소요 시간과 삭제 건수를 확인합니다. 자동 삭제를 끄고 저장하면 현재 처리 중인 묶음까지 완료한 뒤 중지합니다. 이미 삭제된 분석은 복구되지 않습니다.

기본 Compose의 분석 워커가 SQLite 파일에서 실행합니다. 별도 cron은 필요 없습니다. 워커가 중단되면 다시 시작할 때 미완료 작업을 이어서 처리하고 놓친 일정은 최근 시각을 기준으로 한 번 처리합니다. 평소 20건씩 처리하고 50ms 쉽니다. 대기 작업이 있으면 5건씩 처리하고 1초 쉽니다. 잠금 경합 시 양보하고, 그 밖의 오류는 현재 묶음의 통계 저장과 삭제를 함께 취소한 뒤 다음 일정에 재시도합니다.

진행 중인 분석, 근거 정리가 끝나지 않은 분석, 테스트나 남은 재실행에서 참조하는 분석은 보류합니다. 운영 원문과 판정, Agent 실행 정보, 참고 판정과 피드백 상세를 삭제하고 평가 데이터셋 사본의 원본 연결만 해제합니다. 테스트, 사본의 원문, 접근 감사 기록, 내려받은 파일과 DB 백업은 이 정책으로 삭제되지 않습니다. 별도 보관 기간을 설정하세요. 과거 백업을 복구할 때는 워커를 시작하기 전에 저장된 자동 삭제 설정과 실행 예정 시각을 확인하세요.

삭제 전에 접수일, 연동 키와 운영 버전별로 건수와 시간 분포를 집계합니다. 하루의 집계 구간은 한국 시간 오전 9시(UTC 자정)부터 다음 날 오전 9시 직전까지입니다. 홈은 보관 통계를 포함하고 상세 목록은 남은 분석만 보여 줍니다. 시작일의 일부만 집계할 수 없으면 다음 집계 구간의 시작부터 계산합니다. **삭제 후 남은 통계 보기**의 백분위 값은 시간 구간의 상한입니다. 자동 삭제된 이벤트의 재접수는 같은 연동에서 삭제 후 30일 동안 차단하며 기한이 지나면 중복 검사에 사용한 HMAC도 지웁니다.

SQLite의 삭제 공간은 재사용합니다. DB 파일이 즉시 줄어들지는 않으며 자동으로 `VACUUM`을 실행하지 않습니다. WAL과 백업, 스냅샷은 별도의 저장소 관리 대상입니다.

[프로젝트 소개로 돌아가기](../README.md)
