# 수도권 공매 물건 피드 — 개발 계획서 (PLAN)

**버전**: 0.6 (M5 세부 — 2026-12-03) · **작성일**: 2026-11-29 · **기준 SPEC**: v1.5

---

## 1. 흐름

```
온비드 물건목록 API ─┐
(시도 3 × 수의계약 Y·N) │
                      ▼
                 수집(collect) ──► 정규화(normalize) ──► 좌표(geocode) ──► 검사(check) ──► 내보내기(publish)
                                                          ▲                                  │
행정안전부 주소 DB ──► 색인 만들기(월 1회, 저장소 밖) ─────┘                    data 브랜치 items.json · meta.json
                                                                              main 브랜치 history/YYYY-MM.csv
```

어느 단계든 실패하면 내보내지 않는다. 직전 피드가 그대로 남는다.

## 2. 모듈

| 모듈 | 책임 | 순수 함수 여부 |
|---|---|---|
| `feed/onbid_client.py` | 호출 · 재시도 · 응답 봉투 두 종류 해석 · 페이지 순회 | 해석은 순수, 호출만 I/O |
| `feed/normalize.py` | 금액 · 날짜 · 상태 · 최저가율 · 원문 링크 · 주소 조각(PNU, 법정동, 본번·부번) | 순수 |
| `feed/coords.py` | UTM-K(ITRF2000·GRS80) → WGS84 변환 | 순수 |
| `feed/addr_index.py` | 주소 DB 원본 → 수도권 색인(SQLite, 저장소 밖) 만들기 · 지번으로 찾기 | 찾기는 순수에 가깝다 |
| `feed/geocode.py` | 맞추기 사다리(PNU → 지번 주소 → 도로명+건물번호 → 법정동 중심 → 시군구 중심) · 좌표 수준 표시 | 순수(색인 조회를 주입) |
| `feed/diff.py` | 직전 피드와 견줘 새로 나옴 · 바뀜 · 종료 추정 줄 만들기 | 순수 |
| `feed/check.py` | 스키마 · 중복 · 범위 · 건수 급감 검사 | 순수 |
| `feed/publish.py` | 피드 파일 쓰기(정렬 고정) · 변경 기록 덧붙이기 | 파일 I/O |
| `feed/watch.py` | 크기 재기(피드 · 변경 기록 · `.git`) · 직전 실행과 견줘 급증 판정 · 기록 줄 만들기 (F6) | 판정은 순수 |
| `feed/mailer.py` | 알림 메일 보내기(`smtplib`) · 하루 한 번 제한 · 실패해도 예외를 밖으로 내지 않음 | I/O |
| `feed/run.py` | 한 번 실행의 순서 묶기 · 요약 한 줄 출력 | 조립 |
| `scripts/daily_update.sh` | launchd 진입점 — 잠금 · pull · 실행 · 검증 · `data` 브랜치 덮어쓰기 · 푸시 | 셸 |
| `scripts/verify.sh` | ruff · mypy · pytest · 피드 검사를 한 번에, 단계별 한 줄 요약 | 셸 |

**M3 세부(v0.4.1, 11-29)** — 좌표 단계는 함수로 주입한다(M2 전에는 전부 `none`을 돌려주는 자리표시). 실행 폴더 `data/feed/`(커밋 안 함)에 `items.json` · `meta.json`을 임시 파일로 쓴 뒤 바꿔치기한다 — M4의 `daily_update.sh`가 이것을 `data` 브랜치로 올린다. 변경 기록 `history/YYYY-MM.csv` 열은 `date,kind,id,field,old,new`(kind: `new` · `changed` · `ended`). 직전 피드가 없는 첫 실행은 변경 기록을 남기지 않는다. 크기 기록은 `history/sizes.csv`(하루 한 줄). 알림을 보낸 기록은 `data/state/alerts_sent.json`(커밋 안 함). 피드 줄에서 값이 없는 열은 뺀다.

색인은 SQLite(표준 라이브러리 `sqlite3`)로 둔다 — 수도권 건물이 수백만 줄이라 메모리 사전보다 낫고, 새 의존성이 없다.

