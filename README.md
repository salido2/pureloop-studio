# PureLoop Studio

Windows WASAPI Loopback 기반 무손실 시스템 사운드 녹음 및 구간 편집 스튜디오

## 주요 기능
- **무손실 시스템 사운드 캡처**: Windows WASAPI Loopback으로 PC 내부 출력 소리를 다이렉트 녹음 (`FLAC 24-bit` / `WAV 32-bit Float` / `WAV 24-bit PCM`)
- **실시간 모니터링**: 64-bar 스테레오 파형 및 L/R dBFS 피크 미터
- **연속 녹음 & 스마트 곡 분리**: Windows SMTC 미디어 세션 감지 및 무음/곡 전환 시 시퀀스 파일(`Track_001.flac`, `Track_002.flac`, ...) 자동 분리 저장
- **구간 편집기 (`✂ 편집`)**: 파형 드래그 선택, 선택 구간만 남기기, 중간 구간 삭제 후 미세 크로스페이드 이어붙이기, 다른 오디오 파일 이어붙이기, 실행 취소 및 저장
- **파일 관리**: 리스트 클릭 즉시 재생(파일 잠금 없음), 이름 변경, 삭제, 저장 폴더 열기

## 실행 방법
```powershell
python main.py
```
또는 `run.bat` 실행
