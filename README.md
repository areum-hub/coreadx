# COREADX

**Multi-Agent AI Engineering Platform | 멀티 에이전트 AI 엔지니어링 플랫폼**

COREADX는 서로 다른 전문 역할을 가진 AI 에이전트들이 협업하여 소프트웨어 개발 업무를 수행할 수 있도록 설계한 개인 연구·개발 프로젝트입니다.

기획, 설계, 업무 위임, 코드 작성, 테스트, 코드 수정, 버전 관리에 이르는 엔지니어링 과정을 하나의 플랫폼으로 통합하는 데 의의를 두었습니다. Hermes Agent를 수정한 프로그램이 아니라, Hermes 등을 실행 엔진으로 활용할 수 있도록 구성한 독립적인 로컬 관리 플랫폼입니다.

> v2.0.0 RC1 · 개발 성과 공개용 소스코드 · 로컬 중심의 실험적 프로젝트

## 개발 배경 및 목적

개별 AI 에이전트를 활용하는 것에서 나아가, 전문 역할을 가진 에이전트들이 업무를 분담하고 결과를 공유하는 소프트웨어 개발 환경을 구현하고자 했습니다.

- 에이전트별 역할과 업무 위임 체계 설계
- 프로젝트 맥락, 공유 지식 및 작업 이력 관리
- 코드 변경, 테스트, 수정안 생성 및 재검증 과정 연계
- 사용자 검토와 승인을 기반으로 한 실행 및 외부 게시 제어

완전한 무인 개발이나 상용 서비스 운영을 목표로 한 결과물이 아니라, AI와 소프트웨어 엔지니어링을 결합한 시스템을 직접 설계하고 구현하는 과정에 초점을 맞췄습니다.

## 시스템 아키텍처

```mermaid
flowchart TD
    U[사용자 검토 및 승인] --> S[COREADX Studio]
    S --> C[Local Core API]
    C --> A[Adrian / 업무 오케스트레이션]
    A --> B[전문 에이전트]
    C --> R[Runtime: Hermes, OpenAI, Ollama]
    C --> D[(SQLite: 프로젝트, 버전, 이벤트)]
    C --> M[공유 지식 및 로컬 검색]
    C --> W[Workspace]
    W --> T[Docker unittest 실행]
    T -->|실패| F[AI 수정안 / 사용자 검토]
    F --> W
    T -->|통과| Q[Quality Gate]
    Q --> G[Local Git / Draft PR]
```

COREADX Studio는 로컬 Core API를 통해 에이전트 실행, 프로젝트 상태, 작업 공간을 관리합니다. Core API는 기본적으로 루프백 주소에 바인딩되며, 모델 호출·파일 수정·코드 실행·외부 게시에는 사용자 검토 또는 승인 절차가 적용됩니다. 위 구성은 지원하는 업무 흐름을 나타내며, 무인 자동 실행을 의미하지 않습니다.

## 주요 기능

| 모듈 | 구현 내용 |
| --- | --- |
| Core & Studio | Python HTTP API, 웹 UI, Electron 데스크톱 셸, SQLite 기반 상태 관리 |
| Collaboration | 업무 인계 기록, 단계별 협업 메모 및 승인 버전 관리 |
| Workspace | 프로젝트별 텍스트 파일 관리, 수정 이력, 승인된 파일 스냅샷 내보내기 |
| Git & Review | 로컬 커밋 및 변경 비교, GitHub CLI 기반 승인된 브랜치 게시 및 Draft PR |
| Testing | 제한된 Linux Docker 환경에서 Python unittest 실행, 이미지 및 스냅샷 검증 |
| Memory & RAG | 한국어·영어 키워드 검색, 관련 지식 검색 및 승인된 참조 자료 전달 |
| Delegation | 모델 기반 업무 계획 제안, 의존성 검증 및 순차 실행 |
| Repair | Python 소스 파일 단위 수정안 생성, 변경 비교, 구문 검증 및 수동 재테스트 |
| Pipeline | 다음 작업 상태 자동 판단, 현재 파일의 테스트 결과에 따른 외부 게시 제어 |
| Operations & Security | 로컬 운영 진단, SQLite 무결성 검사 및 백업, 런타임 제어와 실행 모니터링 |