**M2 세부(v0.5, 12-03 — SPEC v1.3)**
- 색인 `~/.cache/sudogwon-onbid/addr_index.sqlite`(저장소 밖). `python -m feed.addr_index build <주소DB 폴더> <기준월 YYYY-MM>` 로 월 1회 만든다(임시 파일에 쓴 뒤 바꿔치기). 표: `lot(code, san, bon, bu, bmn)` · `bld(bmn, x, y)`(좌표 있는 건물만) · `road(sido, road, bon, bu, bmn)` · `emd(sido, sgg, emd, code)` · `center(code, x, y)` · `sgg_center(sido, sgg, x, y)` · `meta(key, value)`. 중앙값은 x · y 따로.
- 이름 키: 주소 DB의 시군구명은 「수원시 장안구」처럼 시와 구를 띄어 쓴다 — 정규화의 `sigungu` 와 같은 꼴인지 시험으로 확인하고, 다르면 색인 쪽에서 맞춘다. 읍면동 이름은 지번정보의 읍면동명.
- `geocode.make_geocoder(index)` 가 `run.Geocoder` 꼴(물건 목록 → `{item_id: Geo}`)을 돌려준다. 색인 조회는 `AddrIndex` 프로토콜로 주입해 시험은 가짜 색인으로 한다. 좌표는 UTM-K → `coords.utmk_to_wgs84`, 소수 5자리.
- 한 지번에 건물이 여럿이면 건물관리번호가 가장 작은 것(재현성). 건물은 있는데 좌표가 비면 다음 단계로.
- `run.py` 는 색인 파일이 없으면 실패로 끝낸다(전부 `none` 인 피드를 내지 않는다). `meta.json` `sources` 에 주소 DB 이름 · 기준 월.

## 3. 마일스톤

| 마일스톤 | 범위 | 끝났다고 보는 기준 |
|---|---|---|
| **M0 실측** | 수도권 전량 한 번 받기(건수·분포·호출 수) · 주소 DB 신청·내려받기 · 열 구성과 이용 조건 문구 확인 · 지번 맞춤률 표본 측정 · 물건명 개인정보 표본 검사 | AC1, SPEC F3.2의 DB 선택 확정, AC2 목표값 재확정 |
| **M1 수집·정규화** | `onbid_client` · `normalize` — 선행 프로젝트의 경계 사례를 테스트 입력으로 | 실응답 표본으로 정규화 테스트 통과 |
| **M2 좌표** | `coords` · `addr_index` · `geocode` | AC2, AC3(표본 30건 눈 대조) |
| **M3 피드** | `diff` · `check` · `publish` · `watch` · `mailer` · `run` · `verify.sh` | AC5, AC6, AC9, 같은 입력 두 번에 같은 파일 |
| **M4 예약·공개** | 깃허브 저장소(공개) · `data` 브랜치 · launchd · README 2종 · 배포 전 보안 점검 | AC4, AC7, 이틀 연속 예약 실행 성공 |
| **M5 공매 사이트** | 새 저장소 `sudogwon-onbid-web`(SPEC D14) · Next.js 16 정적 + react-leaflet(D15) · Cloudflare Pages 깃허브 연동 + 배포 훅(D16) — 세부는 §3.1 | AC8, DESIGN 화면 일치, 360px 가로 스크롤 없음 |

### 3.1 M5 세부 (v0.6, 2026-12-03)

```
data 브랜치 items.json · meta.json ─┐
seoul-rail-progress /data/ (역 · 노선) ┤→ scripts/prepare.ts (빌드 전) → public/data/{items,lines,meta}.json
                                    ┘        └ 필요한 열만 · 가까운 새 노선 역 · 거리(m) 미리 계산
next build (output: export) → out/ → Cloudflare Pages
```

| 모듈 | 내용 | 테스트 |
|---|---|---|
| `lib/prepare` | 피드 · 철도 자료 → 화면용 자료. 하버사인 거리, 역은 `new`(공사 · 계획 · 구상) 만, 같은 건물 묶기 키 | 손으로 만든 작은 입력(실데이터 줄 아님) |
| `lib/filter` | 걸러 보기 · 정렬 · 쿼리 문자열 ↔ 상태 | 순수 함수, 먼저 쓴다 |
| `lib/format` | 억 · 만원, 최저가율, 날짜 | 순수 함수 |
| `components/*` | 머리줄 · 걸러 보기 줄 · 지도(react-leaflet + supercluster) · 카드 목록 · 물건 상자 · 휴대폰 탭 | 핵심 동작만(Testing Library) |

- 검증은 웹 저장소의 `scripts/verify.sh` — lint → tsc → vitest → build → 결과물 검사(파일 크기, 출처 · 면책 문구, 평가 표현 금지어).
- 빌드가 피드를 못 받으면 빌드를 실패시킨다(빈 사이트를 내지 않는다) — Cloudflare 는 직전 배포를 그대로 둔다.
- 배포 훅은 수집 저장소 `.env` 의 `CF_DEPLOY_HOOK`. `daily_update.sh` 는 data 푸시가 성공했을 때만 부르고, 실패해도 종료 코드를 바꾸지 않는다.

