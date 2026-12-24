#!/usr/bin/env python3
"""
회사 정보 원천(홈페이지 x2r.kr, 공유 드라이브의 회사 자료 폴더)에서 바뀐 것만 찾아 company_profile.md 갱신 재료를 만든다.

  python company_sync.py scan   --out out/company   # 변경 감지 → out/company/changes.md (없으면 "변경 없음"만 출력)
  python company_sync.py commit --out out/company   # 프로필을 고친 뒤: 이번 스캔을 다음 비교 기준으로 state/에 기록
  python company_sync.py notify --out out/company   # Claude가 쓴 out/company/notify.md를 담당자 테스트 웹훅(DISCORD_TEST_WEBHOOK_URL)으로 보낸다

원천
  - 홈페이지 (공개): 연혁 https://x2r.kr/ · 회사소개 /about · 포트폴리오 "X2R Projects.csv"(projects 페이지가 읽는 원본 데이터)
  - 공유 드라이브: 사업공고 폴더 아래 '회사자료' 폴더(하위 폴더 포함, drive_webapp.gs의 COMPANY_FOLDERS로 바꿀 수 있음) — 사업자등록증·직접생산확인증명서·SW사업자 확인서·
    인증서·회사소개서·실적 목록 등. DRIVE_WEBAPP_URL이 없거나 웹앱이 예전 버전(회사 자료 기능 없음)이면 이 부분만 건너뛴다.
기록
  - state/company_homepage.json : 홈페이지 정리본(공개 정보). 다음 비교 기준이자 제안서 초안의 유사 실적 목록(proposal_prep.py)
  - state/company_sources.json  : 드라이브 파일별 수정시각·크기·경로만 (내용은 커밋하지 않는다)
  scan은 out/company/*.pending.json에 새 기준을 만들어 두기만 하고, commit이 state/로 옮긴다 — 프로필을 고치기 전에 routine이
  중단되면 다음 실행에서 같은 변경을 다시 잡는다.
"""
from __future__ import annotations

import argparse
import base64
import csv
import difflib
import html
import io
import json
import os
import re
import shutil
import sys
from pathlib import Path

import requests

import ntis_collect as nc
from seen_state import today_kst

HOME = "https://x2r.kr"
PAGES = {"history": f"{HOME}/", "about": f"{HOME}/about"}
PROJECTS_CSV = f"{HOME}/X2R%20Projects.csv"
STATE = Path("state")
HOMEPAGE_STATE = STATE / "company_homepage.json"
SOURCES_STATE = STATE / "company_sources.json"
UA = {"User-Agent": "Mozilla/5.0 X2R-company-sync/1.0", "Accept-Language": "ko-KR,ko;q=0.9"}
MAX_FILES = 40                    # 한 번에 읽을 드라이브 파일 수 (첫 실행에 몰리면 나머지는 다음 실행에)
MAX_BYTES = 20 * 1024 * 1024
READ_EXTS = nc.TEXT_EXTS | {".jpg", ".jpeg", ".png"}   # 이미지(스캔한 증명서)는 글자 대신 원본을 Read로 본다
GOOGLE = {"application/vnd.google-apps.document", "application/vnd.google-apps.spreadsheet", "application/vnd.google-apps.presentation"}
CTRL = re.compile(r"[\x00-\x1f" + chr(0xFEFF) + "]")


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- 홈페이지
BLOCK = re.compile(r"</?(?:p|div|li|ul|ol|h[1-6]|br|section|tr|td|th)\b[^>]*>", re.I)
MENU = re.compile(r"(Home|About|History|Projects|KO|EN|/|한국어|English|[\W_]+)( (Home|About|History|Projects|KO|EN|/|한국어|English|[\W_]+))*")