## 에이전트 구성

| 에이전트 | 역할 | 주요 업무 |
| --- | --- | --- |
| Adrian | CEO & Agent Orchestrator | 프로젝트 분석, 업무 위임 및 최종 검토 |
| Olivia | Product Manager | 요구사항 분석 및 제품 기획 |
| Chloe | UX/UI Designer | 사용자 경험 및 인터페이스 설계 |
| Daniel | Engineering Lead | 시스템 아키텍처 및 기술 설계 |
| Ethan | AI Engineer | AI 기능 및 소스코드 구현 제안 |
| Grace | QA Engineer | 품질 검토 및 테스트 설계 |
| Ryan | DevOps Engineer | 운영 환경 및 배포 계획 검토 |

에이전트 이름과 프로필 ID는 소프트웨어의 예제 역할 정의이며, 실제 인물 정보나 개인 Hermes 대화 기록이 아닙니다.

## 기술 스택

| 구분 | 기술 |
| --- | --- |
| Backend | Python (표준 라이브러리) |
| Database | SQLite |
| Frontend | HTML, CSS, JavaScript |
| Desktop | Node.js, Electron |
| AI Runtime | Hermes CLI, OpenAI Responses API, Ollama (선택적 연동) |
| Testing | Python unittest, Docker |
| Version Control | Git, GitHub CLI |
| Knowledge Retrieval | 로컬 키워드 기반 검색 |

실제 모델 인증 정보와 운영 데이터는 포함하지 않습니다.

## 저장소 구조

```text
app/
  *.cjs                 Electron 셸 및 데스크톱 테스트
  seed/
    core/               업무 오케스트레이션, 프로젝트 상태, 테스트, 수정, 파이프라인
    runtime/            실행 엔진 어댑터
    studio/alpha/       Studio 웹 인터페이스
    agents/             기본 예제 에이전트 역할 정의
    config/             기본 정책 및 플랫폼 메타데이터
    tests/              합성 데이터를 사용하는 Core 자동화 테스트
    docs/               모듈별 기술 문서
scripts/                독립 검증 유틸리티
docs/                   기술 검증 및 제한 사항
```

## 로컬 실행 (브라우저 Studio)

Python 3.12 이상과 Git이 필요합니다. 기존 Windows 패키지의 기준 Python 런타임은 3.14입니다. 운영 중인 작업 공간에서 이 공개 소스를 직접 실행하지 말고 별도의 데모 폴더를 사용하세요.

저장소 루트에서 PowerShell을 실행합니다.

```powershell
$demo = Join-Path $HOME 'Projects/COREADX-Demo'
if (Test-Path -LiteralPath $demo) { throw 'Choose a new demo directory.' }
New-Item -ItemType Directory -Path (Split-Path -Parent $demo) -Force | Out-Null
Copy-Item -LiteralPath './app/seed' -Destination $demo -Recurse
Set-Location -LiteralPath $demo
python -X utf8 -m core.api_server --no-browser --port 8766
```

브라우저에서 `http://127.0.0.1:8766/`에 접속합니다. 실행 중인 업무가 없을 때 `Ctrl+C`로 종료할 수 있습니다. 기존 설치와 구분하기 위해 별도 포트와 폴더를 사용하며, 동일한 작업 공간이나 데이터베이스를 공유하지 않습니다.

초기 Studio 화면은 AI 모델 호출 없이 확인할 수 있습니다. 기본 보안 정책은 Hermes 호환 모드이며 실행 전 사용자의 확인이 필요합니다. 텍스트 전용 런타임을 실험하려면 데모 폴더의 `config/security_v09.json`에서 `mode`를 `direct-text-only`로 설정하고, 사용할 런타임을 별도로 구성합니다. 모델 호출에는 승인된 프로젝트 내용의 전송 및 비용이 발생할 수 있습니다. 자세한 내용은 [런타임 문서](app/seed/docs/runtime_v08.md)와 [보안 문서](app/seed/docs/security_v09.md)를 참고하세요.

