# blender-mcp 구현 계획서

작성일: 2026-04-17
최종 갱신: 2026-04-17 (결정 포인트 확정 · Git 정책 반영)
상태: Approved · Phase 1 진입 준비

## 0. 검증된 배경지식

- **Blender 애드온 언어**: Python 전용 (`bpy` API). 대안 언어 없음 — C/C++ 바인딩은 Blender 본체 수준이며 애드온 레벨에서는 Python이 유일.
- **임베디드 Python** (Blender 버전별):
  - 4.2 LTS = Python 3.11.13
  - 5.1 = Python 3.13.9 (본 리포 개발/검증 환경, 2026-04-20 확인)
  - → 애드온 코드는 stdlib only + `from __future__ import annotations` 기반으로 3.11~3.13 모두 호환되도록 유지.
- **패키징 포맷**:
  - **신규(권장, 4.2+)**: Extensions 플랫폼 — `blender_manifest.toml`로 선언.
  - **구형(legacy, 여전히 동작)**: `bl_info` 딕셔너리를 `__init__.py`에 삽입.
  - → 본 프로젝트는 **`blender_manifest.toml`** 채택. `blender_version_min = "4.2.0"`을 하한으로 두고 5.x에서 실제 검증.
  - **validator 제약**: `[permissions]` 값은 한 항목당 **최대 64자**. 초과 시 `blender --command extension validate` 실패 (5.1에서 확인).
- **생명주기**:
  - `register()` / `unregister()` — 애드온 enable/disable 시 호출.
  - **종료 시**: 최신 Blender는 `bpy_atexit`로 정상 종료 시 `unregister()` 자동 호출. 단 **크래시 시 미호출**.
  - `atexit`는 **non-daemon 파이썬 스레드 종료까지 대기** → 소켓 서버 스레드는 `daemon=True` + `unregister()`에서 명시적 `shutdown()` 모두 구현 필요.
- **확장 데이터 경로**: `bpy.utils.extension_path_user(package, path=..., create=True)` — 업그레이드 시 보존되는 사용자 쓰기 가능 경로. 포트 파일 등 런타임 메타데이터 저장소로 사용.

## 1. 목표

Blender 플러그인과 MCP 서버를 결합하여, **Blender 실행 → 플러그인 자동 활성화 → Claude에 MCP 주입 → Claude가 3D 모델링 작업 수행**의 워크플로우를 구현한다.

### 성공 기준 (MVP)
- Blender에서 플러그인을 enable 하면 `~/.claude/mcp.json`(또는 프로젝트 `.mcp.json`)에 본 서버 항목이 자동 등록된다.
- Claude Code가 MCP 도구로 버텍스/프리미티브 생성, 오브젝트 조회/이동/삭제를 수행한다.
- 플러그인 disable 또는 Blender 종료 시 MCP 설정과 포트가 깔끔히 정리된다.

### 비목표 (v1)
- 렌더링/라이팅/머티리얼 고수준 제어
- UV 편집, 모디파이어 스택, 셰이더 노드 편집
- 멀티 유저/멀티 Blender 세션 고급 조정 (단일 세션 최우선)

## 2. 아키텍처

### 2.1 프로세스 토폴로지

```
┌──────────────┐    MCP (stdio)    ┌────────────────┐   TCP JSON-RPC   ┌───────────────────┐
│ Claude Code  │ ─────────────────▶│  mcp_server    │ ────────────────▶│ Blender addon     │
│              │ ◀──────────────── │  (Python)      │ ◀────────────────│ (bpy, 소켓 서버)  │
└──────────────┘                   └────────────────┘                  └───────────────────┘
```

- `mcp_server`는 Claude가 spawn하는 단명(short-lived) 프로세스. stdio 트랜스포트로 MCP 프레임 송수신.
- `blender addon`은 Blender 프로세스 내부에서 로컬 TCP 서버로 대기. 실제 `bpy` 호출은 메인 스레드에서만 수행.

### 2.2 스레딩 모델 (addon 측)