def page_lines(raw: str) -> list[str]:
    """HTML → 보이는 글자를 블록 단위 줄로. 메뉴·푸터·언어 전환 줄은 뺀다."""
    raw = re.sub(r"<(script|style|noscript|iframe|header|footer|nav)\b[\s\S]*?</\1>", " ", raw, flags=re.I)
    raw = re.sub(r"<!--[\s\S]*?-->", " ", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", BLOCK.sub("\n", raw)))
    out: list[str] = []
    for ln in text.split("\n"):
        ln = re.sub(r"\s+", " ", ln).strip()
        if ln and not MENU.fullmatch(ln) and ln not in out:
            out.append(ln)
    return out


def strip_html(s: str) -> str:
    s = re.sub(r"<li[^>]*>", "\n- ", s or "", flags=re.I)
    s = re.sub(r"<br\s*/?>|</?(?:p|ul|ol|div)[^>]*>", "\n", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\xa0]+", " ", s)).strip()


def fetch_projects() -> list[dict]:
    r = requests.get(PROJECTS_CSV, headers=UA, timeout=60)
    r.raise_for_status()
    if "<html" in r.text[:300].lower():
        raise RuntimeError("포트폴리오 CSV 대신 웹페이지 응답 (파일 이름이 바뀌었는지 projects.html의 Papa.parse 확인)")
    out, ids = [], set()
    for row in csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))):
        row = {CTRL.sub("", k or "").strip(): (v or "").strip() for k, v in row.items() if k}
        name = row.get("Project Name") or row.get("Title") or ""
        if not name:
            continue
        pid = row.get("ID") or name
        if pid in ids:   # 복사해 만든 행은 ID가 같을 수 있다
            pid = f"{pid}|{name}"
        ids.add(pid)
        out.append({
            "id": pid,
            "year": row.get("Year", ""),
            "customers": row.get("Customers", "").strip("[]"),
            "state": row.get("State", ""),
            "name": name,
            "short": strip_html(row.get("Short Description", "")),
            "long": strip_html(row.get("Long Description", ""))[:4000],
            "video": row.get("Video Link", ""),
            "updated": row.get("Updated Date", ""),
        })
    return out


def fetch_homepage() -> dict:
    snap: dict = {"fetched": str(today_kst())}
    for key, url in PAGES.items():
        r = requests.get(url, headers=UA, timeout=60)
        r.raise_for_status()
        r.encoding = "utf-8"
        snap[key] = page_lines(r.text)
    snap["projects"] = fetch_projects()
    return snap


def project_line(p: dict) -> str:
    return " · ".join(x for x in [p.get("year"), p.get("customers"), p.get("state"), p.get("name")] if x)


def diff_homepage(old: dict, new: dict) -> list[str]:
    """바뀐 부분만 markdown 줄로. 처음 실행(old 없음)이면 전체를 '처음 확인'으로 싣는다."""
    md: list[str] = []
    for key, label, url in (("history", "연혁", PAGES["history"]), ("about", "회사소개", PAGES["about"])):
        a, b = old.get(key) or [], new.get(key) or []
        if a == b:
            continue
        md += [f"### {label} ({url}) — " + ("처음 확인" if not a else "바뀜 (- 이전 / + 지금)"), ""]
        if not a:
            md += [f"    {ln}" for ln in b]
        else:
            md += [f"    {ln}" for ln in difflib.unified_diff(a, b, "이전", "지금", n=1, lineterm="") if not ln.startswith(("---", "+++"))]
        md.append("")
    olds = {p["id"]: p for p in old.get("projects") or []}
    news = {p["id"]: p for p in new.get("projects") or []}
    fields = ("year", "customers", "state", "name", "short", "long")
    added = [p for i, p in news.items() if i not in olds]
    changed = [(olds[i], p) for i, p in news.items() if i in olds and any(olds[i].get(f) != p.get(f) for f in fields)]
    removed = [p for i, p in olds.items() if i not in news]
    if added or changed or removed:
        md += [f"### 포트폴리오 (x2r.kr/projects, 원본 X2R Projects.csv) — 새 {len(added)} · 바뀜 {len(changed)} · 사라짐 {len(removed)}", ""]
        for p in sorted(added, key=lambda x: x.get("year", ""), reverse=True):
            md += [f"- [새] {project_line(p)}", f"  - 요약: {p['short']}"]
            if p.get("long"):
                md.append("  - 상세: " + p["long"][:1500].replace("\n", " / "))
        for a, b in changed:
            diffs = [f"{f}: '{(a.get(f) or '')[:200]}' → '{(b.get(f) or '')[:200]}'" for f in fields if a.get(f) != b.get(f)]
            md += [f"- [바뀜] {project_line(b)}"] + [f"  - {d}" for d in diffs]
        for p in removed:
            md.append(f"- [사라짐] {project_line(p)}")
        md.append("")
    return md


