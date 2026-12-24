#!/usr/bin/env python3
"""
일일 routine의 명령 묶음 — Claude가 하루에 부르는 명령을 세 개로 줄인다 (ROUTINE_PROMPT.md).

  python run_daily.py collect    # git pull · 오늘 실행 확인 · pip → 회사 정보 scan → 수집 13개 → 1단계 판정 묶음(out/triage/)
      (Claude: out/triage/part-*.md 를 읽고 판정 → out/verdicts.json)
  python run_daily.py apply      # verdicts.json 검사 → 소스별 results.json → 제안서 초안 재료. 초안 쓸 공고가 없으면 이어서 publish
      (Claude: 적합이 있으면 PROPOSAL_GUIDE.md대로 제안서초안.md 작성)
  python run_daily.py publish    # 초안 docx → 요약 줄 → Discord → 엑셀 → 지역 검토 → 주간 파일 → seen 기록 → 커밋·푸시
  python run_daily.py status     # 어디까지 했는지 · 결과 요약 다시 보기
  python run_daily.py server --to ../nits-data   # 수집 서버용: 수집만 하고 그 폴더에 내보낸다 (server/README.md)

왜 묶는가: Claude는 명령을 한 번 부를 때마다 그때까지의 대화 전체를 다시 읽는다. 수집 14개·발송 13개·기록 15개를 하나씩
부르고 digest·brief를 공고마다 따로 읽으면 하루 100번 안팎이 된다. 여기서는 긴 로그를 out/logs/에 두고 한 줄 요약만 출력하며,
1단계(방향·명확성) 판정에 읽는 brief 앞부분을 묶음 파일 몇 개로 모은다. 수집·판정·발송 내용 자체는 바꾸지 않는다.

- 끝난 단계는 out/run/state.json에 적어 두고 다시 부르면 건너뛴다. 한 번에 --budget 초(기본 420)까지만 새 단계를 시작하고
  "⏸" 줄을 내고 끝나므로, 그 줄이 나오거나 도구 시간 제한에 걸리면 같은 명령을 다시 부르면 된다.
- 발송 단계(요약 줄·Discord)가 도중에 끊기면 다시 보내지 않는다(중복 방지). 대신 그 소스에 보낼 적합·컨소가 있었으면
  seen.json에 기록하지 않아 다음 실행에서 다시 수집·판정·발송된다(놓침 방지).
- 판정이 빠진 공고가 하나라도 있으면 apply가 멈춘다 (seen.json에 "미판정"으로 묻히지 않도록).
- 수집 서버(국내 IP)가 그날 수집분을 비공개 저장소 nits-data에 올려 두었으면 collect는 그것을 가져다 쓰고(소스 줄에 [서버 수집 HH:MM]),
  없거나 날짜가 다르거나 서버에서 실패한 소스는 지금처럼 직접 수집한다. 2026-12-23부터 클라우드에서 정부 사이트 https 접속이
  끊겨(나라장터 첨부·data.go.kr·과기부 등) 만든 길이다.
- --dry-run: publish에서 Discord는 내용만 출력하고, 엑셀·주간 파일·seen·커밋은 건너뛴다. --root 다른폴더 로 시험 폴더 지정.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable, NamedTuple

ROOT = Path(__file__).resolve().parent
PY = [sys.executable, "-X", "utf8"]   # 수집기와 같은 파이썬 (pip와 python 버전이 다른 컨테이너 대비)
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "GIT_TERMINAL_PROMPT": "0"}
KST = dt.timezone(dt.timedelta(hours=9))
VERDICTS = ("적합", "조건부", "부적합")
FINAL = ("done", "failed", "skipped", "uncertain")
GIT_ID = ["-c", "user.name=ntis-routine", "-c", "user.email=routine@x2r.kr"]
MODULES = {"requests": "requests", "pypdf": "pypdf", "olefile": "olefile", "cryptography": "cryptography",
           "openpyxl": "openpyxl", "docx": "python-docx"}

STAGE1_CAP = 8000      # 공고 하나의 1단계 구간 상한(자) — 넘으면 자르고 ✂ 표시
PART_CHARS = 16000     # 묶음 파일 하나의 크기(자) — Read 도구 한 번에 읽히는 크기
LINE_WRAP = 1800       # Read 도구는 2,000자 넘는 줄을 자르므로 긴 줄은 나눠 적는다
HEAD_LINES = 80        # 게시판·NTIS brief의 1단계 구간 = 앞 80줄 (머리 + 본문 발췌 + 짧으면 첫 첨부 발췌)

# 수집 서버 → 비공개 저장소(nits-data)로 내보낼 때
EXPORT_NTIS = ("announcements.json", "digest.md", "brief", "text", "attachments", "images")   # NTIS는 out/ 바로 아래라 이름으로 고른다
EXPORT_ITEM_RAW = 9 * 1024 * 1024      # 공고 하나의 원본 첨부 상한 = discord_post.py의 MAX_ZIP (그보다 많이 실어도 Discord에 못 붙인다)
EXPORT_MAX_TOTAL = int(os.environ.get("NITS_EXPORT_MAX_MB") or 80) * 1024 * 1024   # 하루치 전체 상한 — 넘으면 큰 원본 첨부부터 덜어낸다
DOC_MAIN = re.compile(r"공고|제안\s*요청|과업|규격|사양|지침|안내서|설명서")   # discord_post.py와 같다 — 넘칠 때 먼저 싣는 문서
DATA_ENV = "NITS_DATA_DIR"             # 서버 수집분을 받아 둔 폴더 (없으면 이 저장소 옆의 nits-data)


class Src(NamedTuple):
    key: str             # 폴더 이름이자 verdicts.json의 src
    label: str           # 요약 줄·주간 파일의 표시 이름
    title: str           # Discord 제목
    seen: str | None     # seen_state.py mark --source (None이면 공고별 사이트로 나눠 기록 — 묶음)
    days: int
    dedupe: tuple[str, ...]   # 앞서 수집한 소스 중 제목 중복을 볼 것 — 이 순서대로 수집해야 한다


_BASE = ("ntis", "chungbuk", "chungnam", "mss")
SOURCES = [
    Src("ntis", "NTIS", "NTIS", "ntis", 14, ()),
    Src("g2b", "나라장터", "나라장터", "g2b", 4, ()),
    Src("g2b_pre", "나라장터사전규격", "나라장터 사전규격", "g2b_pre", 4, ()),
    Src("chungbuk", "충북", "충북", None, 14, ("ntis", "g2b")),
    Src("chungnam", "충남", "충남", None, 14, ("ntis", "g2b", "chungbuk")),
    Src("mss", "중기부", "중기부", "mss", 4, ("ntis", "chungbuk", "chungnam")),
    Src("bizinfo", "기업마당(충북·충남)", "기업마당(충북·충남)", "bizinfo", 14, _BASE),
    Src("bizinfo_other", "기업마당(타지역)", "기업마당(타지역)", "bizinfo_other", 4, (*_BASE, "bizinfo")),
    Src("nipa", "NIPA", "NIPA", "nipa", 4, _BASE),
    Src("msit", "과기부", "과기부", "msit", 4, (*_BASE, "nipa")),
    Src("bizinfo_central", "기업마당(중앙부처)", "기업마당(중앙부처)", "bizinfo_central", 4,
        (*_BASE, "bizinfo", "bizinfo_other", "nipa", "msit")),
    Src("kstartup", "K-Startup", "K-Startup", "kstartup", 4,
        (*_BASE, "bizinfo", "bizinfo_other", "nipa", "msit", "bizinfo_central")),
    Src("agency", "부처·기관", "부처·기관", None, 4,
        ("ntis", "g2b", "g2b_pre", "chungbuk", "chungnam", "mss", "bizinfo", "bizinfo_other", "nipa", "msit",
         "bizinfo_central", "kstartup")),
]
BY_KEY = {s.key: s for s in SOURCES}
GROUPS = {"chungbuk", "chungnam", "agency"}     # boards_collect.py --group (나머지 게시판은 --site)
NEEDS_KEY = {"g2b", "g2b_pre"}                  # G2B_SERVICE_KEY가 없으면 건너뛴다
G2B_LIKE = {"g2b", "g2b_pre"}                   # brief가 "과업 개요" 다음에 참가자격 발췌로 이어지는 소스


def today() -> str:
    return dt.datetime.now(KST).date().isoformat()   # date.today()는 UTC라 09:00 KST 전에는 전날이 나온다


def say(msg: str = "") -> None:
    try:
        print(msg, flush=True)
    except OSError:   # 출력을 head 등으로 받아 파이프가 먼저 닫혀도 남은 단계는 끝까지 한다
        sys.stdout = open(os.devnull, "w", encoding="utf-8")


def scrub(s: str) -> str:
    """웹훅·웹앱 주소가 출력에 섞이지 않게 가린다."""
    s = re.sub(r"https://(discord\.com/api/webhooks|script\.google\.com|script\.googleusercontent\.com)/\S+", r"https://\1/…", s)
    return re.sub(r"(?i)(serviceKey=)[^&\s'\"]+", r"\1…", s)   # 공공데이터포털 인증키


def read_json(p: Path):
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None


class Pause(Exception):
    pass


class Lock:
    """같은 폴더에서 run_daily.py가 둘 돌지 않게 한다 (도구 시간 제한으로 앞 호출이 뒤에서 계속 도는 경우)."""
    STALE, BEAT = 60, 10

    def __init__(self, path: Path):
        self.path, self.stop = path, threading.Event()

    def acquire(self, wait: float) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + wait
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                break
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except FileNotFoundError:
                    continue
                if age > self.STALE:   # 죽은 실행이 남긴 잠금
                    self.path.unlink(missing_ok=True)
                    continue
                if time.monotonic() > deadline:
                    return False
                time.sleep(3)
        threading.Thread(target=self._beat, daemon=True).start()
        return True

    def _beat(self) -> None:
        while not self.stop.wait(self.BEAT):
            try:
                os.utime(self.path)
            except OSError:
                return

    def release(self) -> None:
        self.stop.set()
        self.path.unlink(missing_ok=True)


class Run:
    def __init__(self, root: Path, budget: float, dry: bool, no_git: bool):
        self.root, self.budget, self.dry, self.no_git = root, budget, dry, no_git
        self.t0 = time.monotonic()
        self.today = today()
        self.path = root / "run" / "state.json"
        self.logs = root / "logs"
        st = read_json(self.path) or {}
        self.state = st if st.get("date") == self.today else {"date": self.today, "steps": {}}

    # --- 폴더 ---
    def dir(self, key: str) -> Path:
        return self.root if key == "ntis" else self.root / key   # NTIS는 예전부터 out/ 바로 아래에 쓴다

    def ann(self, key: str) -> dict | None:
        return read_json(self.dir(key) / "announcements.json")

    def items(self) -> dict[str, dict[str, dict]]:
        return {s.key: {str(it["uid"]): it for it in (self.ann(s.key) or {}).get("items", [])} for s in SOURCES}

    def specs(self) -> list[str]:
        return [f"{s.label}={self.dir(s.key).as_posix()}" for s in SOURCES]

    # --- 단계 기록 ---
    def save(self) -> None:
        if self.dry:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(self.path)

    def name(self, name: str) -> str:
        return f"dry_{name}" if self.dry else name

    def step(self, name: str) -> dict:
        steps = self.state["steps"]   # dry-run도 수집 단계 기록은 실제 것을 본다
        return steps.get(self.name(name)) or (steps.get(name) if name.startswith("collect_") else None) or {}

    def status(self, name: str) -> str:
        return self.step(name).get("status", "")

    def mark(self, name: str, status: str, **extra) -> dict:
        st = {"status": status, **extra}
        self.state["steps"][self.name(name)] = st
        self.save()
        return st

    def check_budget(self, name: str) -> None:
        if time.monotonic() - self.t0 > self.budget:
            raise Pause(name)

    def log_path(self, name: str) -> Path:
        return self.logs / f"{self.name(name)}.log"

    def log_text(self, name: str) -> str:
        """그 단계의 마지막 실행 로그."""
        try:
            t = self.log_path(name).read_text("utf-8", errors="replace")
        except OSError:
            return ""
        return t.rsplit("\n$ ", 1)[-1].split("\n", 1)[-1] if "\n$ " in t else t

    def last_line(self, name: str, pat: str = "") -> str:
        lines = [ln.strip() for ln in self.log_text(name).splitlines() if ln.strip() and (not pat or re.search(pat, ln))]
        return scrub(lines[-1][:220]) if lines else ""

    def call(self, name: str, cmd: list[str], timeout: float | None = None) -> int:
        self.logs.mkdir(parents=True, exist_ok=True)
        with open(self.log_path(name), "ab") as f:
            f.write(("\n$ " + " ".join(cmd[len(PY):] if cmd[:len(PY)] == PY else cmd) + "\n").encode("utf-8"))
            f.flush()
            try:
                return subprocess.run(cmd, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, env=ENV, timeout=timeout).returncode
            except subprocess.TimeoutExpired:
                f.write(f"시간 초과({timeout:.0f}초)\n".encode("utf-8"))
                return 124
            except OSError as e:
                f.write(f"실행 실패: {e}\n".encode("utf-8"))
                return 127

    def exec(self, name: str, cmd: list[str], *, retries: int = 0, sends: bool = False, retry_cmd: list[str] | None = None,
             again: Callable[[], bool] | None = None, before: Callable[[], None] | None = None) -> dict:
        """한 단계를 한 번만 실행한다. 이미 끝난 단계는 기록을 돌려준다.
        sends: 밖으로 보내는 단계 — 도중에 끊겼으면 다시 보내지 않는다. again: 종료 코드가 0이어도 다시 할지."""
        st = self.step(name)
        if st.get("status") in FINAL:
            return st
        cut = 0
        if st.get("status") == "running":   # 지난 호출이 이 단계 도중에 끊겼다
            cut = st.get("cut", 0) + 1
            if sends:
                return self.mark(name, "uncertain", note="실행 도중 끊김 — 발송 여부를 알 수 없어 다시 보내지 않음")
            if cut >= 2:
                return self.mark(name, "failed", note="두 번 끊김(시간 초과) — 건너뜀")
        self.check_budget(name)
        self.mark(name, "running", cut=cut)
        tries, t = 0, time.monotonic()
        while True:
            if before and tries == 0:   # 다시 할 때는 지우지 않는다 — 재시도가 통째로 실패해도 첫 결과가 남도록
                before()
            rc = self.call(name, cmd if tries == 0 else (retry_cmd or cmd))
            if tries >= retries or not (rc != 0 or (again and again())):
                break
            tries += 1
        return self.mark(name, "done" if rc == 0 else "failed", rc=rc, retried=tries, secs=round(time.monotonic() - t))

    def guard(self, name: str, fn: Callable[[], dict | None]) -> dict:
        """파이썬으로 하는 단계를 한 번만."""
        st = self.step(name)
        if st.get("status") in FINAL:
            return st
        self.check_budget(name)
        t = time.monotonic()
        res = fn() or {}
        return self.mark(name, res.pop("status", "done"), secs=round(time.monotonic() - t), **res)

    def took(self, *prefixes: str) -> str:
        """그 단계들에 든 시간과 가장 오래 걸린 단계 — 다음에 무엇을 줄일지 보려고 남긴다."""
        ss = {n: st.get("secs", 0) for n, st in self.state["steps"].items() if n.startswith(prefixes) and st.get("secs")}
        if not ss:
            return ""
        top = sorted(ss.items(), key=lambda x: -x[1])[:3]
        calls = self.state.get("calls", {})
        return (f"{sum(ss.values())}초 (오래 걸린 단계: " + ", ".join(f"{n} {v}초" for n, v in top) + ")"
                + (" · 명령 호출 " + ", ".join(f"{k} {v}회" for k, v in calls.items()) if calls else ""))

    def py(self, *args: str) -> list[str]:
        return [*PY, *args]

    def git(self, name: str, *args: str) -> int:
        return self.call(name, ["git", *args])


# ---------------------------------------------------------------- collect

def preflight(run: Run) -> dict:
    """pip install → import 확인 → 빠진 패키지만 --ignore-installed로 다시 (2026-11-10: pip와 python 버전이 달랐던 일)."""
    run.call("pip", run.py("-m", "pip", "install", "-q", "-r", "requirements.txt"))
    def missing() -> list[str]:
        return [m for m in MODULES if subprocess.run([*PY, "-c", f"import {m}"], cwd=ROOT, env=ENV,
                                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode]
    bad = missing()
    for m in bad:
        run.call("pip", run.py("-m", "pip", "install", "-q", "--ignore-installed", MODULES[m]))
    bad = missing() if bad else bad
    return {"status": "failed", "note": "import 실패: " + ", ".join(bad)} if bad else {}


def collect_cmd(run: Run, s: Src) -> list[str]:
    out = run.dir(s.key).as_posix()
    if s.key in ("ntis", "g2b", "g2b_pre"):
        script = {"ntis": "ntis_collect.py", "g2b": "g2b_collect.py", "g2b_pre": "g2b_prespec_collect.py"}[s.key]
        return run.py(script, "--days", str(s.days), "--out", out)
    return run.py("boards_collect.py", "--group" if s.key in GROUPS else "--site", s.key, "--days", str(s.days),
                  "--out", out, "--dedupe", *[run.dir(k).as_posix() for k in s.dedupe])


COUNTS = [   # 수집 로그에서 뽑는 숫자 (표시 이름, 패턴) — 묶음은 사이트마다 나오므로 더한다
    ("전체", r"완료: 전체 (\d+)건"),
    ("이미 판정", r"이미 판정(?:한 공고 제외:?)? (\d+)건"),
    ("마감", r"마감(?:/종료| 지난) 공고 제외:? (\d+)건"),
    ("수의계약", r"수의계약 제외 (\d+)건"),
    ("본공고 게시", r"본공고 이미 게시 (\d+)건"),
    ("결과·채용", r"신청 대상이 아닌 공고 제외: (\d+)건"),
    ("키워드", r"키워드 필터\([^)]*\) 제외: (\d+)건"),
    ("지역 후한 통과", r"후하게 통과 (\d+)건"),
]
LINE_COUNTS = [("중복", r"^\s+중복 제외:"), ("과기부에서 판정", r"^\s+과기부에서 이미 판정:"),
               ("지역 후한 통과", r"^\s+충북·충남·지역사업이라 후하게 통과:")]


def source_line(run: Run, s: Src) -> tuple[str, int]:
    """소스 한 줄 요약과 수집 건수."""
    name = f"collect_{s.key}"
    st = run.step(name)
    if st.get("status") == "skipped":
        return f"- {s.label}: 건너뜀 — {st.get('note', '')}", 0
    ann = run.ann(s.key)
    if ann is None:
        why = st.get("note") or run.last_line(name) or "아직 실행 안 됨"
        return f"- {s.label}: ⚠ 수집 실패 — {why}", 0
    log = run.log_text(name)
    counts: dict[str, int] = {}
    for label, pat in COUNTS:
        for m in re.finditer(pat, log):
            counts[label] = counts.get(label, 0) + int(m.group(1))
    for label, pat in LINE_COUNTS:
        n = len(re.findall("(?m)" + pat, log))
        if n:
            counts[label] = counts.get(label, 0) + n
    n = len(ann.get("items", []))
    line = f"- {s.label}: {n}건" + (f" [서버 수집 {st['server']}]" if st.get("server") else "")
    if counts:
        line += " (" + " · ".join(f"{k} {v}" for k, v in counts.items()) + ")"
    if ann.get("failed"):
        line += f" ⚠ 일부 기관 수집 실패: {', '.join(ann['failed'])}"
    blind = sum(1 for it in ann.get("items", []) if no_docs(it))
    if blind:
        line += f" ⚠ 첨부를 하나도 못 받은 공고 {blind}건 (brief에 '읽지 못한 첨부'로 표시됨)"
    errs = [ln.strip()[:150] for ln in log.splitlines() if ln.lstrip().startswith("!")]
    if errs:
        line += f"\n    오류 {len(errs)}줄(전체는 {run.log_path(name).as_posix()}): " + " / ".join(errs[:2])
    return scrub(line), n


def stage1(key: str, text: str) -> tuple[str, bool]:
    """brief에서 1단계(방향·명확성) 판정에 읽는 구간. 반환: (구간, 상한으로 잘렸는지)."""
    if key in G2B_LIKE:   # 머리 + 과업 개요 — 첫 참가자격 발췌 제목 전까지
        m = re.search(r"(?m)^## (?:입찰공고서|규격서) 참가자격 발췌", text)
        s = text[:m.start()] if m else text
    else:
        s = "\n".join(text.split("\n")[:HEAD_LINES])
        if "이미지로만 게시됨" in s:   # 본문이 이미지뿐이면 첫 첨부(공고문) 발췌까지
            heads = [m.start() for m in re.finditer(r"(?m)^## 첨부 \(발췌\)", text)]
            if heads:
                s = text[:max(len(s), heads[1] if len(heads) > 1 else len(text))]
    s = s.rstrip()
    cut = len(s) > STAGE1_CAP
    if cut:
        s = s[:STAGE1_CAP]
    out = []
    for ln in s.split("\n"):
        out += [ln[i:i + LINE_WRAP] for i in range(0, len(ln), LINE_WRAP)] or [""]
    return "\n".join(out), cut


def build_triage(run: Run) -> tuple[int, int, list[Path]]:
    """모든 소스의 1단계 구간을 묶음 파일로. 반환: (공고 수, 글자 수, 파일들)."""
    blocks: list[str] = []
    items = run.items()
    for s in SOURCES:
        for uid, it in items[s.key].items():
            bp = run.dir(s.key) / "brief" / f"{uid}.md"
            try:
                full = bp.read_text("utf-8", errors="replace")
                body, cut = stage1(s.key, full)
            except OSError:
                full, cut = "", False
                body = f"# {it.get('title', '?')}\n\n(brief 파일 없음 — 원문: {it.get('ntis_url', '-')})"
            tags = [f"▶ [{s.key}] {uid}", s.label]
            if it.get("regional"):
                tags.append(f"지역: {it['regional']}")
            tags.append(f"brief: {bp.as_posix()} (전체 {len(full):,}자" + (" — 아래는 1단계 구간만)" if len(body) < len(full.rstrip()) else ")"))
            if cut:
                tags.append(f"✂ 1단계 구간이 길어 {STAGE1_CAP:,}자에서 자름 — 판단이 안 서면 brief를 읽을 것")
            blocks.append("━" * 30 + "\n" + " | ".join(tags) + "\n\n" + body + "\n")
    tdir = run.root / "triage"
    tdir.mkdir(parents=True, exist_ok=True)
    for old in tdir.glob("part-*.md"):
        old.unlink()
    parts: list[list[str]] = []
    size = 0
    for b in blocks:
        if not parts or (size + len(b) > PART_CHARS and parts[-1]):
            parts.append([])
            size = 0
        parts[-1].append(b)
        size += len(b)
    paths = []
    for i, bs in enumerate(parts, 1):
        p = tdir / f"part-{i}.md"
        head = (f"# 1단계 판정 묶음 {i}/{len(parts)} — {run.today} · 전체 {len(blocks)}건 중 이 파일 {len(bs)}건\n"
                "공고마다 brief의 1단계 구간(머리 + 과업 개요 / 본문 발췌)입니다. ▶ 줄의 [소스] uid가 verdicts.json의 src·uid, "
                "2단계에서 읽을 brief 전체 경로도 ▶ 줄에 있습니다.\n\n")
        p.write_text(head + "\n".join(bs), "utf-8")
        paths.append(p)
    return len(blocks), sum(map(len, blocks)), paths


# ---- 수집 서버(국내 IP)와 주고받기: 서버는 server 명령으로 수집만 해서 비공개 저장소 nits-data에 올리고, collect가 가져다 쓴다

def data_dir() -> Path:
    return Path(os.environ.get(DATA_ENV) or ROOT.parent / "nits-data")


def data_remote() -> str:
    """수집분 저장소 주소 — NITS_DATA_REPO가 없으면 이 저장소 주소에서 이름만 nits-data로 바꾼다."""
    if os.environ.get("NITS_DATA_REPO"):
        return os.environ["NITS_DATA_REPO"]
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True, text=True,
                             timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.match(r"(.*[/:])[^/:]+?(?:\.git)?/?$", url)
    return m[1] + "nits-data" if m else ""


def fetch_data(run: Run) -> dict:
    """서버 수집분 저장소를 최신으로 받는다. 못 받아도 오류가 아니다 — 그러면 모든 소스를 직접 수집한다."""
    d = data_dir()
    if (d / ".git").exists():   # 서버는 매번 새 커밋 하나로 덮어쓴다(force push) → pull이 아니라 받아서 그 커밋으로 맞춘다
        if run.call("server_data", ["git", "-C", str(d), "fetch", "-q", "--depth", "1", "origin", "main"], timeout=180) == 0:
            run.call("server_data", ["git", "-C", str(d), "reset", "-q", "--hard", "FETCH_HEAD"], timeout=60)
    elif not d.exists() and not run.no_git and data_remote():
        run.call("server_data", ["git", "clone", "-q", "--depth", "1", data_remote(), str(d)], timeout=300)
    return {}


def server_data(run: Run) -> tuple[Path, dict] | None:
    """오늘 서버가 수집해 둔 것이 있으면 (폴더, manifest)."""
    d = data_dir()
    man = read_json(d / "manifest.json")
    if not isinstance(man, dict) or not isinstance(man.get("sources"), dict):
        return None
    if man.get("date") != run.today:
        say(f"서버 수집분이 오늘 것이 아님(수집일 {man.get('date', '?')}) — 모든 소스를 직접 수집합니다.")
        return None
    return d, man


def import_source(run: Run, s: Src, d: Path, man: dict) -> str:
    """서버 수집분 한 소스를 산출물 폴더로 옮긴다. 반환: 실패 사유 (성공이면 빈 문자열)."""
    src, dst = d / "out" / s.key, run.dir(s.key)
    if read_json(src / "announcements.json") is None:
        return "announcements.json 없음"
    try:
        dst.mkdir(parents=True, exist_ok=True)
        for p in src.iterdir():
            t = dst / p.name
            if p.is_dir():
                shutil.rmtree(t, ignore_errors=True)
                shutil.copytree(p, t)
            else:
                shutil.copy2(p, t)
        old, new = str(man.get("root") or ""), run.root.resolve().as_posix()
        if old.startswith("/") and old != new:   # 서버와 폴더 위치가 다르면 첨부·이미지 경로를 이쪽 것으로
            for f in (dst / "announcements.json", dst / "digest.md", *dst.glob("brief/*.md"), *dst.glob("text/*.md")):
                if f.is_file():
                    t = f.read_text("utf-8", errors="replace")
                    if old + "/" in t:
                        f.write_text(t.replace(old + "/", new + "/"), "utf-8")
        log = d / "logs" / f"collect_{s.key}.log"
        if log.is_file():   # 소스 줄의 건수·오류 요약은 수집 로그에서 뽑는다
            run.logs.mkdir(parents=True, exist_ok=True)
            shutil.copy2(log, run.log_path(f"collect_{s.key}"))
    except OSError as e:
        return str(e)[:150]
    return ""


def run_collectors(run: Run, a, imp: tuple[Path, dict] | None = None, awards: bool = True) -> None:
    """13개 소스를 순서대로. imp가 있으면 서버가 오늘 수집해 둔 소스는 가져다 쓰고 나머지만 직접 수집한다."""
    only = set(a.only.split(",")) if a.only else None
    has_key = bool(os.environ.get("G2B_SERVICE_KEY"))
    for s in SOURCES:
        name = f"collect_{s.key}"
        if only and s.key not in only:
            continue

        def clear(d: Path = run.dir(s.key)) -> None:   # 어제 것이 남아 있으면 수집 실패를 못 알아보고 다시 발송된다
            for f in ("announcements.json", "results.json"):
                (d / f).unlink(missing_ok=True)

        def partial(key: str = s.key) -> bool:   # 묶음 안에서 일부 기관만 실패 → 한 번 더
            return bool((run.ann(key) or {}).get("failed"))

        info = (imp[1]["sources"].get(s.key) or {}) if imp else {}
        if info.get("status") == "done" and not run.status(name):
            clear()
            err = import_source(run, s, *imp)
            if err:
                say(f"⚠ {s.label}: 서버 수집분을 쓰지 못함({err}) — 직접 수집합니다.")
            else:
                run.mark(name, "done", server=str(imp[1].get("exported_at", ""))[11:16] or "?", secs=0)

        if s.key in NEEDS_KEY and not has_key:
            if not run.status(name):
                clear()
                run.mark(name, "skipped", note="G2B_SERVICE_KEY 없음")
        else:   # 서버 수집분을 쓴 소스는 이미 done이라 exec가 그대로 넘어간다
            run.exec(name, collect_cmd(run, s), retries=1, before=clear, again=partial if s.key in GROUPS else None)
        if s.key == "g2b" and awards and has_key and not a.no_awards:   # 낙찰 색인 — 실패해도 나머지는 진행
            run.exec("awards", run.py("awards_index.py", "update", "--days", "4"))


def export(run: Run, to: Path) -> dict:
    """수집이 끝난 소스를 to/out/<소스>로 옮기고 manifest.json을 쓴다. 판정·발송 결과(results.json)와 회사 자료는 싣지 않는다."""
    out, logs = to / "out", to / "logs"
    for p in (out, logs):
        shutil.rmtree(p, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    key = os.environ.get("G2B_SERVICE_KEY", "")
    secrets = {k for k in (key, urllib.parse.unquote(key), urllib.parse.quote(key, safe="")) if len(k) > 8}
    sources: dict[str, dict] = {}
    for s in SOURCES:
        name = f"collect_{s.key}"
        st, ann = run.step(name), run.ann(s.key)
        if st.get("status") != "done" or ann is None:
            sources[s.key] = {"status": st.get("status") or "none", "note": st.get("note") or run.last_line(name)}
            continue
        src, dst = run.dir(s.key), out / s.key
        dst.mkdir(parents=True, exist_ok=True)
        names = ([n for n in EXPORT_NTIS if (src / n).exists()] if s.key == "ntis"
                 else [p.name for p in src.iterdir() if p.name != "results.json"])
        for n in names:
            if (src / n).is_dir():
                shutil.copytree(src / n, dst / n)
            else:
                shutil.copy2(src / n, dst / n)
        if run.log_path(name).is_file():
            logs.mkdir(parents=True, exist_ok=True)
            shutil.copy2(run.log_path(name), logs / run.log_path(name).name)
        sources[s.key] = {"status": "done", "items": len(ann.get("items", [])), "failed": ann.get("failed") or [],
                          "secs": st.get("secs", 0)}
    for f in [*out.rglob("*.json"), *out.rglob("*.md"), *logs.glob("*.log")]:   # 인증키가 오류 문구에 섞여 나가지 않게
        t = f.read_text("utf-8", errors="replace")
        c = scrub(t) if f.suffix == ".log" else t
        for k in secrets:
            c = c.replace(k, "…")
        if c != t:
            f.write_text(c, "utf-8")
    # 원본 첨부는 Discord 적합 카드의 zip에 들어갈 만큼만 싣는다: 공고마다 공고문·과업 문서부터 EXPORT_ITEM_RAW까지.
    # 압축을 풀어 둔 폴더(_unzip)와 그 밖의 파일은 발췌 글을 만든 뒤에는 쓰지 않으므로 뺀다. 판정에 쓰는 글은 그대로 간다.
    keep: set[Path] = set()
    for s in SOURCES:
        dst, src_dir = out / s.key, run.dir(s.key).resolve()
        for it in (read_json(dst / "announcements.json") or {}).get("items", []):
            used = 0
            for att in sorted((x for x in it.get("attachments", []) if x.get("path")),
                              key=lambda x: 0 if DOC_MAIN.search(x.get("name", "")) else 1):
                rel = Path(att["path"])   # 수집기에 따라 작업 폴더 기준이거나 소스 폴더 기준
                try:
                    p = dst / (rel if rel.is_file() else run.dir(s.key) / rel).resolve().relative_to(src_dir)
                except ValueError:
                    continue
                if p.is_file() and used + p.stat().st_size <= EXPORT_ITEM_RAW:
                    used += p.stat().st_size
                    keep.add(p)
    dropped = 0
    for p in [p for p in out.rglob("*") if p.is_file() and "attachments" in p.relative_to(out).parts and p not in keep]:
        p.unlink()
        dropped += 1
    total = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    for p in sorted(keep, key=lambda p: -p.stat().st_size):
        if total <= EXPORT_MAX_TOTAL:
            break
        total, dropped = total - p.stat().st_size, dropped + 1
        p.unlink()
    for d in sorted((d for d in out.rglob("*") if d.is_dir()), key=lambda d: -len(d.parts)):   # 빈 폴더 정리
        if not any(d.iterdir()):
            d.rmdir()
    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                             timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        rev = ""
    man = {"date": run.today, "exported_at": dt.datetime.now(KST).isoformat(timespec="seconds"), "rev": rev,
           "root": run.root.resolve().as_posix(), "sources": sources, "bytes": total, "dropped_files": dropped}
    (to / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), "utf-8")
    return man


def cmd_server(run: Run, a) -> int:
    """수집 서버용: 수집만 하고 --to 폴더에 내보낸다. 회사 정보·낙찰 색인·판정·발송·기록은 클라우드 routine이 한다."""
    if not a.to:
        say("--to <내보낼 폴더>가 필요합니다.")
        return 2
    to = Path(a.to).resolve()
    last = (ROOT / "state" / "last_run.txt")
    if not a.force and last.is_file() and last.read_text("utf-8").strip() == run.today:
        say(f"오늘({run.today}) routine 실행이 이미 끝남 — 건너뜀")
        return 0
    steps = run.state["steps"]
    if not any(n.startswith("collect_") for n in steps) and run.root.is_dir():
        for p in run.root.iterdir():   # 날이 바뀌었다 — 어제 받은 파일을 지운다 (서버 디스크에 쌓이지 않게)
            if p.name != "run":
                shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    for n in [n for n, st in steps.items() if n.startswith("collect_") and st.get("status") == "failed"]:
        del steps[n]   # 실패한 소스는 다음 호출(두 번째 cron)에서 다시 수집한다
    done = all(run.status(f"collect_{s.key}") in ("done", "skipped") for s in SOURCES)
    if done and (read_json(to / "manifest.json") or {}).get("date") == run.today:
        say(f"오늘({run.today}) 수집·내보내기 이미 완료 — 건너뜀")
        return 0
    pre = run.guard("pip", lambda: preflight(run))
    if pre["status"] != "done":
        say(f"⚠ 패키지 준비 문제 — {pre.get('note', '')} (로그: {run.log_path('pip').as_posix()})")
    run_collectors(run, a, awards=False)
    man = export(run, to)
    say(f"[서버 수집 {run.today}] → {to.as_posix()} ({man['bytes'] / 1e6:.1f}MB"
        + (f", Discord에 못 붙일 원본 첨부 {man['dropped_files']}개 제외" if man["dropped_files"] else "") + ")")
    say("\n".join(source_line(run, s)[0] for s in SOURCES))
    if run.took("collect_", "pip"):
        say("소요: " + run.took("collect_", "pip"))
    return 0


def cmd_collect(run: Run, a) -> int:
    if not run.no_git:
        st = run.exec("git_pull", ["git", "pull", "--rebase", "origin", "main"])
        if st["status"] != "done":
            say(f"⚠ git pull 실패 — 그대로 진행: {run.last_line('git_pull')}")
    last = (ROOT / "state" / "last_run.txt")
    if not a.force and last.is_file() and last.read_text("utf-8").strip() == run.today:
        say(f"오늘({run.today}) 실행 이미 완료 — 건너뜀")
        return 0
    pre = run.guard("pip", lambda: preflight(run))
    if pre["status"] != "done":
        say(f"⚠ 패키지 준비 문제 — {pre.get('note', '')} (로그: {run.log_path('pip').as_posix()})")
    run.exec("company_scan", run.py("company_sync.py", "scan", "--out", (run.root / "company").as_posix()))

    run.guard("server_data", lambda: fetch_data(run))
    run_collectors(run, a, server_data(run))

    n, chars, paths = build_triage(run)
    report_collect(run, n, chars, paths)
    return 0


def report_collect(run: Run, n: int, chars: int, paths: list[Path]) -> None:
    lines = [source_line(run, s) for s in SOURCES]
    failed = [s.label for s in SOURCES if run.ann(s.key) is None and run.status(f"collect_{s.key}") != "skipped"]
    say(f"[수집 결과 {run.today}] 판정할 공고 {n}건")
    say("\n".join(ln for ln, _ in lines))
    srv = sum(1 for s in SOURCES if run.step(f"collect_{s.key}").get("server"))
    if srv:
        say(f"수집 방식: 서버 수집분 {srv}개 소스 · 직접 수집 {len(SOURCES) - srv}개 소스")
    if run.status("awards") == "failed":
        say(f"- 낙찰 색인 갱신 실패(판정과 무관): {run.last_line('awards')}")
    scan = run.log_text("company_scan")
    notes = [ln.strip() for ln in scan.splitlines() if re.search(r"^(공유 드라이브|제안서공통자료)", ln)]
    verdict = run.last_line("company_scan", r"변경 (없음|있음)") or f"scan 실패 — {run.last_line('company_scan')}"
    say(f"회사 정보: {verdict}" + (" · " + " · ".join(scrub(x[:120]) for x in notes[:3]) if notes else ""))
    if run.took("collect_", "company_scan", "pip", "git_pull", "awards"):
        say("소요: " + run.took("collect_", "company_scan", "pip", "git_pull", "awards"))
    if n:
        say(f"1단계 묶음 {len(paths)}개 ({chars:,}자): {paths[0].as_posix()}" + (f" ~ part-{len(paths)}.md" if len(paths) > 1 else ""))
        say(f"다음: 묶음 파일을 한 번에 모두 읽고 판정 → {(run.root / 'verdicts.json').as_posix()} 작성 → python run_daily.py apply")
    elif len(failed) == len(SOURCES):
        say("모든 소스가 수집 실패 — python run_daily.py publish 로 실패 내용을 Discord 요약 줄에 보냅니다(오늘 실행 완료 표시는 남기지 않음).")
    else:
        say("판정할 공고 없음 → 다음: python run_daily.py publish")


# ---------------------------------------------------------------- apply

def no_docs(it: dict) -> bool:
    """첨부를 받으려다 실패했고 읽은 문서가 하나도 없는 공고 (나라장터·사전규격 — 접속 끊김 등)."""
    atts = it.get("attachments") or []
    return any(a.get("dl_failed") for a in atts) and not any(a.get("text") or a.get("parts") for a in atts)


def is_partner(r: dict) -> bool:   # discord_post.is_partner와 같은 기준 (requests 없이도 돌도록 따로 둔다)
    p = r.get("partner") or {}
    return r.get("verdict") in ("적합", "조건부") and bool(p.get("factory") or p.get("others"))


def validate(data, items: dict[str, dict[str, dict]]) -> tuple[dict[str, list[dict]], list[str], list[str]]:
    """verdicts.json → 소스별 판정. 반환: (소스별 항목, 오류, 경고)."""
    errors, warns = [], []
    rows = data.get("items") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return {}, ['형식 오류: {"items": [{"src": ..., "uid": ..., "verdict": ...}]} 이어야 합니다'], []
    where = {}   # uid → 그 uid가 있는 소스들 (src를 빠뜨려도 하나뿐이면 찾아 준다)
    for key, its in items.items():
        for uid in its:
            where.setdefault(uid, []).append(key)
    out: dict[str, dict[str, dict]] = {k: {} for k in items}
    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict) or "uid" not in r:
            errors.append(f"{i}번째 항목: uid 없음")
            continue
        uid, src = str(r["uid"]), r.get("src")
        if (src not in items or uid not in items[src]) and len(where.get(uid, [])) == 1:
            src = where[uid][0]   # src를 빠뜨리거나 잘못 적어도 uid가 한 소스에만 있으면 그 소스
        if src not in items or uid not in items[src]:
            errors.append(f"[{r.get('src') or '?'}] {uid}: 오늘 수집한 공고가 아님 (src·uid 확인)")
            continue
        it = items[src][uid]
        v = r.get("verdict")
        if v not in VERDICTS:
            errors.append(f"[{src}] {uid}: verdict '{v}' — 적합/조건부/부적합 중 하나여야 함")
            continue
        if not str(r.get("reason") or "").strip():
            errors.append(f"[{src}] {uid}: reason 없음")
        repost = (it.get("repost_of") or {}).get("verdict") == "적합"
        if v == "적합" and not repost and not str((r.get("card") or {}).get("make") or "").strip():
            errors.append(f"[{src}] {uid}: 적합인데 card.make 없음 (2-a절)")
        if v != "부적합" and not (r.get("budget") or it.get("budget")):
            warns.append(f"[{src}] {uid}: budget 없음 — Discord에 '금액 미정'으로 나감")
        if r.get("partner") and not is_partner(r):
            warns.append(f"[{src}] {uid}: partner에 factory·others가 없어 컨소로 나가지 않음")
        if uid in out[src]:
            warns.append(f"[{src}] {uid}: 판정이 두 번 — 뒤의 것을 씀")
        out[src][uid] = {k: val for k, val in {**r, "uid": uid}.items() if k != "src"}
    for key, its in items.items():
        lost = [u for u in its if u not in out[key]]
        if lost:
            errors.append(f"[{key}] 판정 없는 공고 {len(lost)}건: " + ", ".join(lost[:15]) + (" …" if len(lost) > 15 else ""))
    return {k: list(v.values()) for k, v in out.items()}, errors, warns


def sending_started(run: Run) -> bool:
    return any(run.status(n) for n in ["summary", *[f"discord_{s.key}" for s in SOURCES]])


def cmd_apply(run: Run, a) -> int:
    items = run.items()
    total = sum(map(len, items.values()))
    vpath = run.root / "verdicts.json"
    if sending_started(run) and not run.dry:
        say("이미 발송이 시작돼 판정을 다시 반영하지 않습니다 → python run_daily.py publish")
        return 1
    if total:
        try:
            data = json.loads(vpath.read_text("utf-8"))
        except OSError:
            say(f"✗ {vpath.as_posix()} 가 없습니다 — 판정을 쓴 뒤 다시 실행하세요.")
            return 1
        except ValueError as e:
            say(f"✗ {vpath.as_posix()} JSON 오류: {e}")
            return 1
        per, errors, warns = validate(data, items)
        if errors:
            say(f"✗ 판정 반영 중단 — 고칠 것 {len(errors)}건 (고친 뒤 다시 python run_daily.py apply):")
            say("\n".join("  " + e for e in errors))
            return 1
        for key, rows in per.items():
            if rows:
                (run.dir(key) / "results.json").write_text(json.dumps({"items": rows}, ensure_ascii=False, indent=1), "utf-8")
        dist = {v: sum(r["verdict"] == v for rows in per.values() for r in rows) for v in VERDICTS}
        say(f"판정 반영: {total}건 — " + " · ".join(f"{v} {n}" for v, n in dist.items()))
        if warns:
            say("\n".join("  ⚠ " + w for w in warns))
    todo_p = run.root / "proposal_todo.json"
    todo_p.unlink(missing_ok=True)
    rc = run.call("proposal_prep", run.py("proposal_prep.py", *[run.dir(s.key).as_posix() for s in SOURCES], "--todo", todo_p.as_posix()))
    if rc:
        say(f"⚠ 제안서 초안 재료 만들기 실패 — 초안 없이 진행: {run.last_line('proposal_prep')}")
    run.state.pop("draft_asked", None)
    run.save()
    todo = read_json(todo_p) or []
    if not todo:
        say("제안서 초안을 쓸 공고 없음 → 이어서 publish")
        return cmd_publish(run, a)
    say(f"제안서 초안을 쓸 적합 공고 {len(todo)}건 — PROPOSAL_GUIDE.md대로 폴더마다 제안서초안.md 작성 (2-c절):")
    for t in todo:
        say(f"- [{t.get('kind', '')}] {t.get('title', '')[:60]} → {t.get('dir', '')}/ (공고내용.txt {t.get('notice_chars', 0):,}자, 참고.md)")
    say("다음: 다 쓴 뒤 python run_daily.py publish")
    return 0


# ---------------------------------------------------------------- publish

def results(run: Run) -> dict[str, list[dict]]:
    return {s.key: (read_json(run.dir(s.key) / "results.json") or {}).get("items", []) for s in SOURCES}


def cmd_publish(run: Run, a) -> int:
    items = run.items()
    total = sum(map(len, items.values()))
    all_failed = all(run.ann(s.key) is None for s in SOURCES)
    res = results(run)
    unjudged = sum(1 for k, its in items.items() for u in its if u not in {str(r.get("uid")) for r in res[k]})
    if unjudged:
        say(f"✗ 판정이 반영되지 않은 공고가 {unjudged}건 있습니다 — verdicts.json을 쓰고 python run_daily.py apply 를 먼저 실행하세요.")
        return 1
    dry = ["--dry-run"] if run.dry else []
    live = [s for s in SOURCES if items[s.key]]   # 수집 1건 이상인 소스만 발송·기록

    # 제안서 초안 docx — 초안이 빠졌으면 한 번은 멈춰서 알리고, 다시 부르면 초안 없이 진행한다 (발송을 막지 않는다)
    todo_p = run.root / "proposal_todo.json"
    if read_json(todo_p) and not sending_started(run):
        run.call("proposal_build", run.py("proposal_build.py", "--todo", todo_p.as_posix()))
        lost = [ln.strip() for ln in run.log_text("proposal_build").splitlines() if "초안 없음" in ln and ln.lstrip().startswith("!")]
        if lost and not run.state.get("draft_asked") and not a.no_draft_check and not run.dry:
            run.state["draft_asked"] = True
            run.save()
            say(f"✗ 제안서초안.md가 없는(또는 200자 미만인) 공고 {len(lost)}건 — 아직 아무것도 보내지 않았습니다:")
            say("\n".join("  " + x for x in lost))
            say("다음: 초안을 쓰고 python run_daily.py publish (다시 부르면 초안이 없어도 그대로 발송합니다)")
            return 0

    run.exec("summary", run.py("daily_summary.py", *run.specs(), *dry), sends=True)
    for s in live:
        base = run.py("discord_post.py", "--out", run.dir(s.key).as_posix(), "--title", s.title, *dry)
        run.exec(f"discord_{s.key}", base, sends=True, retries=1, retry_cmd=[*base, "--no-files"])
    if not run.dry:
        run.exec("sheet", run.py("sheet_export.py", *[run.dir(s.key).as_posix() for s in SOURCES if s.key != "g2b_pre"]), retries=1)
    run.exec("regional", run.py("regional_review.py", *run.specs(), *dry), sends=True, retries=1)
    if run.dry:
        say("(dry-run: 엑셀·주간 파일·seen 기록·커밋은 건너뜀)")
        report_publish(run, live, held=[])
        return 0
    run.exec("weekly", run.py("verdict_weekly.py", *run.specs()), retries=1)
    if all_failed:
        say("모든 소스 수집 실패 — seen 기록·오늘 실행 완료 표시는 남기지 않습니다(원인을 고친 뒤 다시 실행할 수 있게).")
        report_publish(run, live, held=[])
        return 0

    # 보낼 적합·컨소가 있었는데 Discord 발송이 안 된 소스는 seen에 적지 않는다 → 다음 실행에서 다시 수집·판정·발송
    held = [s for s in live if run.status(f"discord_{s.key}") != "done"
            and any(r.get("verdict") == "적합" or is_partner(r) for r in res[s.key])]
    # 첨부를 하나도 못 받고 판정한 나라장터·사전규격 공고(적합 제외)도 seen에 적지 않는다 → 수집 기간(4일) 안에서 다시 판정
    redo = {s.key: [u for u, it in items[s.key].items() if no_docs(it)
                    and next((r.get("verdict") for r in res[s.key] if str(r.get("uid")) == u), "") != "적합"]
            for s in live if s.key in G2B_LIKE}
    run.state["redo"] = {k: len(v) for k, v in redo.items() if v}
    run.save()
    for s in live:
        if s not in held:
            run.exec(f"seen_{s.key}", run.py("seen_state.py", "mark", "--out", run.dir(s.key).as_posix(),
                                             *(["--source", s.seen] if s.seen else []),
                                             *(["--skip", *redo[s.key]] if redo.get(s.key) else [])))
    run.exec("seen_prune", run.py("seen_state.py", "prune", "--days", "120"))
    run.guard("last_run", lambda: (ROOT / "state" / "last_run.txt").write_text(run.today + "\n", "utf-8") and None)
    if not run.no_git:
        run.guard("git_company", lambda: commit(run, "git_company", f"company: {run.today} 회사 정보 갱신",
                                                ["company_profile.md", "company_changes.md", "state/company_homepage.json",
                                                 "state/company_sources.json"]))
        run.guard("git_state", lambda: commit(run, "git_state", f"state: {run.today} 판정 기록",
                                              ["state/seen.json", "state/awards.json", "state/last_run.txt",
                                               "state/conditional.json", "state/rejected.json", "조건부", "부적합"]))
        run.guard("git_push", lambda: push(run))
    report_publish(run, live, held)
    return 0


def commit(run: Run, name: str, msg: str, paths: list[str]) -> dict:
    paths = [p for p in paths if (ROOT / p).exists()]
    if not paths or run.git(name, "add", "--", *paths):
        return {"status": "failed", "note": "git add 실패"} if paths else {"note": "대상 없음"}
    if run.git(name, "diff", "--cached", "--quiet") == 0:
        return {"note": "바뀐 것 없음"}
    rc = run.git(name, *GIT_ID, "commit", "-q", "-m", msg)
    return {"note": "커밋함"} if rc == 0 else {"status": "failed", "note": run.last_line(name)}


def push(run: Run) -> dict:
    # HEAD:refs/heads/main — 클라우드가 저장소를 분리된 HEAD로 받아도 방금 한 커밋이 main에 올라간다
    for _ in range(2):   # 실패하면 pull --rebase 후 한 번 더
        if run.git("git_push", "pull", "--rebase", "origin", "main") == 0 and run.git("git_push", "push", "origin", "HEAD:refs/heads/main") == 0:
            return {"note": "푸시함"}
    return {"status": "failed", "note": run.last_line("git_push")}


def report_publish(run: Run, live: list[Src], held: list[Src]) -> None:
    res, items = results(run), run.items()
    say(f"[발송 결과 {run.today}]")
    parts = []
    for s in SOURCES:
        if run.ann(s.key) is None:
            if run.status(f"collect_{s.key}") != "skipped":
                parts.append(f"{s.label} 수집 실패")
            continue
        n = len(items[s.key])
        if n:
            d = {v: sum(r.get("verdict") == v for r in res[s.key]) for v in VERDICTS}
            parts.append(f"{s.label} {n}건(" + "·".join(f"{v} {c}" for v, c in d.items() if c) + ")")
    say("판정: " + (" / ".join(parts) or "신규 공고 없음"))

    def line(label: str, name: str, pat: str = "") -> None:
        st = run.step(name)
        if not st:
            return
        mark = {"done": "", "failed": "⚠ 실패 — ", "uncertain": "⚠ ", "skipped": "건너뜀 — "}.get(st.get("status"), "… ")
        say(f"{label}: {mark}{st.get('note') or run.last_line(name, pat) or run.last_line(name) or st.get('status')}")

    if (run.root / "proposal_todo.json").is_file() and run.log_text("proposal_build"):
        say("제안서 초안: " + run.last_line("proposal_build"))
        for ln in run.log_text("proposal_build").splitlines():
            if "초안 없음" in ln and ln.lstrip().startswith("!"):
                say("  " + ln.strip())
    line("요약 줄", "summary", r"공고 확인")
    for s in live:
        line(f"Discord {s.title}", f"discord_{s.key}", r"^\s*(완료|발송 생략)")
    line("엑셀", "sheet", r"엑셀 정리")
    line("지역 검토", "regional", r"^(완료|발송 생략|건너뜀)")
    if run.step("weekly"):
        ws = [ln.strip() for ln in run.log_text("weekly").splitlines() if "주간 파일" in ln]
        say("주간 파일: " + (" / ".join(ws) if ws and run.status("weekly") == "done" else f"⚠ 실패 — {run.last_line('weekly')}"))
    if held:
        say("⚠ seen 기록 보류(Discord 발송이 안 됨 → 다음 실행에서 다시 수집·판정·발송): " + ", ".join(s.label for s in held))
    if run.state.get("redo"):
        say("⚠ 첨부를 못 받아 seen에 적지 않은 공고(다음 실행에서 다시 판정): "
            + ", ".join(f"{BY_KEY[k].label} {n}건" for k, n in run.state["redo"].items()))
    bad_seen = [s.label for s in live if run.status(f"seen_{s.key}") == "failed"]
    if bad_seen:
        say("⚠ seen 기록 실패: " + ", ".join(bad_seen))
    for label, name in (("회사 정보 커밋", "git_company"), ("판정 기록 커밋", "git_state"), ("푸시", "git_push")):
        line(label, name)
    if run.took("summary", "discord_", "sheet", "regional", "weekly", "seen_", "git_"):
        say("발송·기록 소요: " + run.took("summary", "discord_", "sheet", "regional", "weekly", "seen_", "git_"))
    if run.status("last_run") == "done":
        say(f"오늘 실행 완료 표시: state/last_run.txt = {run.today}")


def cmd_status(run: Run, a) -> int:
    say(f"[{run.today}] 단계 기록 ({run.path.as_posix()})")
    for name, st in run.state["steps"].items():
        say(f"- {name}: {st.get('status')}" + (f" — {st['note']}" if st.get("note") else ""))
    report_publish(run, [s for s in SOURCES if run.items()[s.key]], held=[])
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["collect", "apply", "publish", "status", "server"])
    ap.add_argument("--root", default="out", help="산출물 폴더 (기본 out)")
    ap.add_argument("--budget", type=float, default=420, help="이 시간(초)이 지나면 새 단계를 시작하지 않고 끝낸다 — 다시 부르면 이어서")
    ap.add_argument("--force", action="store_true", help="collect: 오늘 이미 실행했어도 다시")
    ap.add_argument("--only", help="collect·server: 이 소스만 (콤마 구분, 시험용)")
    ap.add_argument("--to", help="server: 수집분을 내보낼 폴더 (비공개 저장소 nits-data를 받아 둔 곳)")
    ap.add_argument("--dry-run", action="store_true", help="publish: Discord는 내용만 출력, 엑셀·주간 파일·seen·커밋은 건너뜀")
    ap.add_argument("--no-git", action="store_true", help="git pull·commit·push를 하지 않는다 (로컬 시험)")
    ap.add_argument("--no-awards", action="store_true", help="collect: 낙찰 색인(state/awards.json)을 갱신하지 않는다 (로컬 시험)")
    ap.add_argument("--no-draft-check", action="store_true", help="publish: 제안서 초안이 빠져도 멈추지 않는다")
    a = ap.parse_args()
    os.chdir(ROOT)
    root = Path(a.root)
    lock = Lock(root / "run" / "lock")
    if a.cmd != "status" and not lock.acquire(wait=a.budget):
        say("⏸ 앞서 부른 run_daily.py가 아직 돌고 있습니다 — 같은 명령을 다시 실행하세요 (끝난 단계는 건너뜁니다).")
        return 0
    try:
        run = Run(root, a.budget, a.dry_run, a.no_git)
        if a.cmd != "status":
            calls = run.state.setdefault("calls", {})
            calls[a.cmd] = calls.get(a.cmd, 0) + 1
            run.save()
        return {"collect": cmd_collect, "apply": cmd_apply, "publish": cmd_publish, "status": cmd_status,
                "server": cmd_server}[a.cmd](run, a)
    except Pause as p:
        say(f"⏸ 시간 예산({a.budget:.0f}초)을 다 써서 '{p}' 단계 앞에서 멈췄습니다 — 같은 명령을 다시 실행하면 이어서 합니다.")
        return 0
    finally:
        if a.cmd != "status":
            lock.release()


if __name__ == "__main__":
    sys.exit(main())