`bpy`는 스레드-안전하지 않으므로:

1. **수신 스레드**: `socketserver.ThreadingTCPServer`로 요청 수신, JSON-RPC 프레임 디코딩. 반드시 **`daemon_threads = True`** 설정.
2. **디스패치 큐**: `queue.Queue`에 `(request, response_future)` 푸시.
3. **메인 스레드 실행**: `bpy.app.timers.register(poll, first_interval=0.01, persistent=True)`로 큐 드레인 → 핸들러 호출 → `Future.set_result()`.
4. **응답 송신**: 수신 스레드가 Future를 await하여 소켓 write.

주의사항:
- `persistent=True`가 있어야 scene/file load 시에도 타이머가 살아남음.
- **`atexit` 함정**: Python의 `atexit`는 non-daemon 스레드 종료를 대기 → daemon 스레드 미지정 시 Blender 종료가 행(hang).
- **이중 안전장치**: daemon 플래그 + `unregister()`에서 `server.shutdown()` + `server.server_close()` 명시적 호출.

### 2.3 프로토콜

- **프레이밍**: LSP 스타일 `Content-Length: N\r\n\r\n<JSON>`
- **메시지**: JSON-RPC 2.0 (`id`, `method`, `params`, `result` | `error`)
- **메서드 이름**: MCP 도구 이름과 1:1 매핑 (`create_primitive`, `transform_object`, …)
- **에러 코드**: JSON-RPC 표준(-32700~-32603) + 애플리케이션 영역(-32000 이하)
  - `-32000`: bpy 실행 예외 (detail에 traceback)
  - `-32001`: 컨텍스트 오버라이드 실패
  - `-32002`: 타임아웃 (메인 스레드 디스패치 미처리)

### 2.4 MCP 주입 전략 (생명주기)

**원칙**: Blender 실행 → MCP 주입, Blender 종료 → MCP 제거. 크래시 시에도 다음 실행에서 깨끗한 상태로 복구.

#### register() — 애드온 enable 시
1. 사용 가능한 포트 탐색(기본 9876, 충돌 시 OS 할당).
2. 소켓 서버 기동 (daemon 스레드).
3. 런타임 메타 파일 기록: `bpy.utils.extension_path_user('blender_mcp', path='runtime.json', create=True)`에 `{pid, port, started_at}` 저장.
4. `~/.claude/mcp.json` 업데이트:
   - 기존 파일 읽기 → 백업(`mcp.json.bak.<timestamp>`) → `mcpServers["blender-mcp"]` 항목 add/replace → 원자적 쓰기(tmp 작성 후 `os.rename`).
   - 엔트리 예시:
     ```json
     {
       "mcpServers": {
         "blender-mcp": {
           "command": "python",
           "args": ["-m", "mcp_server", "--socket", "127.0.0.1:9876"]
         }
       }
     }
     ```
5. `atexit.register(_shutdown_fallback)` 등록 — `unregister()` 미호출 경로 대비.

#### unregister() — 애드온 disable / Blender 정상 종료 시
1. 소켓 서버 `shutdown()` + `server_close()` — 수신 스레드 정리.
2. 진행 중 요청 Future를 `-32000` 에러로 취소.
3. `~/.claude/mcp.json`에서 `mcpServers["blender-mcp"]` 항목 제거 (타 항목 보존) → 원자적 쓰기.
4. `runtime.json` 삭제.
5. 백업 파일(`mcp.json.bak.*`)은 사용자 복구용으로 7일간 보존 후 자가 청소.

#### 크래시/강제 종료 복구
- `register()` 시작 시 기존 `runtime.json` 발견하면: 저장된 `pid`가 살아있는지 `os.kill(pid, 0)` 으로 체크 → 죽은 PID면 stale로 판단, MCP 설정과 함께 청소 후 진행.
- `mcp_server` 기동 시: 소켓 연결 실패하면 stale 엔트리로 판단, MCP 설정 자가 정리 후 종료 (exit code 1).

