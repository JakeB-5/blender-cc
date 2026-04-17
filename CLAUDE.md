# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 프로젝트 개요

Blender 플러그인과 MCP 서버를 결합하여, Claude가 Blender 내부에서 3D 모델링 작업(버텍스 생성, 메시 편집, 트랜스폼 등)을 직접 수행할 수 있도록 하는 브리지 시스템.

- **Blender Addon**: Blender가 실행될 때 자동 등록되어, 플러그인 활성화 시점에 내부 소켓 서버를 기동하고 Claude용 MCP 서버 설정을 주입.
- **MCP Server**: Claude ↔ Blender 브리지. MCP 도구 호출을 받아 Blender 내부 소켓 서버로 전달.
- **목표 워크플로우**: Blender 실행 → 플러그인 자동 활성화 → MCP 등록 → Claude가 MCP 도구로 3D 작업 수행.

## 아키텍처

### 2-프로세스 모델

```
Claude Code  <--MCP(stdio)-->  MCP Server (Node/Python)  <--TCP socket-->  Blender (bpy)
```

- **Blender 측 소켓 서버**: Blender 내부에서 `bpy.app.timers`를 사용해 메인 스레드에서만 `bpy` API를 호출해야 함. 별도 스레드에서 소켓을 수신하고, 실행은 타이머 콜백으로 큐잉.
- **MCP Server 측**: stdio MCP 트랜스포트로 Claude와 통신. 각 도구 호출을 JSON-RPC로 Blender 소켓에 전달하고 응답 대기.

### 스레딩 제약 (중요)

- `bpy` 모듈은 스레드-안전하지 않음. 반드시 Blender 메인 스레드에서만 호출.
- 소켓 서버 스레드에서는 요청을 큐에 쌓고, `bpy.app.timers.register(..., first_interval=0.01)`로 메인 스레드 디스패치.
- 결과는 `threading.Event` 또는 `asyncio.Future`로 소켓 스레드에 반환.

### MCP 주입 방식

플러그인 등록(`register()`) 시점:
1. 소켓 서버 기동 (기본 포트 예: 9876).
2. 사용자의 Claude MCP 설정(`~/.claude/mcp.json` 또는 프로젝트 `.mcp.json`)에 본 서버 항목을 추가/갱신.
3. 플러그인 해제(`unregister()`) 시 소켓 서버 종료 및 설정 원복.

### MCP 도구 표면

최소 도구 세트(초기 범위):
- `create_vertex(location: [x,y,z], mesh_name?)` — 새 메시 또는 기존 메시에 버텍스 추가.
- `create_primitive(type: cube|sphere|cylinder|plane, location, size)` — 기본 도형 생성.
- `transform_object(name, translate?, rotate?, scale?)` — 오브젝트 트랜스폼.
- `select_object(name)`, `delete_object(name)`, `list_objects()` — 씬 조회/조작.
- `execute_python(code)` — 에스케이프 해치(샌드박스 고려 필요).

## 디렉터리 구조 (의도)

```
blender-mcp/
├── addon/              # Blender addon (Python, bpy)
│   ├── __init__.py     # register()/unregister(), bl_info
│   ├── server.py       # 소켓 서버 + 메인 스레드 디스패처
│   ├── handlers/       # MCP 도구별 핸들러 (bpy 호출)
│   └── mcp_config.py   # Claude MCP 설정 주입/원복
├── mcp_server/         # MCP 서버 (stdio 트랜스포트)
│   ├── index.ts or main.py
│   └── tools/          # MCP 도구 정의 → 소켓 호출
├── tests/
└── scripts/            # 개발용 install/symlink 스크립트
```

구현 언어는 초기 결정 필요:
- Blender addon은 **Python 고정** (bpy 제약).
- MCP 서버는 **Python 또는 TypeScript** 선택지. Python이면 프로세스 간 일관성 ↑, TS면 `@modelcontextprotocol/sdk` 성숙도 ↑.

## 개발 명령

> 초기 스캐폴딩 전 단계. 아래는 구현 후 사용할 명령.

### Blender Addon 설치 (개발 중 심볼릭 링크 권장)

```bash
# macOS Blender addons 경로
BLENDER_ADDONS="$HOME/Library/Application Support/Blender/<ver>/scripts/addons"
ln -s "$(pwd)/addon" "$BLENDER_ADDONS/blender_mcp"
```

### MCP 서버 실행 (개발)

```bash
# Python
python -m mcp_server.main --socket 127.0.0.1:9876

# TypeScript
npm run dev
```

### 테스트

- Blender 없이도 실행 가능한 단위 테스트를 우선 작성 (소켓 프로토콜, MCP 도구 파싱).
- Blender 통합 테스트는 `blender --background --python tests/integration/*.py`로 헤드리스 실행.

## 개발 시 주의사항

- **Blender 버전 타깃**: 초기에는 Blender 4.x LTS 기준. `bl_info`의 `blender` 튜플과 실제 테스트 버전을 일치시킬 것.
- **소켓 프로토콜**: JSON-RPC 2.0 권장. 길이 프리픽스(`Content-Length:` 헤더) 또는 줄바꿈 구분 중 하나로 통일 후 문서화.
- **에러 전파**: Blender 메인 스레드에서 발생한 예외를 직렬화하여 MCP 응답에 포함. `bpy` 호출 실패 시 씬 상태가 부분 변경되었을 수 있으므로 언도 스택 복원 전략을 도구별로 명시.
- **실행 컨텍스트**: `bpy.ops.*`는 적절한 `context`(area/region) 없이는 실패하는 경우가 많음. `bpy.context.temp_override()`로 컨텍스트 명시 필요.
- **세션 격리**: 동일 머신에서 Blender 여러 인스턴스가 동시에 실행될 수 있음. 포트 충돌 방지(예: 랜덤 포트 + MCP 설정 동적 기록).
- **MCP 설정 원복**: addon 언로드 또는 Blender 크래시 시에도 `.mcp.json`이 깨진 항목으로 남지 않도록 원자적 쓰기 + 백업.

## Git 워크플로우

- 사용자 전역 정책: `dev`에서 브랜치, PR은 `dev` 타깃. 단 본 레포는 아직 초기화 전일 수 있음 — 최초 커밋/브랜치 정책은 별도 합의 후 결정.
