# Project: MediaPlayer (로컬 동영상 · 오디오 · 이미지 전용 플레이어)

## 1. 프로젝트 개요 및 핵심 정체성
- **목적:** 로컬 환경의 동영상, 고음질 오디오, 이미지 파일을 빠르고 가볍게 재생·감상하는 데스크톱 전용 플레이어.
- **기술 스택:** Python 3.12+, PyQt6 (`QMediaPlayer`, `QGraphicsView`, `QSoundEffect`), `natsort`.
- **핵심 UI/UX 철학 (`UI_darkroom` + `UI_icon`):**
  - **Darkroom Filament v1.1 (Quiet Pro):** 92% 딥 차콜 모노크롬 위계(`#0E0F12` ~ `#1E2026`)와 8% Thermal Filament 스펙트럼(`#F6C453` 골드 · `#F06E35` 솔라 오렌지 · `#E5484D` 버밀리온 레드)을 적용하며, 순흑(`#000000`)·순백(`#FFFFFF`) 및 이모지 남용을 배제한다.
  - **단일 토큰 소스:** 모든 색상·폰트·간격·모션·QSS는 `theme.py`에서 단일 관리하며, 비-토큰 파일 내 raw HEX/rgba 및 인라인 `setStyleSheet` 하드코딩을 금지한다.
  - **앱 아이콘:** `UI_icon` Darkroom 어댑터 규격으로 전용 1:1 마스터 및 Windows `.ico`를 관리한다.
  - **핵심 사용성:** 프레임리스 윈도우, 마그네틱 스냅, 다중 창(`Ctrl+N`) 및 이 창만 듣기(`S`), 4대 이미지 전환 애니메이션(모서리 책장 넘기기 등), Windows 부팅 시 자동 실행 지원.

## 2. 엄격한 격리 및 금지 규칙 (Scope Isolation)
- **웹엔진 및 스트리밍 전면 배제:** `PyQt6-WebEngine`, `streamlink`, `yt-dlp`, 치지직/SOOP/유튜브 라이브 연동, 채팅 패널(`chat_panel`), 스트리머 즐겨찾기(`streamer_panel`), 그리드 분할(`Alt+1~4`) 관련 코드는 절대 포함하거나 추가하지 않는다.
- **상위/형제 폴더 간섭 금지 (읽기 참조만 예외):** 작업 범위는 오직 현재 `MediaPlayer/` 폴더 내부로만 제한한다. 상위 폴더(`../`)나 형제 폴더(`../MinimalPlayer/`)의 파일을 **수정하거나 삭제하지 않는다.** 단, 초기 기능 이관 및 참고를 위한 상위 루트 코드의 **읽기 전용(`read`) 참조는 허용**한다.

## 3. 코드 구조, 유지보수 및 검증 원칙
- 모듈화된 구조(`main.py`, `theme.py`, `storage.py`, `widgets.py`, `player_window.py`)를 유지하되, 불필요한 외부 의존성을 최소화하여 실행 속도와 빌드 용량을 가볍게 유지한다.
- 데이터 및 설정 파일(`assets/`, `settings.json`)은 실행 경로 기준 상대 경로로 안전하게 로드하고, 모든 파일 입출력은 `encoding="utf-8"`을 명시한다.
- **검증 명령:**
  - 단위·오프스크린 통합 테스트: `QT_QPA_PLATFORM=offscreen .venv\Scripts\python.exe -m unittest discover -s tests`
  - 기동 검증: `QT_QPA_PLATFORM=offscreen .venv\Scripts\python.exe main.py --test-mode`