**설정 경로 우선순위**:
- 기본: **사용자 `~/.claude/mcp.json`** (글로벌, 어느 프로젝트에서 Claude Code를 띄워도 Blender가 열려 있으면 사용 가능).
- 차후: 애드온 preferences에서 프로젝트별 `.mcp.json` 경로 옵션 노출.

### 2.5 실행 컨텍스트 이슈

많은 `bpy.ops.*`는 `area`/`region` 컨텍스트가 필요:
- 핸들러는 `bpy.context.temp_override(area=..., region=...)`을 감싸는 `with_viewport_context()` 헬퍼를 통해 실행.
- Blender가 백그라운드(`--background`)일 때는 일부 오퍼레이터가 실패함을 문서화.

## 3. 패키지 구조

```
blender-mcp/
├── pyproject.toml              # 단일 프로젝트, 두 모듈 모두 포함
├── README.md
├── PLAN.md                     # 본 문서
├── CLAUDE.md
├── .gitignore
├── .python-version             # 3.11 (Blender 4.2 임베디드 파이썬과 일치)
├── addon/
│   └── blender_mcp/
│       ├── blender_manifest.toml  # Extensions 플랫폼 메타데이터 (4.2+ 권장)
│       ├── __init__.py         # register/unregister, preferences, atexit 훅
│       ├── server.py           # ThreadingTCPServer(daemon=True) + 타이머 디스패처
│       ├── protocol.py         # Content-Length 프레이밍, JSON-RPC 인/디코드
│       ├── mcp_config.py       # ~/.claude/mcp.json 주입/원복/복구
│       ├── runtime_state.py    # extension_path_user 기반 runtime.json R/W
│       ├── context_utils.py    # temp_override 헬퍼
│       └── handlers/
│           ├── __init__.py     # 레지스트리 데코레이터
│           ├── primitives.py   # create_vertex, create_primitive
│           ├── transform.py    # transform_object
│           ├── scene.py        # list_objects, select_object, delete_object
│           └── execute.py      # execute_python (옵트인 preference)
├── mcp_server/
│   ├── __init__.py
│   ├── __main__.py             # python -m mcp_server
│   ├── main.py                 # MCP stdio 서버 (공식 `mcp` SDK)
│   ├── bridge.py               # Blender TCP 클라이언트 (재연결 포함)
│   └── tools.py                # MCP 도구 선언 + bridge 호출
├── tests/
│   ├── unit/
│   │   ├── test_protocol.py    # Content-Length/JSON-RPC 왕복
│   │   ├── test_mcp_config.py  # 주입/원복 (임시 HOME 픽스처)
│   │   └── test_bridge.py      # bridge 재연결/타임아웃
│   └── integration/
│       ├── phase3_lifecycle.py # Phase 3 생명주기 헤드리스 검증
│       └── test_roundtrip.py   # Phase 4 엔드투엔드 도구 시나리오
└── scripts/
    ├── verify_phase1.py        # Phase 1 구조/메타데이터 자동 검증
    ├── verify_phase2.sh        # Phase 2 프로토콜/브리지 통합 스모크
    ├── install_addon.sh        # Blender addons 경로에 심볼릭 링크
    └── uninstall_addon.sh
```

## 4. 도구 표면 (v1)

| 도구 | 파라미터 | 반환 | 비고 |
|---|---|---|---|
| `list_objects` | `filter?: string` | `{name, type, location}[]` | 씬 내 오브젝트 열람 |
| `get_object` | `name: string` | 상세 (verts count, bbox 등) | 읽기 전용 |
| `create_primitive` | `type: cube\|sphere\|cylinder\|plane`, `location`, `size?`, `name?` | `{name}` | `bpy.ops.mesh.primitive_*_add` |
| `create_vertex` | `location: [x,y,z]`, `mesh_name?` | `{mesh_name, vertex_index}` | 신규 메시 or 기존 메시에 추가 |
| `transform_object` | `name`, `translate?`, `rotate?`, `scale?` (각 `[x,y,z]`) | `{name, new_matrix}` | 절대 or 델타(flag로 구분) |
| `select_object` | `name`, `exclusive?: bool` | `{selected: string[]}` | |
| `delete_object` | `name` | `{deleted: true}` | |
| `execute_python` | `code: string` | `{stdout, result}` | **기본 비활성**, preference로 opt-in |