# --------------------------------------------------------------------------- 드라이브
def drive_client():
    url = os.environ.get("DRIVE_WEBAPP_URL", "").strip()
    if not url:
        return None, "DRIVE_WEBAPP_URL 없음"
    from sheet_export import Drive   # 무거운 import는 필요할 때만
    return Drive(url), ""


def safe(s: str, n: int = 80) -> str:
    return re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", s)).strip()[:n].strip()


def file_key(f: dict) -> str:
    return f"{f.get('modified', '')}|{f.get('size', '')}"


LIB_RX = re.compile(r"^제안서\s*공통\s*자료")   # 회사자료 폴더의 제안서 공통 자료 — 바뀌었든 아니든 매 실행 받아 둔다(공개 저장소에 두지 않으려고)
LIB_NAME = "proposal_library.md"


def fetch_library(drive, libs: list[dict], out: Path) -> None:
    """제안서공통자료(.md/.txt/.docx/구글 문서)를 out/proposal_library.md로 받아 둔다. 제안서 초안(PROPOSAL_GUIDE.md)이 읽는다."""
    if not libs:
        log("제안서공통자료: 회사자료 폴더에 없음 — 초안은 company_profile.md만으로 씀")
        return
    f = max(libs, key=lambda x: x.get("modified", ""))
    try:
        g = drive.call(action="company_get", id=f["id"])
        if g.get("skipped"):
            raise RuntimeError(g["skipped"])
        raw = base64.b64decode(g["b64"])
        name = g.get("name") or f["name"]
        if Path(name).suffix.lower() in (".md", ".txt"):
            text = raw.decode("utf-8", "replace")
        else:
            tmp = out / ("_lib" + Path(name).suffix.lower())
            tmp.write_bytes(raw)
            text = nc.extract_text(tmp)
        (out / LIB_NAME).write_text(text, "utf-8")
        log(f"제안서공통자료: {f.get('path', '')}/{f['name']} → {(out / LIB_NAME).as_posix()} ({len(text):,}자)")
    except Exception as e:  # noqa: BLE001
        log(f"제안서공통자료 받기 실패: {str(e)[:150]}")


