# 정부 R&D·입찰·지원사업 공고 → X2R 적합성 판정 → Discord 일일 리포트

평일 매일 아침, 최근 4일간 NTIS·나라장터·충북 기관(과기혁신원·지역혁신클러스터·테크노파크)·충남 기관(테크노파크·천안과학산업진흥원·천안문화재단·충남콘텐츠진흥원)·중기부·기업마당·NIPA·과기부·K-Startup·부처·기관 게시판(산업통상부·교육부·행안부·KIAT·NIA·RAPA·스마트공장·울산콘텐츠기업지원센터)에 등록된 공고를 수집하고 (이미 판정한 공고는 제외),
`company_profile.md` 기준으로 X2R이 제안 가능한지 판정해 Discord 채널로 발송한다.

```
Claude Code 클라우드 routine (평일 09:00 KST, cron 0 0 * * 1-5 UTC) — 명령은 run_daily.py 세 개
1. python run_daily.py collect   git pull · 오늘 실행 확인 · pip → company_sync.py scan(회사 정보 변경 확인)
                                 → ntis / g2b / g2b_pre / boards(충북·충남 묶음, mss·bizinfo·nipa·msit·kstartup, 부처·기관)
                                 → out/*/brief/<uid>.md → 1단계 판정 묶음 out/triage/part-N.md
2. Claude가 company_profile.md 기준으로 판정 → out/verdicts.json (모든 소스를 파일 하나에)
3. python run_daily.py apply     verdicts.json 검사(빠진 공고가 있으면 멈춤) → 소스별 results.json
                                 → proposal_prep.py. 초안 쓸 적합이 없으면 이어서 4번까지
   (적합이 있으면 Claude가 PROPOSAL_GUIDE.md대로 제안서초안.md)
4. python run_daily.py publish   proposal_build.py(docx) → daily_summary.py → discord_post.py(소스별)
                                 → sheet_export.py → regional_review.py → verdict_weekly.py
                                 → seen_state.py mark → state/·조건부/·부적합/ 커밋·푸시
```