### 보안: `execute_python`
- addon preferences 체크박스 `Allow execute_python` (기본 False).
- 활성 시에도 실행 전 경고 로그. 환경 변수 `BLENDER_MCP_ALLOW_EXEC=1` 병행 요구.

## 5. Phase 분할

사용자 글로벌 CLAUDE.md 규칙: Phase당 최대 5파일, 각 Phase 완료 → 검증 → 승인 후 다음 진행.

### Phase 1 · 프로젝트 골격 (5파일)
1. `pyproject.toml` (mcp_server 의존성 `mcp>=…`)
2. `.gitignore`
3. `.python-version` (3.11)
4. `addon/blender_mcp/blender_manifest.toml` (Extensions 메타데이터)
5. `addon/blender_mcp/__init__.py` (빈 register/unregister + atexit 스텁)

#### 검증 장치
**자동 — `scripts/verify_phase1.py`** (stdlib만 사용, 종료 코드로 성공/실패):
- [ ] `blender_manifest.toml` TOML 파싱 성공 + 필수 키 존재: `schema_version`, `id`, `name`, `version`, `type`, `blender_version_min`, `maintainer`, `license`
- [ ] `schema_version == "1.0.0"`, `type == "add-on"`, `blender_version_min >= "4.2.0"`
- [ ] `__init__.py` AST 파싱 후 `register`/`unregister` 함수 심볼 존재
- [ ] `pyproject.toml`에 `mcp` 의존성 선언 + `requires-python = ">=3.11,<3.12"`
- [ ] `.python-version` 내용 == `3.11`
- [ ] 디렉터리 트리가 §3 구조와 일치

**수동**:
- [ ] `pip install -e .` 성공 → `python -c "import mcp_server"` 임포트 성공
- [ ] `blender --command extension validate addon/blender_mcp` 통과 (Blender 4.2+ CLI)

**통과 조건**: `python scripts/verify_phase1.py` exit 0 + Blender CLI 검증 통과.

### Phase 2 · 프로토콜 + 소켓 (5파일)
1. `addon/blender_mcp/protocol.py`
2. `addon/blender_mcp/server.py` (bpy 임포트는 `try/except ImportError`로 감싸 헤드리스 실행 허용)
3. `mcp_server/__main__.py`
4. `mcp_server/main.py`
5. `mcp_server/bridge.py`

#### 검증 장치
**자동 — `pytest tests/unit/ -k phase2`**:
- [ ] `test_protocol.py`
  - 인/디코드 왕복: 요청·응답·에러 3종 각각 encode→decode 후 동치
  - `Content-Length:` 헤더 대소문자/여분 공백 허용
  - 부분 프레임: 두 번에 걸쳐 들어온 바이트를 버퍼링 후 한 프레임으로 디코드
  - malformed JSON → `ParseError` (-32700) 매핑
  - 미완료 프레임(헤더만 수신) → `None` 반환, 예외 없음
- [ ] `test_bridge.py`
  - 서버 미기동 시 지수 백오프 재시도 후 최종 실패 → `ConnectionError`
  - 요청 타임아웃(2초) 경과 시 `-32002` 에러 반환
  - 응답 없이 소켓 FIN 수신 → 미해결 Future를 `-32000`으로 완료

**통합 — `scripts/verify_phase2.sh`** (Blender 없이 실행):
- [ ] `python -m addon.blender_mcp.server --headless --port 0` 기동 (bpy 미의존 모드, 포트 stdout 출력)
- [ ] `python -m mcp_server --socket 127.0.0.1:<port>` spawn
- [ ] MCP `initialize` 요청 왕복 성공 확인
- [ ] `ping` 메서드 10회 연속 호출, 응답 시간 모두 < 100ms, 에러 0건
- [ ] 서버 프로세스 종료 → 클라이언트가 clean하게 shutdown