def scan_drive(out: Path, old: dict) -> tuple[list[str], dict, str]:
    """반환: (changes.md 줄, 새 기준, 건너뛴 이유)"""
    drive, why = drive_client()
    if not drive:
        return [], old, why
    try:
        d = drive.call(action="company_list")
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "알 수 없는 요청" in msg:
            return [], old, "웹앱이 예전 버전 — drive_webapp.gs를 새로 붙여 넣고 '새 버전'으로 재배포해야 함"
        return [], old, f"목록 실패: {msg[:150]}"
    if d.get("unset"):
        return [], old, "드라이브 사업공고 폴더 아래 '회사자료' 폴더가 없음 (또는 drive_webapp.gs의 COMPANY_FOLDERS 확인)"
    files = {f["id"]: f for f in d.get("files", []) if not LIB_RX.match(f["name"])}
    fetch_library(drive, [f for f in d.get("files", []) if LIB_RX.match(f["name"])], out)
    new = {i: v for i, v in old.items() if i in files}
    gone = [v for i, v in old.items() if i not in files]
    todo = sorted((f for i, f in files.items() if (old.get(i) or {}).get("key") != file_key(f)),
                  key=lambda f: f.get("modified", ""), reverse=True)   # 최근에 고친 파일부터
    later = todo[MAX_FILES:]
    md: list[str] = []
    raw_dir, txt_dir = out / "drive", out / "drive_text"
    for n, f in enumerate(todo[:MAX_FILES], 1):
        where = f"{f.get('path', '')}/{f['name']}".lstrip("/")
        kind = "새 파일" if f["id"] not in old else "바뀐 파일"
        head = f"- [{kind}] {where} (수정 {f.get('modified', '')[:10]}, {int(f.get('size') or 0):,} bytes)"
        ext = Path(f["name"]).suffix.lower()
        if f.get("mime") not in GOOGLE and ext not in READ_EXTS:
            md.append(head + " — 내용 읽기 대상 아님(이름만 참고)")
            new[f["id"]] = {"key": file_key(f), "path": where}
            continue
        if int(f.get("size") or 0) > MAX_BYTES:
            md.append(head + " — 용량이 커서 건너뜀(원본 직접 확인)")
            new[f["id"]] = {"key": file_key(f), "path": where}
            continue
        try:
            g = drive.call(action="company_get", id=f["id"])
            if g.get("skipped"):
                raise RuntimeError(g["skipped"])
            raw_dir.mkdir(parents=True, exist_ok=True)
            p = raw_dir / f"{n:02d}_{safe(g.get('name') or f['name'])}"
            p.write_bytes(base64.b64decode(g["b64"]))
        except Exception as e:  # noqa: BLE001 — 기준을 갱신하지 않아 다음 실행에서 다시 시도
            md.append(head + f" — 받기 실패: {str(e)[:120]}")
            continue
        cap = nc.MAX_TEXT_PER_FILE
        nc.MAX_TEXT_PER_FILE = 300_000
        try:
            text = nc.extract_text(p) if p.suffix.lower() in nc.TEXT_EXTS else ""
        finally:
            nc.MAX_TEXT_PER_FILE = cap
        if sum("가" <= c <= "힣" for c in text) >= 50 and not text.startswith("[텍스트 추출 실패"):
            txt_dir.mkdir(parents=True, exist_ok=True)
            t = txt_dir / (p.stem + ".md")
            t.write_text(f"# {where}\n\n- 수정: {f.get('modified', '')}\n- 드라이브: {f.get('url', '')}\n\n{text}\n", "utf-8")
            md.append(head + f" → 글자: {t.as_posix()} ({len(text):,}자)")
        else:   # 스캔 PDF·사진으로 된 증명서
            md.append(head + f" → 글자 추출 안 됨, 원본을 Read 도구로 열어 볼 것: {p.as_posix()}")
        new[f["id"]] = {"key": file_key(f), "path": where}
    for v in gone:
        md.append(f"- [사라짐] {v.get('path', '?')}")
    if later:
        md.append(f"- (이번에 못 읽은 새·바뀐 파일 {len(later)}개는 다음 실행에서 이어서 읽음)")
    return md, new, ""


# --------------------------------------------------------------------------- 명령
def load(p: Path) -> dict:
    return json.loads(p.read_text("utf-8")) if p.is_file() else {}


def cmd_scan(out: Path) -> int:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    md = [f"# 회사 정보 원천 변경 ({today_kst()})", "",
          "company_profile.md와 대조해 반영할 것이 있는지 판단한다 (규칙: ROUTINE_PROMPT.md 0-b절).", ""]
    changed, notes = False, []
    try:
        snap = fetch_homepage()
        hp = diff_homepage(load(HOMEPAGE_STATE), snap)
        (out / "homepage.pending.json").write_text(json.dumps(snap, ensure_ascii=False, indent=1), "utf-8")
        if hp:
            md += ["## 홈페이지", ""] + hp
            changed = True
        log(f"홈페이지: 포트폴리오 {len(snap['projects'])}건, " + ("바뀐 것 있음" if hp else "변경 없음"))
    except Exception as e:  # noqa: BLE001
        notes.append(f"홈페이지 읽기 실패: {str(e)[:200]}")
    dmd, new, why = scan_drive(out, load(SOURCES_STATE).get("drive", {}))
    (out / "sources.pending.json").write_text(json.dumps({"drive": new}, ensure_ascii=False, indent=1), "utf-8")
    if why:
        notes.append(f"공유 드라이브 건너뜀: {why}")
    if dmd:
        md += ["## 공유 드라이브 (회사 자료 폴더)", ""] + dmd + [""]
        changed = True
    log("공유 드라이브: " + (why or f"새·바뀐·사라진 파일 {len(dmd)}줄"))
    if notes:
        md += ["## 참고", ""] + [f"- {x}" for x in notes] + [""]
        for x in notes:
            log("  ! " + x)
    (out / "changes.md").write_text("\n".join(md), "utf-8")
    log(f"변경 있음 → {(out / 'changes.md').as_posix()}" if changed else "변경 없음")
    return 0


