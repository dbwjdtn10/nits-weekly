#!/usr/bin/env python3
"""
충북·충남·지역사업 검토 목록을 테스트 웹훅으로 보낸다 (2026-12-22 사용자 요청 — ROUTINE_PROMPT.md 3-d절).

메인 채널(DISCORD_WEBHOOK_URL)에는 적합과 컨소만 나가고 조건부·부적합은 주간 파일에만 모인다. 그런데 본사가 청주라
충북·충남 공고와 지역주도·지역선도처럼 그 지역에 있으면 유리한 사업은 자격이 애매하더라도 놓치면 안 되므로,
그런 공고만 골라 담당자 테스트 웹훅(DISCORD_TEST_WEBHOOK_URL)으로 매일 보낸다.

  python regional_review.py NTIS=out 나라장터=out/g2b 충북=out/chungbuk 충남=out/chungnam ...   (verdict_weekly.py와 같은 인자)
  python regional_review.py ... --dry-run

- 지역 공고: 충북·충남 묶음과 기업마당(충북·충남) 폴더의 공고 전부, 수집기가 표시한 regional(충북·충남 기관·지역제한·지역 사업 —
  g2b_collect.regional_tag), results.json에 Claude가 적은 regional, 제목·기관·지역제한에 충북·충남 지역 이름이나 지역 사업 이름이 있는 공고
- 보내는 것: 조건부(컨소 제외 — 메인 채널로 이미 나감)는 사유·확인할 것·제안 액션까지, 부적합은 오판 확인용으로 제목·사유 한 줄씩
  (--no-rejected로 끔). 적합은 메인 채널로 나가므로 건수만 적는다
- 보낼 것이 없으면 아무것도 보내지 않는다. DISCORD_TEST_WEBHOOK_URL이 없으면 건너뛴다(오류 아님)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from discord_post import end_date, is_partner, send, short_date, today_kst, trunc
from g2b_collect import regional_tag

LOCAL_DIRS = {"chungbuk": "충북", "chungnam": "충남"}   # 폴더째 지역 공고 (기업마당 충북·충남은 소관으로 가린다)
LIMIT = 1900


def log(msg: str) -> None:
    print(msg, flush=True)


def tag_of(folder: Path, it: dict, r: dict) -> str:
    if folder.name in LOCAL_DIRS:
        return LOCAL_DIRS[folder.name]
    for v in (r.get("regional"), it.get("regional")):
        if v:
            return v if isinstance(v, str) else "지역"
    return regional_tag(it.get("title", ""), it.get("agency", ""), it.get("dept", ""), it.get("region_limit", ""),
                        it.get("program", ""))


def meta(it: dict, r: dict) -> str:
    d = end_date(it.get("end", ""))
    n = (d - today_kst()).days if d else None
    dday = "D-Day" if n == 0 else f"D-{n}" if n is not None and n > 0 else f"마감({-n}일 경과)" if n is not None else "마감 미정"
    budget = trunc(r.get("budget") or it.get("budget") or "", 40) or "금액 미정"
    agency = trunc(it.get("agency") or it.get("dept") or "-", 30)
    lim = f" / 지역제한 {trunc(it['region_limit'], 20)}" if it.get("region_limit") else ""
    return f"**{dday}** / {d.strftime('%Y.%m.%d') if d else '-'} / {budget} / {agency}{lim}"


def chunks(blocks: list[str]) -> list[str]:
    out, cur = [], ""
    for b in blocks:
        b = trunc(b, LIMIT)
        if cur and len(cur) + len(b) + 2 > LIMIT:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n\n{b}" if cur else b
    return out + ([cur] if cur else [])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("sources", nargs="*", help="표시이름=산출물폴더 (verdict_weekly.py와 같다)")
    ap.add_argument("--webhook", default=os.environ.get("DISCORD_TEST_WEBHOOK_URL", ""))
    ap.add_argument("--no-rejected", action="store_true", help="부적합 한 줄 목록은 보내지 않는다")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if not a.webhook and not a.dry_run:
        log("건너뜀: DISCORD_TEST_WEBHOOK_URL 없음")
        return 0

    cond, rej, n_fit = [], [], 0
    for spec in a.sources:
        label, _, folder = spec.partition("=")
        folder = Path(folder)
        try:
            ann = json.loads((folder / "announcements.json").read_text("utf-8"))
            res = json.loads((folder / "results.json").read_text("utf-8"))
        except (OSError, ValueError):
            continue
        items = {str(it["uid"]): it for it in ann.get("items", [])}
        for r in res.get("items", []):
            it = items.get(str(r.get("uid")))
            if not it:
                continue
            tag = tag_of(folder, it, r)
            if not tag:
                continue
            v = r.get("verdict")
            if v == "적합" or is_partner(r):
                n_fit += 1
            elif v == "조건부":
                cond.append((label, tag, it, r))
            elif v == "부적합":
                rej.append((label, tag, it, r))

    if not cond and not (rej and not a.no_rejected):
        log(f"발송 생략: 지역 조건부·부적합 없음 (지역 적합·컨소 {n_fit}건은 메인 채널)")
        return 0

    def left(x: tuple) -> int:
        d = end_date(x[2].get("end", ""))
        return (d - today_kst()).days if d else 10_000
    cond.sort(key=left)
    rej.sort(key=left)

    blocks = [f"🧭 **충북·충남·지역사업 검토** — {today_kst().month}/{today_kst().day} · 조건부 {len(cond)}건"
              + (f" · 부적합 {len(rej)}건" if rej and not a.no_rejected else "")
              + (f" (적합·컨소 {n_fit}건은 메인 채널)" if n_fit else "")]
    for label, tag, it, r in cond:
        b = [f"🟡 **[{trunc(it.get('title', '?'), 90)}]({it.get('ntis_url', '')})** `{tag}` · {label}", meta(it, r)]
        if r.get("reason"):
            b.append(f"> 사유: {trunc(r['reason'], 300)}")
        if r.get("conditions"):
            b.append(f"> 확인할 것: {trunc('; '.join(r['conditions']), 300)}")
        if r.get("action"):
            b.append(f"> 제안 액션: {trunc(r['action'], 200)}")
        blocks.append("\n".join(b))
    if rej and not a.no_rejected:
        blocks.append("⚪ **부적합 판정 — 오판 확인용** (제목 · 사유)")
        blocks += [f"• [{trunc(it.get('title', '?'), 70)}]({it.get('ntis_url', '')}) `{tag}` · {label} — {trunc(r.get('reason', ''), 140)}"
                   for label, tag, it, r in rej]
    msgs = chunks(blocks)
    for m in msgs:
        send(a.webhook, {"content": m, "allowed_mentions": {"parse": []}}, dry=a.dry_run)
    log(f"완료: 지역 조건부 {len(cond)}건 · 부적합 {len(rej)}건 → 테스트 웹훅 {len(msgs)}개 메시지")
    return 0


if __name__ == "__main__":
    sys.exit(main())