## 파일
| 파일 | 역할 |
|---|---|
| `run_daily.py` | **일일 routine의 명령 묶음** (토큰 절감, 2026-12-23) — `collect`(준비 + 회사 정보 scan + 수집 13개를 정해진 순서·`--dedupe`·재시도로 실행하고 소스별 한 줄 요약만 출력, 긴 로그는 `out/logs/`) · `apply`(Claude가 쓴 `out/verdicts.json`을 검사해 소스별 `results.json`으로 나누고 제안서 초안 재료를 만듦 — 판정이 빠진 공고가 있으면 멈춤) · `publish`(초안 docx → 요약 줄 → Discord → 엑셀 → 지역 검토 → 주간 파일 → seen 기록 → 커밋·푸시) · `status`. 수집기가 만든 brief에서 1단계(방향·명확성) 판정 구간만 모아 `out/triage/part-N.md`로 묶는다(나라장터는 과업 개요까지, 나머지는 앞 80줄 — 예전에 공고마다 따로 읽던 것과 같은 내용). 끝난 단계는 `out/run/state.json`에 적어 다시 불러도 건너뛰고, `--budget` 초(기본 420)가 지나면 `⏸`로 끝나 같은 명령으로 이어서 한다. 발송 단계가 도중에 끊기면 다시 보내지 않고, 보낼 적합·컨소가 있던 소스는 seen에 적지 않아 다음 날 다시 판정한다. 나라장터·사전규격 첨부를 하나도 받지 못한 공고(접속 끊김 — brief에 `읽지 못한 첨부 … (다운로드 실패)`로 표시)는 적합이 아니면 seen에 적지 않아 수집 기간 안에서 다시 판정한다(2026-12-23). 로컬 시험: `python run_daily.py collect --root out_test/x --no-git --only nipa`, `publish --dry-run` |
| `ntis_collect.py` | 목록(POST 날짜검색) → 상세(view.do) → 첨부 다운로드(download.do) → PDF/HWP/HWPX/DOCX/XLSX 텍스트 추출(ZIP은 풀어서 내부 문서까지) → `brief/`(자격·대상·규모·기간 구간 발췌, 양식·법령·매뉴얼류 제외, 읽지 못한 첨부 표시) 생성. 로그인/RSS 불필요. 세 수집기가 공유하는 추출·발췌 로직도 여기 있음 |
| `g2b_collect.py` | 나라장터 입찰공고(용역) — 공공데이터포털 Open API로 지난주 게시분 수집 후 `g2b_keywords.txt`로 1차 필터, 입찰공고서·제안요청서·과업지시서 최대 4개(서약서·계약조건 등 공통서식 제외)를 받아 참가자격 발췌. `G2B_SERVICE_KEY` 필요 |
| `g2b_keywords.txt` | 나라장터 1차 필터 — 공공조달분류(`[class_exclude]`/`[class_include]`)로 업종째 거르고, 공고명 키워드(`[strong]`은 제외어 무시 / `[include]` / `[weak]` / `[exclude]`)로 판단 |
| `g2b_prespec_collect.py` | 나라장터 **용역 사전규격**(본공고 전 제안요청서·과업지시서 초안) — 공공데이터포털 "조달청_나라장터 사전규격정보서비스"(같은 키, 활용신청 필요). 공고명 키워드 필터 후 규격서 첨부를 받아 과업 개요·참가자격 발췌. 사전규격 → 본공고 중앙값 8일 앞섬. 본공고가 올라오면 `g2b_collect.py`가 `bfSpecRgstNo`로 연결해 "본공고 올라옴"으로 표시 |
| `awards_index.py` / `state/awards.json` | 나라장터 **용역 낙찰 이력 색인** (조달청_나라장터 낙찰정보서비스, 같은 키). API가 공고명 검색·한 달 초과 조회를 지원하지 않아 g2b_keywords 필터를 통과한 낙찰만 3년치 저장(`backfill` 최초 1회, `update` 매일). `lookup --title --agency`로 비슷한 사업의 낙찰사·낙찰률·참가 업체 수 조회 (Discord 카드에는 띄우지 않음) |
| `cbist_collect.py` | 충북과학기술혁신원 사업공고(cbist.or.kr mncd=1131) 목록·상세 파서. routine은 `boards_collect.py --group chungbuk`으로 부르고, 단독 실행도 가능 |
| `boards_collect.py` | 게시판형 공고 수집기. **지역 묶음** `--group chungbuk`(충북과기혁신원·충북 지역혁신클러스터·충북테크노파크) / `--group chungnam`(충남테크노파크·천안과학산업진흥원·천안문화재단·충남콘텐츠진흥원)은 여러 기관을 한 폴더에 모아 Discord에 `충북`·`충남`으로 나가게 한다(한 기관이 실패해도 나머지는 수집, 판정 기록은 기관별). `--site mss\|bizinfo_other\|bizinfo_central\|nipa\|msit\|kstartup`은 중기부·기업마당 지원사업(공공데이터포털 기업마당 API를 소관기관으로 나눔: 중기부 / 충북·충남 / 그 외 14개 시·도 / 중앙부처, 접수중 — 중기부 홈페이지 사업공고는 이 API에 모두 들어 있어 따로 받지 않음), NIPA, 과기부 사업공고, K-Startup 사업공고(모집중 — 행사·교육·멘토링 분야는 빼고 `bizinfo_keywords.txt`로 1차 필터, 충북·충남 공고는 필터 없이). **부처·기관 묶음** `--group agency`는 회사 문서 '정부과제 서칭 사이트'의 나머지 8곳(산업통상부·교육부·행안부·KIAT·NIA·RAPA·스마트공장·울산콘텐츠기업지원센터)을 한 폴더에 모아 Discord에 `부처·기관`으로 내보낸다 — 채용·포상·입법예고·결과 공고는 제목으로 빼고, 부처·공지 게시판은 `bizinfo_keywords.txt`, 입찰 게시판은 `g2b_keywords.txt`로 1차 필터(울산은 필터 없음), NIA의 `[조달입찰공고]`(나라장터 공고를 옮겨 실은 글)는 나라장터 수집기에 맡긴다. 등록분 본문·첨부 수집, `--dedupe`로 다른 소스·seen.json과 제목이 같은 재게시 공고 제외 |
| `bizinfo_keywords.txt` | 기업마당 타지역(`bizinfo_other`) 공고명 1차 필터 포함/제외 키워드 |
| `discord_post.py` | `out/results.json` + `out/announcements.json`을 Discord 웹훅으로 발송. 기본: **적합은 검토 카드**(만들 것·비슷한 실적·기간·평가·제출·확인할 점 — results.json `card`), 이미 보낸 적합 공고의 재공고는 "다시 올라온 공고" 한 줄, **조건부·부적합은 보내지 않음** (`--format embed`로 상세 embed+첨부, `--send`로 대상 판정 변경, `--with-conditional`·`--with-rejected`로 그 판정 목록 txt 첨부) |
| `verdict_weekly.py` / `state/conditional.json`·`state/rejected.json` / `조건부/`·`부적합/` | **조건부·부적합 공고 주간 모음** — Discord 대신 판정별로 그 주 월~금 파일 하나(`조건부/조건부_2026-11-16~2026-11-20.txt`, `부적합/부적합_…txt`)에 날짜 → 소스 순서로 제목·공고일·접수 기간·사유·링크(조건부는 확인할 것·제안 액션·금액까지)를 적는다. routine이 평일마다 그날 판정분을 `state/conditional.json`·`state/rejected.json`(원본 기록, 4주 보관)에 더하고 파일을 통째로 다시 만들어 커밋하므로, 회사 PC에서는 원할 때 `git pull`로 받는다 — `조건부_받기.bat`·`부적합_받기.bat`을 두 번 누르면 받아서 그 폴더를 연다(배치 파일은 한글 윈도우 cmd용 CP949 인코딩이라 UTF-8로 저장하면 깨진다). `--render --week 날짜`로 지난 주 파일 다시 만들기 |
| `regional_review.py` | **충북·충남·지역사업 검토 목록** (2026-12-22) — 충북·충남 묶음·기업마당(충북·충남) 공고, 수집기·판정이 `regional`로 표시한 공고(충북·충남 기관·지역제한 입찰, 지역주도·지역선도 등 지역 사업)의 조건부(사유·확인할 것·제안 액션)와 부적합(오판 확인용 한 줄)을 담당자 테스트 웹훅 `DISCORD_TEST_WEBHOOK_URL`로 매일 보낸다. 수집기는 이런 공고를 키워드 1차 필터에서 후하게 통과시킨다(`g2b_collect.match_regional` — 분류 제외만 지키고 키워드 하나면 통과) |
| `daily_summary.py` | 매일 Discord 맨 앞 한 줄 요약 (`📋 10/01 공고 확인 — 나라장터 45 · NTIS 4건 중 적합 2건`). 적합 0건이어도 발송해 routine 동작 여부를 알 수 있게 함 |
| `sheet_export.py` | Discord 발송 뒤 **적합 본공고(사전규격 제외)를 구글 드라이브 폴더의 엑셀 `적합공고.xlsx`에 한 줄씩** 덧붙인다 (사업명·등록일·마감일·만들것·첨부파일·공고내용 — 공고내용 칸에는 `공고내용.txt` 링크를 글자 그대로 적어, 프로그램이 칸의 글자만 읽어도 찾을 수 있게 한다). 엑셀은 내려받아 줄만 붙이고 같은 파일로 다시 올리므로 링크가 그대로이고 사람이 고친 내용도 남는다. 드라이브 폴더 안 `첨부파일` 폴더에 공고마다 폴더를 만들어 첨부를 올리고 첨부파일 칸에 그 폴더 링크를 건다(첨부를 못 받은 공고는 공고 원문 링크). 재공고는 새 줄 대신 기존 줄의 마감일을 고친다. 각 공고 폴더에는 `공고내용.txt`도 넣는다 — 공고 기본 정보·첨부 목록(수록 상태)·과업지시서/제안요청서/공고문 본문 전체(판정용 4만 자 상한 없이, 양식·법령류는 이름만, 같은 문서의 PDF/HWP 중복은 하나만). HWP를 읽지 못하는 프로그램(제안서 초안 작성 등)이 이 파일만 읽으면 된다. 표는 한 행을 한 줄(`칸 | 칸 | 칸`)로 적는다. 같은 글을 엑셀의 둘째 탭 `공고내용`에도 3만 자씩 나눠 담는다(열: 사업명·공고 링크·순번·내용 — 엑셀 한 칸이 32,767자까지라 나누며, 순번대로 이으면 txt와 같다). 엑셀 파일 하나만 받아도 프로그램이 본문을 읽을 수 있게 하기 위한 것. 추출 방식을 고친 뒤에는 `--refresh-text`로 이미 올라간 공고의 txt를 다시 만들어 바꿔 올린다. 사전규격을 거친 본공고에 과업 문서가 없으면 사전규격 규격서를 받아 `(사전규격)` 표시로 함께 넣는다. `DRIVE_WEBAPP_URL`이 없으면 건너뜀. `--local 폴더`로 드라이브 없이 모양 확인 |
| `drive_webapp.gs` | 위 스크립트가 호출하는 Google Apps Script 웹앱 원본 — 아래 "구글 드라이브 연결" 참고 |
| `seen_state.py` / `state/seen.json` | 이미 판정한 공고 기록. 수집기가 자동으로 제외하며, routine이 매일 커밋 |
| `company_profile.md` | **X2R 프로필 + 판정 규칙** — 판정 품질을 좌우하므로 꼼꼼히 유지. 1~5절(회사 정보)은 routine이 `company_sync.py` 결과로 고치고, 6절(판정 규칙)은 사람만 고친다 |
| `company_sync.py` / `state/company_homepage.json`·`state/company_sources.json` / `company_changes.md` | **회사 정보 최신화** — `scan`: 홈페이지(x2r.kr 연혁·About·포트폴리오 원본 `X2R Projects.csv`)와 공유 드라이브 회사 자료 폴더(사업공고 폴더 아래 `회사자료` 폴더 자동 인식 — 또는 `drive_webapp.gs`의 `COMPANY_FOLDERS`, 하위 폴더 포함 — PDF·HWP·DOCX·XLSX·구글 문서·스캔 이미지)에서 지난 기록 이후 바뀐 것만 `out/company/changes.md`로 정리 → routine의 Claude가 프로필 1~5절에 반영하고 `company_changes.md`에 이력·판정 규칙 검토 제안을 남김 → `commit`(기준 기록) → `notify`(담당자 테스트 웹훅 `DISCORD_TEST_WEBHOOK_URL`로 알림 — 메인 채널에는 보내지 않음). 5절 자격은 드라이브 증빙 원본으로만 고친다. state에는 홈페이지 정리본(공개 정보)과 드라이브 파일의 수정시각·크기만 남고 내용은 커밋하지 않는다 |
| `proposal_prep.py` / `PROPOSAL_GUIDE.md` / `proposal_build.py` | **적합 공고 제안서 초안** — `proposal_prep.py`가 적합 공고마다 `<수집 폴더>/proposal/<uid>/`에 `공고내용.txt`(전문)와 `참고.md`(문서 종류, 공고가 정한 제안서 목차·평가항목·배점·분량·제출 서류·요구사항 발췌, 포트폴리오 유사 실적 후보)를 만들고 → Claude가 `PROPOSAL_GUIDE.md`대로 `제안서초안.md`(공고 목차 준수, 요구사항·평가항목 대응표, 확인 필요 사항, 근거 없는 숫자는 `[담당자 기재]`)를 쓰고 → `proposal_build.py`가 docx(빈칸 노란 형광)로 바꾼다. `discord_post.py`가 카드에, `sheet_export.py`가 드라이브 공고 폴더와 엑셀 `제안서초안` 열에 붙인다. 재공고·사전규격의 본공고는 건너뜀 |
| `server/collect_push.sh` · `server/README.md` | **수집 서버** (2026-12-24) — 클라우드에서 정부 사이트 https 접속이 끊겨(나라장터 첨부·공공데이터포털·과기부 등, 2026-12-23~) 국내 IP의 사내 서버가 평일 08:30에 수집만 해서(`run_daily.py server`) 비공개 저장소 `nits-data`에 올리고, 클라우드 routine의 `collect`가 그날 수집분을 가져다 쓴다. 없으면 직접 수집. 서버에서는 Claude·Discord·드라이브를 쓰지 않는다 |
| `ROUTINE_PROMPT.md` | 클라우드 routine에 넣는 프롬프트 원본 — 고치면 routine 설정의 프롬프트도 같은 내용으로 바꿔야 한다 |

