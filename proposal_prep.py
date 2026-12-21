#!/usr/bin/env python3
"""
적합 공고의 제안서 초안 재료를 만든다 (판정 뒤, Discord 발송 전 — ROUTINE_PROMPT.md 2-c절).

  python proposal_prep.py out out/g2b out/g2b_pre out/chungbuk ...    # 판정이 없는 폴더는 건너뜀

적합 공고마다 <수집 폴더>/proposal/<uid>/ 에
  공고내용.txt  공고 기본 정보 + 과업지시서·제안요청서·공고문 전문 (sheet_export.py의 공고내용.txt와 같은 글)
  참고.md       초안 쓸 때 먼저 볼 것: 문서 종류(입찰 제안서 / R&D 사업계획서 / 지원사업 사업계획서), 공고문에서 찾은
                평가항목·배점, 제안서 작성 목차·분량, 제출 서류, 사업 기간 구간 발췌, 홈페이지 포트폴리오의 유사 실적 후보
를 만들고 할 일 목록 out/proposal_todo.json을 쓴다. Claude가 PROPOSAL_GUIDE.md대로 각 폴더에 제안서초안.md를 쓰면
proposal_build.py가 docx로 바꾸고, discord_post.py가 카드에, sheet_export.py가 드라이브 공고 폴더에 붙인다.
재공고·정정공고(이미 적합으로 보낸 공고)와 사전규격의 본공고는 건너뛴다 — 처음 보낸 날 초안이 이미 나갔다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from discord_post import gather_docs, is_repost, log, proposal_dir
from sheet_export import notice_text, prespec_docs

HOMEPAGE = Path("state/company_homepage.json")
PENDING_HOMEPAGE = Path("out/company/homepage.pending.json")   # 오늘 company_sync.py scan이 받은 최신본
LIBRARY = Path("out/company/proposal_library.md")   # 드라이브 회사자료/제안서공통자료 — company_sync.py scan이 매 실행 받아 둠 (공개 저장소에 두지 않음)

SECTIONS = [
    # 공고가 정해 둔 제안서 목차(보통 별첨)는 가장 중요해 따로, 길게 — 앞쪽 문서 목차에 상한을 다 쓰지 않도록
    ("공고가 정한 제안서 작성목차(별첨)", re.compile(r"(?m)^[ \t]*(?:[□○◦▢■<〈【\[]\s*)?(?:별첨\s*\d*\.?\s*)?(제안서|사업계획서|계획서)\s*(작성\s*)?목\s*차[^\n]{0,25}$"), 7000),
    ("평가항목·배점", re.compile(r"평가\s*(항목|기준|지표|요소|방법)|배\s*점|정량\s*평가|정성\s*평가|기술\s*능력\s*평가|제안서\s*평가"), 9000),
    ("제안서·사업계획서 작성 요령", re.compile(r"(제안서|사업계획서|계획서)\s*(작성\s*(지침|요령|방법|기준)|구성|양식|서식)|작성\s*(요령|방법|지침|기준)"), 7000),
    ("분량·형식", re.compile(r"\d+\s*(쪽|페이지|매|page|p)\s*(이내|이하|내외)|글자\s*크기|폰트|용지|A4|PPT|발표\s*자료"), 3000),
    ("제출 서류·방법", re.compile(r"제출\s*(서류|방법|기한|처|부수)|구비\s*서류|접수\s*방법|신청\s*방법|온라인\s*접수|전자\s*제출"), 4000),
    ("사업 기간·예산", re.compile(r"(사업|수행|계약|과업|연구개발)\s*기간|착수|사업\s*예산|사업비|정부\s*지원금|추정\s*가격|기초\s*금액"), 3000),
    ("요구사항 목록", re.compile(r"\b(SFR|ECR|PER|INR|DAR|TER|SER|QUR|COR|PMR|PSR|CSR)\s*-\s*\d{2,3}|요구\s*사항\s*(고유\s*번호|명칭|정의|목록|총괄)"), 12000),
]
WINDOW_BEFORE, WINDOW_AFTER = 200, 1800
WINDOW_AFTER_TOC = 4500
STOP = set("사업 용역 구축 개발 운영 지원 및 위한 관련 기반 활용 제작 공고 입찰 2025 2026 2027 년 년도 차년도 고도화 시스템 플랫폼 콘텐츠".split())


def doc_kind(it: dict) -> str:
    src, form = it.get("source", ""), it.get("form", "")
    if src in ("g2b", "g2b_pre") or "입찰" in form:
        return "입찰 제안서"
    if src in ("ntis", "msit") or re.search(r"R\s*&\s*D|연구개발|기술개발|신규\s*과제", it.get("title", "")):
        return "R&D 사업계획서"
    return "지원사업 사업계획서"


def windows(text: str, pat: re.Pattern, cap: int, after: int = WINDOW_AFTER) -> str:
    """키워드가 나온 곳 앞뒤를 잘라 이어 붙인다 (겹치는 구간은 합침)."""
    spans: list[list[int]] = []
    for m in pat.finditer(text):
        a, b = max(0, m.start() - WINDOW_BEFORE), min(len(text), m.end() + after)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    out, total = [], 0
    for a, b in spans:
        seg = text[a:b].strip()
        if total + len(seg) > cap:
            seg = seg[: max(0, cap - total)]
        if seg:
            out.append(seg)
            total += len(seg)
        if total >= cap:
            out.append("…(이하 생략 — 공고내용.txt에서 직접 찾을 것)")
            break
    return "\n\n[…]\n\n".join(out)


def words(s: str) -> set[str]:
    return {w for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", s) if w not in STOP}


def projects() -> list[dict]:
    for p in (PENDING_HOMEPAGE, HOMEPAGE):
        if p.is_file():
            return json.loads(p.read_text("utf-8")).get("projects", [])
    return []


def similar(it: dict, r: dict, text: str, n: int = 8) -> tuple[list[dict], list[dict]]:
    """홈페이지 포트폴리오에서 공고와 단어가 많이 겹치는 순서로. 반환: (상위 n, 나머지)"""
    ps = projects()
    q = words(" ".join([it.get("title", ""), (r.get("card") or {}).get("make", ""), text[:6000]]))
    scored = sorted(ps, key=lambda p: -len(q & words(" ".join([p.get("name", ""), p.get("short", ""), p.get("customers", "")]))))
    return scored[:n], scored[n:]


def reference_md(it: dict, r: dict, text: str, kind: str) -> str:
    md = [f"# 참고 — {it.get('title', '')}", "",
          f"- 문서 종류: **{kind}** (PROPOSAL_GUIDE.md의 같은 이름 목차를 쓴다. 공고에 목차가 정해져 있으면 그 목차가 우선)",
          f"- 출처: {it.get('source', '')} · {it.get('ntis_url', '')}",
          f"- 판정 점수 {r.get('score', '-')} · 사유: {r.get('reason', '')}",
          f"- 만들 것(판정 때 요약): {(r.get('card') or {}).get('make', '-')}",
          "- 회사 정보: company_profile.md (1~5절), 아래 유사 실적 후보"
          + (f", **제안서 공통 자료 `{LIBRARY.as_posix()}`** (인력·재무·실적 상세·재사용 문단 — PROPOSAL_GUIDE.md 1절)" if LIBRARY.is_file()
             else " (제안서 공통 자료 없음 — 드라이브 회사자료 폴더에 제안서공통자료를 두면 인력·실적 빈칸이 줄어듦)"), ""]
    for title, pat, cap in SECTIONS:
        seg = windows(text, pat, cap, WINDOW_AFTER_TOC if "작성목차" in title else WINDOW_AFTER)
        md += [f"## 공고문 발췌: {title}", "", seg or "(공고문에서 찾지 못함 — 공고내용.txt를 직접 확인하고, 없으면 초안의 '확인 필요 사항'에 적는다)", ""]
    top, rest = similar(it, r, text)
    md += ["## 유사 실적 후보 (홈페이지 포트폴리오, 공고와 단어가 많이 겹치는 순)", "",
           "공고 과업과 **같은 종류의 납품물**인 것만 골라 쓴다. 금액·기간 등 여기 없는 숫자는 지어내지 말고 [담당자 기재].", ""]
    if not top:
        md.append("(state/company_homepage.json 없음 — company_profile.md 2절 대표 실적만 사용)")
    for p in top:
        md += [f"### {p.get('year', '')} · {p.get('customers', '')} · {p.get('state', '')} · {p.get('name', '')}", "", p.get("short", ""), ""]
        if p.get("long"):
            md += [p["long"][:1200], ""]
    if rest:
        md += ["### 그 밖의 실적 (한 줄)", ""] + [f"- {p.get('year', '')} · {p.get('customers', '')} · {p.get('name', '')} — {p.get('short', '')[:100]}" for p in rest] + [""]
    return "\n".join(md)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outs", nargs="+")
    ap.add_argument("--todo", default="out/proposal_todo.json")
    a = ap.parse_args()
    todo = []
    for o in map(Path, a.outs):
        if not (o / "announcements.json").is_file() or not (o / "results.json").is_file():
            continue
        items = {it["uid"]: it for it in json.loads((o / "announcements.json").read_text("utf-8"))["items"]}
        for r in json.loads((o / "results.json").read_text("utf-8")).get("items", []):
            it = items.get(str(r.get("uid")))
            if not it or r.get("verdict") != "적합" or is_repost(it, r):   # 이전 판정도 적합이면 그때 초안이 나감 (사전규격 조건부 → 본공고 적합은 여기서 처음 만듦)
                continue
            d = proposal_dir(o, it["uid"])
            d.mkdir(parents=True, exist_ok=True)
            got, missed = gather_docs(it, o)
            got += prespec_docs(it, o)
            text = notice_text(it, r, got, missed)
            (d / "공고내용.txt").write_text(text, "utf-8")
            kind = doc_kind(it)
            (d / "참고.md").write_text(reference_md(it, r, text, kind), "utf-8")
            todo.append({"out": o.as_posix(), "uid": it["uid"], "title": it.get("title", ""), "kind": kind, "dir": d.as_posix(),
                         "notice_chars": len(text), "draft": (d / "제안서초안.md").as_posix()})
            log(f"  재료: [{kind}] {it.get('title', '')[:50]} → {d.as_posix()} (공고내용 {len(text):,}자)")
    Path(a.todo).parent.mkdir(parents=True, exist_ok=True)
    Path(a.todo).write_text(json.dumps(todo, ensure_ascii=False, indent=1), "utf-8")
    log(f"제안서 초안 재료: {len(todo)}건 → {a.todo}" if todo else "제안서 초안: 오늘 적합 공고 없음")
    return 0


if __name__ == "__main__":
    sys.exit(main())