**통과 조건**: pytest 녹색, 커버리지 `protocol.py` ≥ 85% / `bridge.py` ≥ 75%, 통합 스모크 종료 코드 0.

### Phase 3 · 핸들러 + MCP 주입 (5파일)
1. `addon/blender_mcp/handlers/__init__.py`
2. `addon/blender_mcp/handlers/primitives.py`
3. `addon/blender_mcp/handlers/scene.py`
4. `addon/blender_mcp/handlers/transform.py`
5. `addon/blender_mcp/mcp_config.py`

#### 검증 장치
**자동 — `pytest tests/unit/test_mcp_config.py`** (임시 HOME 픽스처):
- [ ] 빈 `mcp.json` 파일에 주입 → `mcpServers["blender-mcp"]` 존재 + 타 키 없음
- [ ] 기존 `mcpServers`에 다른 서버가 있는 파일에 주입 → 기존 엔트리 보존
- [ ] 주입 → 제거 왕복 → 원본과 바이트 단위 동일 (`hashlib.sha256` 비교, 백업 파일 제외)
- [ ] 원자적 쓰기: tmp 파일 존재 상태에서 프로세스 강제 종료 시뮬레이션 → 원본 손상 없음, tmp 파일만 잔존
- [ ] 백업 파일 생성 확인: `mcp.json.bak.<epoch>` 패턴으로 존재
- [ ] 주입 대상 파일이 없으면 생성 + 상위 디렉터리 자동 생성
- [ ] `runtime.json` R/W: 쓰기 → 읽기 → 필드(`pid`, `port`, `started_at`) 라운드트립

**통합 — `blender --background --python tests/integration/phase3_lifecycle.py`**:
- [ ] addon enable → `~/.claude/mcp.json`에 엔트리 + `runtime.json` 생성 확인
- [ ] `list_objects` 호출 → 기본 Cube 포함 결과
- [ ] `create_primitive("cube", [5,0,0], name="MCP_Cube")` → `bpy.data.objects["MCP_Cube"]` 존재 + 위치 검증
- [ ] `transform_object("MCP_Cube", translate=[1,0,0])` → 위치 `(6,0,0)` 검증
- [ ] `select_object("MCP_Cube", exclusive=True)` → `bpy.context.selected_objects`가 정확히 해당 오브젝트만
- [ ] `delete_object("MCP_Cube")` → `bpy.data.objects`에서 제거 확인
- [ ] addon disable → `mcp.json`에서 엔트리 제거 + `runtime.json` 삭제

**크래시 복구 시나리오**:
- [ ] `runtime.json`에 가짜 PID(`99999`) + 가짜 포트 기록 → `register()` 호출 → stale 감지 로그 + 자가 청소 후 신규 포트로 기동
- [ ] `.mcp.json`에 좀비 엔트리 남기고 Blender 미실행 상태에서 `python -m mcp_server --socket 127.0.0.1:9876` → 연결 실패 감지 후 엔트리 자가 제거 + exit 1

**통과 조건**: unit/통합/크래시 복구 3 계층 모두 녹색. 통합 테스트 로그에 `bpy` 예외 0건.

### Phase 4 · 마무리 (필요 파일만)
- `mcp_server/tools.py` 최종 도구 선언
- `addon/blender_mcp/context_utils.py`
- `addon/blender_mcp/handlers/execute.py` (opt-in)
- `scripts/install_addon.sh`, `scripts/uninstall_addon.sh`
- `tests/integration/test_roundtrip.py`