| 에이전트 | 맡는 일 |
|---|---|
| 주 세션(Fable) | 화면용 자료 계약(`types.ts`) · 테스트 사례 · 브리프 · 화면 대조 |
| Haiku | 뼈대 · `prepare` · `filter` · `format`(테스트 먼저) → 화면 컴포넌트(데스크톱 · 휴대폰 병렬 2) |
| Opus | 끝에 1회 — verify 출력 · 화면 캡처와 시안 대조 · 배포 전 보안 |

각 마일스톤이 끝나면 사용자 확인을 받고 다음으로 간다. 단 M1은 주소 DB 승인을 기다리는 동안 M0과 겹쳐 진행한다(사용자 11-29) — M0은 승인 뒤에 닫는다.

## 4. 테스트 전략

- 순수 모듈은 테스트를 먼저 쓴다(Red → Green → Refactor).
- 온비드 호출은 저장해 둔 실응답 조각으로 대신한다. 실호출 테스트는 표시(`live`)를 달아 평소에는 돌리지 않는다.
- 좌표 변환은 공개된 기준점(경위도 ↔ UTM-K 쌍)으로 검증한다.
- 주소 색인은 손으로 만든 작은 원본 조각으로 테스트한다 — 실제 주소 DB 줄을 저장소에 넣지 않는다.
- 급감·일부 실패 상황(AC6)은 가짜 응답으로 재현한다.

## 5. 에이전트 운영 (2026-11-29 사용자 지시)

계획은 Fable(주 세션), 구현은 Haiku, 검증은 Opus. 세부 규칙은 프로젝트 `CLAUDE.md`의 「모델 역할과 에이전트 운영」.

| 마일스톤 | 주 세션(Fable) | Haiku | Opus |
|---|---|---|---|
| M0 | 실측 설계 · 결과 해석 · SPEC 값 재확정 | 실측 스크립트 작성 · 실행 | — |
| M1 | 정규화 계약 · 테스트 입력 · `verify.sh` 설계 | `normalize` · `onbid_client` (병렬 2) | 끝에 1회 |
| M2 | 맞추기 사다리 규칙 · 기준점 선정 | `coords` · `addr_index` · `geocode` | 끝에 1회 + 표본 30건 대조 |
| M3 | 피드 스키마 · 실패 상황 · 급증 기준 정의 | `diff` · `check` · `publish` · `watch` · `mailer` · `run` | 끝에 1회 |
| M4 | 운영 절차 · README 구성 | 스크립트 · README | 보안 점검 1회 |

테스트는 주 세션이 계약과 함께 먼저 쓰거나 브리프에 사례를 적어 Haiku가 먼저 쓰게 한다(Red). Opus에는 `verify.sh` 출력과 변경분만 넘긴다.

## 6. 리스크와 미리 정해 둘 값

| 항목 | 값·대응 |
|---|---|
| 건수 급감 중단 기준(F1.4) | 직전 성공 대비 **30% 넘게 감소**하면 중단 — M0 실측 뒤 조정 |
| 호출 재시도 | 호출당 3회, 간격을 늘려 가며 |
| 주소 DB 갱신 | 월 1회 손으로 내려받아 색인 다시 만들기(신청 절차가 자동화 가능한지는 M0에서 확인) |
| 맞춤률이 낮을 때 | 지번 표기 정리 규칙 보강 → 그래도 낮으면 SPEC R2대로 연속지적도 검토(SPEC 변경) |
| 알림 메일 계정 | Gmail SMTP + 앱 비밀번호. `krx-signal-briefing`이 쓰는 방식과 같다 — 그 `.env` 값을 읽어 쓸지 새로 만들지는 사용자 결정 |
| 웹 확인 | ego lite 브라우저 스킬로 한다(SPEC D5). 결과는 `research/`에 날짜와 함께 저장해 다시 열지 않는다 |
| 철도 지도와 예약 시각 겹침 | 철도 09:00, 이쪽은 08:30 — 지도 빌드가 그날 피드를 받도록 먼저 돈다 |

## 7. 사용자가 해 줘야 하는 일

| 시점  | 일                                                            |
| --- | ------------------------------------------------------------ |
| M0  | 도로명주소 개발자센터에서 좌표 포함 주소 DB 신청(로그인 필요) — 화면은 브라우저로 같이 연다       |
| M0  | 온비드 인증키를 새 프로젝트 `.env`에 쓰는 것 승인(기존 `onbid-mcp/.env`의 키를 읽기만) |
| M3 | 알림 메일 받을 주소와 보내는 계정(앱 비밀번호) 정하기 |
| M4  | 깃허브 저장소 만들기 · 첫 푸시 승인                                        |
| M5 | 웹 저장소 만들기 · 첫 푸시 승인, Cloudflare 로그인 · 저장소 연결 · 배포 훅 만들기(로그인 화면은 사용자가) |