## 로컬 테스트
```bash
pip install -r requirements.txt
python ntis_collect.py --from 2026-09-07 --to 2026-09-13 --out out   # 특정 주
python ntis_collect.py --days 7                                        # 최근 7일
# out/results.json 을 손으로/Claude로 작성한 뒤
set DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
python discord_post.py --out out --dry-run
python discord_post.py --out out
set G2B_SERVICE_KEY=...
python g2b_collect.py --from 2026-09-07 --to 2026-09-13 --out out/g2b
python boards_collect.py --site bizinfo --from 2026-09-21 --to 2026-09-27 --out out/bizinfo
python boards_collect.py --group chungnam --days 7 --out out/chungnam   # 충남 묶음 (사이트 하나만: --site ctp)
```

## 클라우드 환경 설정 (routine 실행 전 1회)
claude.ai/code → 입력창 위 구름 아이콘(환경 이름) → Default 위 톱니바퀴:
- **Network access: Custom**, "Also include default list of common package managers" 체크, Allowed domains:
  ```
  www.ntis.go.kr
  discord.com
  apis.data.go.kr
  www.g2b.go.kr
  www.cbist.or.kr
  cb.riia.or.kr
  www.cbtp.or.kr
  *.cbtp.or.kr
  www.ctp.or.kr
  www.cistep.re.kr
  www.cfac.or.kr
  ccon.kr
  www.bizinfo.go.kr
  www.msit.go.kr
  www.nipa.kr
  www.k-startup.go.kr
  www.motir.go.kr
  www.moe.go.kr
  www.mois.go.kr
  www.kiat.or.kr
  www.nia.or.kr
  www.rapa.or.kr
  www.smart-factory.kr
  www.ucepc.or.kr
  x2r.kr
  www.x2r.kr
  script.google.com
  script.googleusercontent.com
  ```
  (`www.motir.go.kr`부터 `www.ucepc.or.kr`까지 8개는 부처·기관 묶음용 — 2026-11-18 클라우드 시험에서 8곳 모두 목록·상세·첨부 확인. 경북문화재단 콘텐츠진흥원은 `https://gcube.or.kr:1021`처럼 1021 포트로만 열리는데 클라우드에서는 연결이 끊겨 묶음에서 뺐다. `*.cbtp.or.kr`은 충북테크노파크 옛 홈페이지의 센터 게시판 첨부용이었다(semicon·pbi 등) — 2026-11 하순 개편 뒤로는 첨부가 모두 www에 있어 쓰지 않는다. `www.bizinfo.go.kr`은 기업마당 첨부용인데 2026-10-20부터 클라우드에서 연결이 끊긴다. `www.mss.go.kr`은 같은 이유로, 그리고 기업마당 API가 중기부 홈페이지 공고를 포괄해서 쓰지 않는다.)