def cmd_commit(out: Path) -> int:
    hp, src = out / "homepage.pending.json", out / "sources.pending.json"
    STATE.mkdir(exist_ok=True)
    if hp.is_file():
        HOMEPAGE_STATE.write_text(hp.read_text("utf-8"), "utf-8")
    if src.is_file():
        d = load(src)
        d["updated"] = str(today_kst())
        SOURCES_STATE.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
    log(f"기준 기록: {HOMEPAGE_STATE.as_posix() if hp.is_file() else '-'}, {SOURCES_STATE.as_posix() if src.is_file() else '-'}")
    return 0


def cmd_notify(out: Path, dry: bool) -> int:
    f = out / "notify.md"
    if not f.is_file() or not f.read_text("utf-8").strip():
        log("알림 없음 (notify.md 없음)")
        return 0
    from discord_post import send
    # 판정 규칙 검토 제안이 담긴 알림이라 메인 채널이 아니라 담당자 테스트 웹훅으로 보낸다 (2026-12-24 사용자 요청).
    # 웹훅이 없으면 건너뛴다 — 같은 내용이 company_changes.md에 남는다.
    hook = os.environ.get("DISCORD_TEST_WEBHOOK_URL", "").strip()
    if not hook and not dry:
        log("건너뜀: DISCORD_TEST_WEBHOOK_URL 없음 (내용은 company_changes.md에 남아 있음)")
        return 0
    body = "🏢 **회사 정보 갱신** — company_profile.md\n" + f.read_text("utf-8").strip()
    chunks, buf = [], ""
    for ln in body.split("\n"):
        if len(buf) + len(ln) + 1 > 1900:
            chunks.append(buf)
            buf = ""
        buf += ("\n" if buf else "") + ln
    chunks.append(buf)
    for c in chunks:
        send(hook, {"content": c, "allowed_mentions": {"parse": []}}, dry=dry)
    log(f"알림 발송: {len(chunks)}개 메시지")
    return 0


def cmd_put(p: Path) -> int:
    """로컬 파일(예: 제안서공통자료.md)을 드라이브 회사자료 폴더에 올린다."""
    drive, why = drive_client()
    if not drive:
        log(f"건너뜀: {why}")
        return 1
    mime = "text/markdown" if p.suffix.lower() == ".md" else "application/octet-stream"
    r = drive.call(action="company_put", name=p.name, b64=base64.b64encode(p.read_bytes()).decode(), mime=mime)
    log(f"올림: {p.name} → 회사자료 폴더 ({'링크 있음' if r.get('url') else r})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["scan", "commit", "notify", "put"])
    ap.add_argument("--out", default="out/company")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--file", help="put: 회사자료 폴더 맨 위에 올릴 파일 (같은 이름은 교체)")
    a = ap.parse_args()
    out = Path(a.out)
    return {"scan": lambda: cmd_scan(out), "commit": lambda: cmd_commit(out), "notify": lambda: cmd_notify(out, a.dry_run),
            "put": lambda: cmd_put(Path(a.file))}[a.cmd]()


if __name__ == "__main__":
    sys.exit(main())
