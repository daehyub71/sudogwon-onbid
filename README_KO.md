[English](README.md) · 한국어

# sudogwon-onbid

수도권(서울·경기·인천) 온비드 부동산 공매 물건을 평일마다 모아 좌표를 붙이고, 정적 JSON 피드로 내보내는 프로젝트다. 데이터베이스와 서버는 없다.

- **추천·평가 없음.** 피드는 사실만 싣는다. 파생값은 최저가율 하나이며 계산식은 `최저입찰가 ÷ 감정가`다.
- 맥의 launchd가 평일 08:30에 돈다. 맥이 꺼져 있으면 그날은 건너뛰고 직전 피드가 남는다.

## 피드

피드는 `data` 브랜치에 있다. 매번 덮어쓰며 커밋은 1개만 남는다.

- `https://raw.githubusercontent.com/daehyub71/sudogwon-onbid/data/items.json` — 물건 배열
- `https://raw.githubusercontent.com/daehyub71/sudogwon-onbid/data/meta.json` — 생성 시각, 시도별·좌표 수준별 건수, 출처 표기

`items.json`의 열 (SPEC §6):

| 열 | 뜻 |
|---|---|
| `id` | 물건관리번호 + 공매조건번호 (고유) |
| `nm` | 물건명 (끝의 소유·지분 설명 구절은 잘라 낸다) |
| `sd` · `sgg` · `emd` | 시도 · 시군구 · 읍면동 |
| `lat` · `lng` | WGS84 좌표, 소수 5자리 |
| `geo` | 좌표 수준: `building` / `approx` / `none` |
| `use` | 용도 중분류 이름 |
| `prpt` | 재산 유형 이름 |
| `apr` | 감정가(원), 없을 수 있다 |
| `min` | 최저입찰가(원), 없을 수 있다 |
| `mint` | 최저입찰가 원문 글자 — 숫자가 아닐 때만 (예: "비공개") |
| `rate` | 최저가율 = `min ÷ apr`, 없을 수 있다 |
| `fail` | 유찰 횟수 |
| `stat` | 입찰 상태 이름 |
| `bs` · `be` | 입찰 시작 · 마감, 정해지지 않았으면 없다 |
| `pv` | 수의계약 가능 여부 |
| `url` | 온비드 원문 링크, 없을 수 있다 |
| `seen` | 처음 본 날 |

### 좌표 수준

- `building` — 지번 또는 도로명 주소 + 건물번호로 찾은 건물의 중심점이다.
- `approx` — 건물을 찾지 못해 같은 법정동(없으면 시군구)의 건물 중심점 중앙값에 둔 것이다. 건물 위치가 아니다.
- `none` — 좌표가 없다.

현재 비율 (`docs/MEASURE.md` §8, 2026-12-03): 전체 물건 중 building 86.2%, 토지를 뺀 물건에서 96.1%, none 0%.

## 데이터 출처와 표기

- 공매 데이터: 한국자산관리공사 온비드, 공공데이터포털(data.go.kr) 경유.
- 주소 데이터: 행정안전부 주소정보 내비게이션용DB.
- 주소 DB 원본과 지번→좌표 색인은 **저장소에 없다**. 직접 쓰려면 각자 신청해 받아야 한다.
- 행정구역 개편으로 온비드에는 옛 이름이 남아 있을 수 있어, 일부 좌표가 어긋날 수 있다. 같은 지번에 건물이 여럿이면 건물관리번호가 가장 작은 것을 고른다(재현은 되지만 큰 단지는 부속동에 붙을 수 있다).
- 공식 자료가 아니다. 판단 전에 온비드 원문을 확인하라.

## 직접 돌리는 법

Python 3.11 이상이 필요하다.

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env        # ONBID_SERVICE_KEY, ADDR_DB_DIR 을 넣고, 메일을 쓰면 메일 항목도 넣는다
python -m feed.addr_index build <주소DB 폴더> 2026-11   # 주소 DB 기준 달 YYYY-MM
python -m feed.run          # 수집 · 정규화 · 좌표 · 피드 내보내기 · 변경 기록
scripts/verify.sh           # ruff · mypy · pytest
```

`.env`는 git에 올리지 않는다. 크기 급증·실패 알림 메일은 `.env`의 Gmail 설정을 쓴다.

## 예약 실행 (launchd)

`scripts/launchd/com.sudogwon-onbid.daily.plist`가 평일 08:30에 `scripts/daily_update.sh`를 실행한다. 스크립트 순서는 다음과 같다.

1. 잠금(`.daily.lock`)을 잡는다. 주말이거나 다른 실행이 돌고 있으면 건너뛴다.
2. `main`이 아니거나 추적 파일에 커밋 안 된 변경이 있으면 건너뛴다.
3. `main`을 받고(빨리 감기만) `feed.run`을 돌린다.
4. 바뀐 `history/` 파일만 `main`에 커밋한다.
5. `items.json`·`meta.json` 두 파일만 든 부모 없는 커밋 하나를 `data` 브랜치에 만들고, 두 브랜치를 푸시한다.

로그는 `logs/daily-YYYY-MM-DD.log`에 남는다.

설치는 도우미 스크립트로 한다. 저장소의 절대 경로를 채운 사본을 `~/Library/LaunchAgents/com.sudogwon-onbid.daily.plist`에 쓰고, `plutil -lint`로 검사하고, `launchctl` 명령을 보여 준다(실행하지는 않는다):

```bash
scripts/install_launchd.sh          # 사본 만들기 · 검사 · launchctl 명령 출력
scripts/install_launchd.sh --load   # 위와 같고, launchctl 로 등록까지 한다
```

저장소의 plist에는 `__ROOT__` 자리표시가 있어 개인 경로가 올라가지 않는다.

## 폴더 구조

```
feed/           파이프라인 코드 (수집 · 정규화 · 좌표 · 내보내기 · 알림)
scripts/        daily_update.sh, verify.sh, launchd plist
tests/          pytest (예약 스크립트는 임시 git 저장소로 시험한다)
history/        YYYY-MM.csv 변경 기록, sizes.csv (main 브랜치)
data/           피드 산출물과 상태 — main에 올리지 않는다 (무시 목록)
docs/           SPEC · PLAN · TASKS · MEASURE
```

## 한계

- 좌표는 근사이며, 위에서 말한 이유로 어긋날 수 있다. 피드는 공식 자료가 아니다.
- 평일에 맥이 꺼져 있으면 그날은 건너뛴다.
- 잠금 폴더에는 실행 pid와 시작 시각이 적힌다. 그 pid가 살아 있고 6시간 안일 때만 실행을 건너뛰고, 죽었거나 6시간이 넘었으면 지우고 실행을 계속한다.
- 물건명·키 값은 README나 로그에 쓰지 않는다.

## 라이선스

코드는 [MIT 라이선스](LICENSE)를 따릅니다. 피드 데이터(`data` 브랜치)는 이 라이선스와 별개로, 출처(한국자산관리공사 온비드 · 공공데이터포털, 행정안전부 주소정보)의 이용 조건을 따릅니다.