- **Environment variables**:
  ```
  DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
  G2B_SERVICE_KEY=공공데이터포털 일반 인증키(Decoding)   # https://www.data.go.kr/data/15129394/openapi.do 활용신청(자동승인). 기업마당 API(15157820)도 같은 키로 활용신청
  DRIVE_WEBAPP_URL=https://script.google.com/macros/s/.../exec   # 적합 공고 엑셀 정리용 (아래 "구글 드라이브 연결"). 없으면 엑셀 정리만 건너뜀
  ```
- **Setup script**: `pip install -r requirements.txt`

## 구글 드라이브 연결 (적합 공고 엑셀, 1회)
클라우드에서 드라이브에 파일을 올리려면 드라이브 주인 계정으로 만든 작은 웹앱이 필요하다 (`script.google.com`, `script.googleusercontent.com`을 허용 도메인에 추가).
1. 엑셀·첨부를 둘 드라이브 폴더를 열고 주소창의 링크를 복사한다.
2. https://script.google.com → **새 프로젝트** → 기본 코드를 지우고 `drive_webapp.gs` 내용을 전부 붙여 넣은 뒤, 맨 위 `FOLDER` 따옴표 안에 1의 폴더 링크를 넣고 저장.
3. 왼쪽 **서비스** 옆 `+` → **Drive API** → 추가. (엑셀 링크가 매일 바뀌지 않게 하는 데 필요)
4. 위쪽 함수 선택에서 `setup`을 고르고 **실행** → 권한 검토 → 계정 선택 → "고급" → "(안전하지 않음)으로 이동" → 허용. 실행 로그에 `연결된 폴더: (폴더 이름)`이 나오면 정상.
5. **배포 → 새 배포** → 유형 **웹 앱** → 실행 계정 **나**, 액세스 권한 **모든 사용자** → 배포 → **웹 앱 URL**(`.../exec`) 복사.
6. 그 URL을 클라우드 환경변수 `DRIVE_WEBAPP_URL`과 로컬 `test.env`(`DRIVE_WEBAPP_URL=...`)에 넣는다.
7. (회사 정보 최신화) 사업공고 폴더(`FOLDER`) 안에 **`회사자료`** 폴더를 만들면 웹앱이 자동으로 읽는다(`COMPANY_FOLDERS`를 비워 둔 경우). 거기에 **`제안서공통자료`**(md·docx·hwp·pdf, 이름이 이것으로 시작)를 두면 루틴이 매 실행 `out/company/proposal_library.md`로 받아 제안서 초안에 쓴다 — 인력 이력·재무처럼 공개 저장소에 둘 수 없는 회사 사실은 여기에. 로컬에서 올릴 때는 `python company_sync.py put --file <파일>`(같은 이름은 교체). 다른 폴더를 쓰려면 맨 위 `COMPANY_FOLDERS`에 회사 자료 폴더 링크를 넣는다 — 사업자등록증·직접생산확인증명서·SW사업자 확인서·인증서·회사소개서·실적 목록 등이 있는 폴더(여러 개 가능, 공유 드라이브 폴더도 됨). 웹앱은 이 폴더 밖 파일의 내용은 내주지 않는다. 저장 → `setup` 다시 실행(구글 문서 내보내기용 권한 승인이 한 번 더 뜸) → 배포 관리에서 새 버전으로 재배포. 비워 두면 홈페이지만 확인한다. Discord 웹훅처럼 주소를 아는 사람은 그 폴더에 파일을 올릴 수 있으므로 공유하지 않는다.
- 코드를 고치면 **배포 → 배포 관리 → 수정(연필) → 버전: 새 버전**으로 다시 배포해야 반영된다 (URL은 그대로).

## NTIS 사이트 메모 (2026-09 기준)
- 목록: `POST /rndgate/eg/un/ra/mng.do` — `searchCondition2/3=YYYY-MM-DD`(등록기간), `pageUnit=100`, `pageIndex=n`
- 상세: `GET /rndgate/eg/un/ra/view.do?roRndUid=<uid>&flag=rndList`
- 첨부: `POST /rndgate/eg/cmm/file/download.do` — `wfUid`, `roTextUid` (상세 페이지의 `fn_fileDownload(...)` 인자)
- RSS(`rss.do`)는 로그인 필요 → 사용하지 않음
- 수집기는 마감 지난 공고, `state/seen.json`에 있는 공고, 나라장터 수의계약 공고를 자동 제외 (`--include-closed`, `--no-seen`, `--include-private`로 해제)
- 페이지 구조가 바뀌면 `ntis_collect.py`의 `ROW_RE`, `fetch_detail()` 정규식을 수정
