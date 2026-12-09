# Ollama_server 실행 및 빌드

`run.bat`과 동일한 관리자 앱(`app.py`)을 실행합니다. Ollama 엔진과 모델은 별도로 설치해야 합니다.

## Windows

`Ollama_server.exe`를 더블클릭합니다. Python 설치는 필요하지 않습니다.

다시 빌드하려면 프로젝트 루트에서:

```powershell
python -m pip install pyinstaller -r requirements-desktop.txt
python packaging/build_server.py
```

결과: `dist/windows/Ollama_server.exe`. 검증된 빌드 결과를 루트의 `Ollama_server.exe`에도 복사합니다. Windows 빌드 진입점 `packaging/build_exe.ps1`도 같은 빌드 도구를 실행합니다.

## macOS

`Ollama_server-macOS-source.zip`은 Python 소스 실행 패키지입니다. 압축을 풀고 폴더 전체를 보관하세요. Python 3.10 이상과 Tkinter가 필요합니다. python.org의 macOS Python 설치 프로그램을 사용할 수 있습니다.

압축을 푼 `Ollama_server` 폴더에서 최초 한 번:

```bash
python3 -m venv .venv
.venv/bin/python3 -m pip install -r requirements-desktop.txt
chmod +x Ollama_server.command
./Ollama_server.command
```

이후에는 `Ollama_server.command`를 더블클릭합니다.

Python을 별도로 설치하지 않아도 실행되는 `.app`은 **Mac에서** 빌드합니다:

```bash
.venv/bin/python3 -m pip install pyinstaller
.venv/bin/python3 packaging/build_server.py
```

결과: `dist/darwin/Ollama_server.app`. 빌드한 Python의 CPU 아키텍처에 맞게 생성되므로 Intel Mac과 Apple Silicon은 각각 빌드하세요. 개발자 인증서와 Apple 공증은 포함하지 않습니다.

## 아치 리눅스

`Ollama_server-ArchLinux-source.tar.gz`는 Python 소스 실행 패키지입니다. 압축을 푼 폴더 전체가 필요합니다. 그래픽 데스크톱 세션에서 실행하세요.

```bash
tar -xzf Ollama_server-ArchLinux-source.tar.gz
cd Ollama_server
sudo pacman -S --needed python tk
python -m venv .venv
.venv/bin/python -m pip install -r requirements-desktop.txt
chmod +x Ollama_server
./Ollama_server
```

Python을 포함한 독립 실행 파일은 **아치 리눅스에서** 빌드합니다:

```bash
.venv/bin/python -m pip install pyinstaller
.venv/bin/python packaging/build_server.py
./dist/linux/Ollama_server
```

결과: `dist/linux/Ollama_server`. 빌드한 컴퓨터의 CPU 아키텍처와 시스템 라이브러리에 영향을 받습니다. 다른 리눅스 배포판에서의 호환성은 별도 확인이 필요합니다.

## 제공 범위와 확인 상태

Windows에서 Windows EXE를 빌드합니다. macOS `.app`과 리눅스 ELF는 Windows에서 교차 빌드하지 않습니다. 두 소스 패키지는 실행 스크립트·앱 소스·아이콘·웹 채팅 리소스·네이티브 빌드 스크립트를 포함하며, 개인 설정·대화 기록·모델은 포함하지 않습니다. macOS와 아치 리눅스에서의 실제 실행은 해당 운영체제에서 확인해야 합니다.

2026-12-09 확인: Windows x64 EXE 빌드 및 앱 창 시작·응답 확인, 두 웹 채팅 HTML과 아이콘의 EXE 포함 여부 확인, 소스 압축 파일 구성·실행 권한·Python 및 셸 스크립트 문법 확인 완료. 전체 UI 검사(`smoke_test.py`)는 별도 임시 설정으로 실행했을 때 최소 창 크기에서 설치 입력란 표시를 검사하는 항목에서 실패했습니다. 해당 UI 코드는 이번 패키징 작업에서 수정하지 않았습니다. 실제 모델 생성과 macOS·아치 리눅스 실행은 검증하지 않았습니다.


## Windows 실행 파일 이름 통일 (2026-12-09)

루트의 실행 파일과 GitHub 배포 workflow를 `Ollama_server.exe`로 통일했습니다. `Ollama_Park.exe`와 교체 전 서버 EXE는 로컬 `dist/archive/`에 보관합니다. 이 폴더는 Git에서 제외됩니다. Windows 빌드 스크립트는 공통 Python 빌드 도구를 사용하며, 두 웹 채팅 HTML과 아이콘을 포함합니다. 새 EXE는 임시 파일로 복사한 뒤 루트 파일을 교체합니다.

기존 EXE로 Windows 자동 시작을 등록한 경우, 새 EXE에서 자동 시작을 껐다가 다시 켜서 등록 경로를 갱신하세요. 설정 및 대화 저장 위치 `%LOCALAPPDATA%/OllamaDesk`는 유지됩니다.

온라인 다운로드 이름은 변경 사항을 커밋·푸시하고 배포 workflow가 성공한 후 적용됩니다.

이름 통일 검증: EXE 내부 앱 진입점과 두 CHAT HTML 확인, 보관 파일 확인, 배포 파일명 및 체크섬 대상 확인, Python/PowerShell 문법 검사 완료. 전체 단위 테스트 149개 중 146개 통과, 2개 실패 및 1개 오류가 있었습니다. 미통과 항목은 채팅 설정 패널 높이, Lemonade CLI 임시 경로 대소문자 비교, 설치 프로세스 종료 검사입니다. 이 작업에서 관련 앱 동작은 수정하지 않았습니다.


## 서버가 꺼진 상태에서 설치 모델 조회 (2026-12-09)

`설치 목록 조회`와 설치 모델 팝업의 새로고침은 연결 거부 오류가 발생하면 설치된 엔진 서버를 시작한 뒤 목록을 다시 조회합니다. 이 과정에서 모델 선택, 다운로드, 모델 메모리 로딩은 하지 않습니다. Lemonade도 FLM 사전 로딩 없이 연결만 준비합니다. 엔진 미설치, 다른 서버 시작 작업 진행 중, 시간 초과 등은 해당 오류를 표시합니다. 앱을 켜는 것만으로 모델을 자동 로딩하지 않는 동작은 유지합니다.

검증: 연결 복구 관련 테스트 6개 및 기존 설치 모델 조회 테스트 5개 통과. 실제 로컬 Ollama 0.33.2에 연결하여 설치 모델 13개가 Tk 목록에 표시되고 로딩 중인 모델이 없는 것을 확인했습니다.