Electron 셸 소스는 구조 검토를 위해 제공하며, 바로 실행할 수 있는 데스크톱 설치 프로그램은 포함하지 않습니다. Windows 설치 파일, 내장 Python 배포본, 개인별 업데이트 스크립트 및 실제 운영 작업 공간은 공개 범위에서 제외했습니다.

## 개발 과정

| 버전 | 개발 내용 |
| --- | --- |
| v0.x | 로컬 실행 엔진, Core API, 데스크톱 셸, 공유 지식, 업무 흐름 및 보안 기반 구축 |
| v1.0–1.4 | Windows 출시 후보, 에이전트 협업, 작업 공간, Git 연동 및 제한된 테스트 환경 |
| v1.5–1.7 | 로컬 지식 검색, 동적 업무 위임, 사용자 검토 기반 코드 수정 |
| v1.8–1.9 | 통합 엔지니어링 파이프라인, 품질 검증 및 운영 안정화 |
| v2.0 RC1 | 전체 모듈 통합 및 데스크톱 출시 후보 구성 |

## 테스트 및 검증

공개용 소스 기준으로 개발 환경에서 Core 테스트 108개와 데스크톱 테스트 9개, 총 117개 자동화 테스트를 통과했습니다. SQLite와 로컬 Git은 실제 구현을 사용했으며, 외부 AI 모델·Docker·GitHub 연동은 모의 환경을 사용해 검증했습니다.

Python과 Node.js가 설치된 환경에서 저장소 루트 기준으로 실행합니다.

```powershell
python -X utf8 scripts/verify.py
```

임시 복사본을 이용하므로 실제 운영 데이터를 사용하지 않으며, 외부 모델 호출·GitHub 게시·Docker 실행을 수행하지 않습니다. Git 미설치 환경에서는 일부 테스트가 생략될 수 있습니다.

검증 범위와 제한 사항은 [VALIDATION.md](docs/VALIDATION.md)를 참고하세요.

## 공개 범위 및 개인정보 보호

본 저장소는 실제 운영 폴더가 아닌 개발 기준 소스의 별도 공개용 복사본입니다. 플랫폼 소스코드, 기본 예제 설정, 기술 문서 및 자동화 테스트만 포함하며 다음 항목은 제외했습니다.

- 개인 환경 설정, 실제 에이전트 기억 및 대화 기록
- API 키, 인증 정보 및 사용자 프로필
- 프로젝트 데이터, 데이터베이스, 실행 로그 및 백업
- 실제 작업 결과물, 화면 캡처, 개인별 업데이트 정보
- 설치 프로그램 및 이전 Git 커밋 이력

실제 운영 중 생성되는 파일은 공개 저장소 외부에서 관리해야 합니다. 자세한 내용은 [SECURITY.md](SECURITY.md)를 참고하세요.

## 현재 상태 및 제한 사항

COREADX는 사용자 승인 기반의 개인 연구·개발 프로젝트입니다. 완전한 자율 개발, 상용 운영 환경, 다중 사용자 인증 또는 검증된 보안 샌드박스를 제공한다고 주장하지 않습니다. Hermes 호환 모드는 기존 도구 권한을 유지할 수 있으며, Docker 실행 제한이 완전한 격리를 보장하지는 않습니다. RAG는 벡터 임베딩이 아닌 키워드 기반 검색입니다. 실제 모델 응답, 컨테이너 격리, Windows UI 및 외부 배포 동작은 별도의 실환경 검증이 필요합니다.

이 공개본에는 별도의 재사용 라이선스를 지정하지 않았습니다. 외부 소프트웨어에는 각 소프트웨어의 이용 조건이 적용되며, 제3자 바이너리는 재배포하지 않습니다.
