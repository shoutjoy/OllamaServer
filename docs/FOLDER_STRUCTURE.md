# 폴더 구성과 정리 내역

2026-12-09 기준으로 실행에 필요한 루트 파일은 유지하고, 개발 도구와 안내 문서만 용도별 폴더로 이동했습니다. 파일을 삭제하지 않았습니다.

| 위치 | 내용 |
| --- | --- |
| 루트 | 앱 소스 모듈, 기본 EXE, OS별 실행 스크립트, 의존성 목록 |
| `packaging/` | Windows/macOS/서버 빌드와 소스 배포 도구, 보조 런처 소스 |
| `tests/` | 자동 테스트와 `smoke_test.py` |
| `docs/` | Mac 실행 안내와 기능·개발 문서 |
| `dist/` | 플랫폼별 배포 산출물 |
| `dist/archive/` | 기존 중복 EXE 보관 |
| `.data/` | 소스 실행 설정·로그와 빌드 중간 결과 |
| `CHAT/`, `Icon/` | 웹 채팅과 아이콘 리소스 |

## 이동한 파일

- `MACOS.md` → `docs/MACOS.md`
- `build_exe.ps1` → `packaging/build_exe.ps1`
- `run_launcher.py` → `packaging/run_launcher.py`
- `smoke_test.py` → `tests/smoke_test.py`
- `Ollama_Park_Updated.exe` → `dist/archive/Ollama_Park_Updated.exe`
- `Ollama_Park.exe` → `dist/archive/Ollama_Park.exe`
- 통일 전 `Ollama_server.exe` → `dist/archive/Ollama_server.before-unification-20261209.exe`

루트에서 Windows EXE를 빌드하려면:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File packaging/build_exe.ps1
```

UI 스모크 검사는 루트에서 `python tests/smoke_test.py`로 실행합니다. 단위 테스트는 기존처럼 `python -m unittest discover -s tests`를 사용합니다.

Windows 실행 파일은 루트의 `Ollama_server.exe` 하나로 통일했습니다. 이전 `Ollama_Park.exe`는 `dist/archive/`에 보관합니다. Python 모듈과 런처는 상호 import와 실행 경로를 유지하기 위해 기존 위치에 둡니다. `.data`와 `__pycache__`도 실행·사용 중인 데이터를 건드리지 않기 위해 유지했습니다.

`dist/`는 Git에서 제외됩니다. 보관 EXE는 이 PC에만 남습니다. Windows 빌드는 `dist/windows/Ollama_server.exe`를 생성하고 루트의 같은 이름 EXE를 갱신합니다.
