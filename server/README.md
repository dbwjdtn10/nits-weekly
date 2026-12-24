# 수집 서버 (국내 IP에서 수집만)

2026-12-23부터 클라우드 routine에서 정부 사이트의 https 접속이 끊긴다(나라장터 첨부 www.g2b.go.kr, 공공데이터포털
https, 과기부·교육부 등 — 국가정보자원관리원·공공망 쪽). 국내 IP에서는 정상이라, **수집만** 사내 서버에서 하고
판정·발송·기록은 그대로 클라우드 routine이 한다.

```
[수집 서버] 평일 08:30 cron → collect_push.sh
   git으로 최신 코드·판정 기록(state/seen.json) 받기 → python run_daily.py server → 비공개 저장소 nits-data에 커밋 하나로 올림
[클라우드 routine] 09:00 → python run_daily.py collect
   nits-data의 오늘 수집분을 가져다 씀 (소스 줄에 [서버 수집 HH:MM]). 없거나 날짜가 다르거나 서버에서 실패한 소스는 직접 수집
```

- 서버에서는 Claude·Discord·구글 드라이브를 쓰지 않는다. 서버에 두는 비밀은 공공데이터포털 인증키와 nits-data 전용 쓰기 키(deploy key)뿐이다.
- 서버 디스크에는 당일 수집분만 남는다(다음 날 첫 실행에서 지움). 합쳐서 수백 MB 이내.
- nits-data에는 늘 "오늘 수집분" 커밋 하나만 있다(매번 덮어씀). 원본 첨부는 Discord 적합 카드에 붙일 수 있는 만큼(공고당 9MB)만 싣고,
  판정에 쓰는 글(brief·text·announcements.json)은 전부 싣는다. 하루 30~80MB. 더 줄이려면 env에 `NITS_EXPORT_MAX_MB=20` (원본 첨부부터 빠진다).
- 수집분에는 판정 결과·회사 자료가 들어가지 않는다.

## 준비 (GitHub, 1회)

1. 회사 계정에 **비공개** 저장소 `nits-data`를 만든다 (README 없이 빈 저장소).
2. Claude GitHub 앱의 Repository access에 `nits-data`를 추가한다 (클라우드 routine이 읽을 수 있게).
3. 아래 설치 2번에서 나온 공개키를 nits-data → Settings → Deploy keys → Add deploy key에 넣고 **Allow write access**를 체크한다.

## 설치 (서버에서, 1회)

```bash
# 1) 폴더·코드·파이썬 환경
mkdir -p ~/nits-collect && cd ~/nits-collect
git clone https://github.com/dbwjdtn10x2r/nits-weekly.git
python3 -m venv venv
venv/bin/pip install -q -r nits-weekly/requirements.txt

# 2) nits-data 전용 쓰기 키 — 출력된 공개키 한 줄을 GitHub Deploy keys에 등록
ssh-keygen -t ed25519 -N "" -C nits-data-deploy -f deploy_key
cat deploy_key.pub

# 3) 설정 파일 (인증키는 클라우드 환경의 G2B_SERVICE_KEY와 같은 값)
cat > env <<'EOF'
G2B_SERVICE_KEY='공공데이터포털_인증키'
NITS_DATA_REMOTE='git@github.com:dbwjdtn10x2r/nits-data.git'
EOF
chmod 600 env deploy_key

# 4) 한 번 실행해 본다 (2~5분). 마지막에 "올림: ..MB"와 "끝"이 나오면 정상
bash nits-weekly/server/collect_push.sh; tail -25 logs/$(date +%F).log

# 5) cron 등록 — 평일 08:30, 실패한 소스만 08:45에 한 번 더 (서버 시계가 KST일 때. date 로 확인)
( crontab -l 2>/dev/null; \
  echo '30 8 * * 1-5 bash $HOME/nits-collect/nits-weekly/server/collect_push.sh'; \
  echo '45 8 * * 1-5 bash $HOME/nits-collect/nits-weekly/server/collect_push.sh' ) | crontab -
```

서버 시계가 UTC이면 cron 시각을 `30 23 * * 0-4` / `45 23 * * 0-4`로 바꾼다.

## 확인·중지

- 그날 로그: `tail -30 ~/nits-collect/logs/$(date +%F).log`
- 클라우드 routine의 수집 결과에 `수집 방식: 서버 수집분 13개 소스`가 나오면 서버 수집분을 쓴 것이다.
- 중지: `crontab -e`에서 두 줄을 지운다. 그러면 클라우드 routine이 예전처럼 직접 수집한다.
- 제거: `rm -rf ~/nits-collect`, GitHub에서 deploy key 삭제.