#### 검증 장치
**자동 — `pytest tests/integration/test_roundtrip.py`**:
- [ ] 모든 v1 도구 8종을 순차 호출하는 시나리오 (create → list → get → transform → select → delete)
- [ ] 각 도구의 에러 케이스: 존재하지 않는 오브젝트 이름 → `-32000` + traceback 포함
- [ ] `execute_python` 보안 게이트: opt-in 비활성 상태 호출 → `-32003` (권한 거부), 활성 + 환경변수 미설정 → 여전히 거부, 양쪽 모두 만족 → 허용
- [ ] `install_addon.sh` 2회 연속 실행 → idempotent (심볼릭 링크 교체, 에러 없음)
- [ ] `uninstall_addon.sh` → 링크/파일 잔존 없음 (`find` 결과 0 라인)

**수동 E2E 체크리스트** (사람 확인):
- [ ] 실제 Blender UI 띄우고 애드온 enable → 에러 다이얼로그 없음
- [ ] `~/.claude/mcp.json` 생성/갱신 확인 (diff로 변경 내역 검토)
- [ ] Claude Code에서 `list_objects` → JSON 응답 확인
- [ ] Claude Code에서 "Blender에 cube 하나 만들어줘" → UI 뷰포트에 큐브 출현 육안 확인
- [ ] Blender를 `kill -9`로 강제 종료 후 재실행 → 로그에 stale 복구 메시지 + 정상 동작
- [ ] `execute_python`으로 악성 시뮬레이션(`import os; os.system('...')`) → 거부되거나 허용 시 경고 로그 남음

**통과 조건**: 자동 테스트 전부 녹색 + 수동 E2E 6개 모두 체크 완료.

## 5.1 검증 자산 요약

| 자산 | 경로 | Phase | 용도 |
|---|---|---|---|
| `verify_phase1.py` | `scripts/verify_phase1.py` | 1 | 골격 파일/메타데이터 검증 |
| `verify_phase2.sh` | `scripts/verify_phase2.sh` | 2 | 프로토콜/브리지 통합 스모크 |
| `phase3_lifecycle.py` | `tests/integration/phase3_lifecycle.py` | 3 | Blender 헤드리스 생명주기 |
| `test_protocol.py` | `tests/unit/test_protocol.py` | 2 | 프로토콜 단위 |
| `test_bridge.py` | `tests/unit/test_bridge.py` | 2 | 브리지 단위 |
| `test_mcp_config.py` | `tests/unit/test_mcp_config.py` | 3 | 설정 주입/원복 단위 |
| `test_roundtrip.py` | `tests/integration/test_roundtrip.py` | 4 | 엔드투엔드 도구 시나리오 |

**검증 원칙**:
- 각 Phase는 다음 Phase로 넘어가기 전에 해당 자산이 **모두 녹색**이어야 함. 노란색(skipped) 허용하지 않음 — 환경 제약이면 별도 플래그로 명시.
- 자동 검증 실패는 Phase 진입 중단 사유. 수동 항목도 사용자 승인 없이 자동 통과 처리 금지.
- 실패한 검증은 **복구 커밋**으로 해결 후 재실행. "pre-existing"으로 치부 금지 (사용자 글로벌 CLAUDE.md 준수).

## 6. 결정 포인트 (확정)

인터뷰(2026-04-17)로 전 항목 확정.

| 항목 | 확정 | 근거 |
|---|---|---|
| Blender 버전 타깃 | **4.2 LTS (Python 3.11.13)** | LTS 장기 지원 + Extensions 플랫폼 정식 진입 버전 |
| 애드온 패키징 | **`blender_manifest.toml` (Extensions)** | 4.2+ 공식 권장, Extensions Platform 배포 용이 |
| MCP SDK | **공식 `mcp` PyPI SDK** | Anthropic 공식, stdio 트랜스포트 내장 |
| 패키지 매니저 | **`uv` + `pyproject.toml`** (mcp_server) / addon은 stdlib only | 빠른 해석, lock 지원. addon은 임베디드 Python 제약 |
| 포트 정책 | **기본 9876, 충돌 시 OS 할당** | 단일 인스턴스 디버깅 용이 + 다중 대응 |
| MCP 설정 경로 | **글로벌 `~/.claude/mcp.json` 우선** | Blender는 현재 프로젝트 개념 없음. 어느 곳에서 Claude Code 띄워도 동작 |
| 런타임 메타 저장소 | **`bpy.utils.extension_path_user`** | Extensions 공식 API, 업그레이드 보존 |
| `execute_python` 포함 여부 | **v1 포함, 기본 비활성** | preference + `BLENDER_MCP_ALLOW_EXEC=1` 이중 게이트 |
| 테스트 러너 | **`pytest`** | 픽스처/파라미터화 편의 |

