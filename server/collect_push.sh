#!/usr/bin/env bash
# 수집 서버(국내 IP)에서 cron으로 돌린다: 공고 수집만 하고 결과를 비공개 저장소(nits-data)에 올린다.
# 판정(Claude)·Discord·구글 드라이브는 여기서 쓰지 않는다 — 클라우드 routine이 09:00에 이 수집분을 가져다 판정·발송한다.
# 설치·cron 등록은 server/README.md.
set -euo pipefail

BASE="${NITS_HOME:-$HOME/nits-collect}"
CODE="$BASE/nits-weekly"      # 공개 저장소(코드 + state/seen.json) — 읽기만 한다
DATA="$BASE/nits-data"        # 내보낼 폴더 — 매번 커밋 하나로 덮어써서 올린다
LOGS="$BASE/logs"
mkdir -p "$DATA" "$LOGS"

exec 9>"$BASE/.lock"
flock -n 9 || { echo "이미 실행 중 — 건너뜀"; exit 0; }
exec >>"$LOGS/$(date +%F).log" 2>&1
echo "=== $(date '+%F %T') 시작"

set -a; . "$BASE/env"; set +a          # G2B_SERVICE_KEY, NITS_DATA_REMOTE
: "${NITS_DATA_REMOTE:?env 파일에 NITS_DATA_REMOTE가 필요합니다}"

cd "$CODE"
git fetch -q origin main
git reset -q --hard origin/main        # 최신 코드와 어제까지의 판정 기록(state/seen.json)

before="$(sha1sum "$DATA/manifest.json" 2>/dev/null || true)"
"$BASE/venv/bin/python" run_daily.py server --to "$DATA" --budget 3000
after="$(sha1sum "$DATA/manifest.json" 2>/dev/null || true)"

if [ -n "$after" ] && [ "$before" != "$after" ]; then
  cd "$DATA"
  rm -rf .git                          # 기록을 쌓지 않는다 — 저장소에는 늘 오늘 수집분 커밋 하나만 둔다
  git init -q -b main
  git add -A
  git -c user.name=x2r-collector -c user.email=collector@x2r.kr commit -q -m "수집 $(date '+%F %H:%M')"
  GIT_SSH_COMMAND="ssh -i $BASE/deploy_key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new" \
    git push -q -f "$NITS_DATA_REMOTE" main
  rm -rf .git
  echo "올림: $(du -sh "$DATA" | cut -f1)"
else
  echo "새 수집분 없음 — 올리지 않음"
fi

find "$LOGS" -name '*.log' -mtime +14 -delete
echo "=== $(date '+%F %T') 끝"