### 6.1 Git 정책 (확정)

- **브랜치 전략**: `main` + `dev` 두 브랜치. `main`은 안정, `dev`는 통합. feature 브랜치는 `dev`에서 분기하고 PR은 `dev`로 타깃 (사용자 글로벌 CLAUDE.md 준수).
- **초기 커밋 순서**:
  1. Git 저장소 초기화 + `main`/`dev` 브랜치 생성.
  2. **첫 커밋**: `PLAN.md` + `CLAUDE.md`만. 승인된 계획을 기준점으로 고정.
  3. 이후 Phase 1 스캐폴드는 별도 커밋(들).
- **커밋 메시지**: 영문, 사용자 글로벌 CLAUDE.md의 Language Policy 준수.

## 7. 리스크

- **Blender 임베디드 Python**: 시스템 파이썬과 버전/패키지 분리됨. → 애드온은 **stdlib only** (결정). 외부 의존성은 mcp_server 측에만.
- **atexit 행(hang)**: non-daemon 스레드가 살아있으면 Blender 종료가 매달림. → 소켓 서버 `daemon=True` + `unregister()`의 명시적 shutdown 이중 안전장치.
- **`unregister()` 미호출**: 크래시/강제 종료 시 `bpy_atexit` 미실행 → `.mcp.json`에 죽은 항목 잔존. → `runtime.json`의 PID 헬스체크로 다음 실행 시 자가 정리. mcp_server 측도 소켓 연결 실패 시 스스로 엔트리 제거.
- **타이머 지연**: 0.01s 폴링 = 이론상 100Hz. 고빈도 호출 시 지연 누적 가능. 도구 설계상 배치/원자적 호출을 권장(문서화).
- **포트 경쟁**: 여러 Blender 동시 실행 시 동일 포트 바인드 실패. → addon이 OS 할당 포트를 `runtime.json` + MCP args에 동적 반영. 다중 인스턴스는 v2로 유보 (엔트리 명명 정책 재설계 필요).
- **Extensions 플랫폼 제약**: `blender_manifest.toml`의 permissions 선언 필수 — `network` 권한 명시해야 로컬 소켓 바인드 가능한지 4.2에서 확인 필요.
- **execute_python 남용**: opt-in preference + 환경 변수 병행 요구 + 모든 호출 로그.

## 8. 검증 전략

- **단위 테스트**: 프로토콜, MCP 설정 주입, bridge 재연결 (Blender 없이 실행 가능).
- **통합 테스트**: `blender --background --python tests/integration/*.py`로 헤드리스 시나리오.
- **수동 스모크**: 실 Blender UI에서 addon enable → Claude Code에서 MCP 도구 호출 → 씬 변화 육안 확인.
- **CI**: GitHub Actions에서 단위 테스트만 자동화 (Blender 설치는 비용↑). 통합은 로컬.

## 9. 다음 액션

1. ✅ **계획서 리뷰 및 §6 결정 포인트 확정 완료** (2026-04-17 인터뷰).
2. **Git 저장소 초기화** — `main`/`dev` 브랜치 생성, `PLAN.md` + `CLAUDE.md` 첫 커밋.
3. **Phase 1 스캐폴딩** — §5 Phase 1의 5파일 생성 + `scripts/verify_phase1.py` 녹색 확인.
4. Phase 1 검증 통과 → Phase 2 착수.

---
결정은 §6에 고정됨. 이후 변경이 필요하면 본 문서 수정 커밋으로 반영.
