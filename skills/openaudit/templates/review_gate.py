#!/usr/bin/env python3
"""Pre-submission Review gate (Studio-Review analog).

Deterministic checks on candidates.csv before anything is promoted/submitted:
duplicates (submitted handoff, prior audits, disclosed corpus, intra-run,
institutional memory), program known issues, evidence completeness, and
impact-table payability.

It does NOT replace the fresh reviewer subagent - it hands that agent receipts.
Verdicts: ready | uncertain | high-risk | duplicate | known-issue.

Precision guard (learned from C4 replays): generic ERC20 hygiene (SafeERC20 /
ignored returns / fee-on-transfer), admin-config, and centralization (e.g. pause)
claims are auto-held at `uncertain` unless they show an unprivileged impact path.
A confirmed candidate with a written/differential PoC overrides the keyword hold
when its text names a concrete value-loss path. Decoding/scaling arithmetic bugs
(e.g. `decimal1=0`) are not generic hygiene. Symptom-only claims ("silent return",
"no revert", "returns zero") are held unless they name a victim and value loss.

A confirmed + PoC-backed candidate must also state the harm as WHO loses WHAT;
mechanism-only statements do not count. Known-issue matches require a mechanism
anchor (function/contract/root-cause token), not topic similarity alone. A
persistent core-lifecycle DoS is not parked by the generic-hygiene guards.
"""
import argparse
import csv
import fnmatch
import json
import math
import re
import shlex
import subprocess
import sys
from collections import Counter
from pathlib import Path

_MEM = None
try:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import dismissctl as _MEM
    _DEFAULT_MEM = str(_MEM.default_db())
except Exception:  # memory helper optional
    _DEFAULT_MEM = str(Path.home() / ".openaudit" / "memory" / "findings.db")

STOP = set(
    "the a an and or of to in for on with by is are be this that it its as at from into when if "
    "then than which who whom whose can could should would may might must not no nor so such own "
    "same too very s t will just don now also only any all each per via one two use used using "
    "value values amount amounts function functions".split()
)


def log(*a):
    print(*a, file=sys.stderr)


def tokens(s):
    return [w for w in re.findall(r"[a-z0-9]{3,}", (s or "").lower()) if w not in STOP]


def tfidf(docs):
    n = len(docs)
    df = Counter()
    tfs = []
    for d in docs:
        c = Counter(d)
        tfs.append(c)
        for w in c:
            df[w] += 1
    idf = {w: math.log((n + 1) / (df[w] + 1)) + 1.0 for w in df}
    vecs = []
    for c in tfs:
        v = {w: (1.0 + math.log(k)) * idf[w] for w, k in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({w: x / norm for w, x in v.items()})
    return vecs


def cos(a, b):
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(w, 0.0) for w, x in a.items())


def norm_sig(s):
    return re.sub(r"\s+", " ", (s or "").strip()).replace("|", "/")


def norm_sev(raw):
    r = (raw or "").strip().lower()
    m = re.match(r"^\s*(critical|high|medium|med|low|info)\b", r)
    if m:
        t = m.group(1)
        return "Medium" if t == "med" else t.capitalize()
    for w in ("critical", "high", "medium", "low", "info"):
        if w in r:
            return w.capitalize()
    return "Unknown"


def load_candidates(path):
    with path.open(encoding="utf-8", errors="replace") as fh:
        rows = list(csv.DictReader(fh))
    out = []
    for r in rows:
        title = (r.get("title") or "").strip()
        if not title:
            title = ((r.get("vulnerability_type") or "") + ": " + (r.get("summary") or "")[:120]).strip(": ").strip()
        out.append({
            "row": r,
            "id": r.get("id", ""),
            "title": title,
            "sev_claim": r.get("severity_claim", ""),
            "sev": norm_sev(r.get("referee_severity") or r.get("severity_claim", "")),
            "summary": r.get("summary", ""),
            "harm": (r.get("harm") or "").strip(),
            "file": r.get("file", ""),
            "line": r.get("line", ""),
            "vuln_type": r.get("vulnerability_type", ""),
            "trigger": r.get("trigger_flow", ""),
            "input_example": r.get("malicious_input_example", ""),
            "dup_signature": norm_sig(r.get("dup_signature")),
            "status": (r.get("status") or "").strip(),
            "verdict": (r.get("referee_verdict") or "").strip(),
            "tracking": (r.get("tracking") or "").strip(),
            "advice": (r.get("submission_advice") or "").strip(),
            "poc_status": (r.get("poc_status") or "").strip(),
            "program_minimum": r.get("program_minimum", ""),
            "text": " ".join(filter(None, [
                title, r.get("summary", ""), r.get("harm", ""),
                r.get("vulnerability_type", ""),
                r.get("trigger_flow", ""), Path(r.get("file") or "").name])),
        })
    return out


def parse_md_table(path):
    if not path.exists():
        return []
    rows = []
    header = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        if re.fullmatch(r"\|[\s:|-]+\|?", s) and "-" in s:
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if header is None:
            header = cells
        else:
            rows.append({header[i] if i < len(header) else f"c{i}": cells[i] for i in range(len(cells))})
    return rows


def load_handoff(hdir):
    submitted, known = [], []
    if not hdir.exists():
        return submitted, known
    for row in parse_md_table(hdir / "submitted-findings.md"):
        text = " ".join(row.values())
        submitted.append({
            "id": row.get("id", ""),
            "dup_signature": norm_sig(row.get("dup_signature")),
            "text": text,
        })
    for row in parse_md_table(hdir / "known-issues.md"):
        known.append({"id": row.get("id", ""), "text": " ".join(row.values())})
    return submitted, known


def load_prior_chunks(pdir, min_len=40):
    chunks = []
    if not pdir.exists():
        return chunks
    for f in sorted(pdir.glob("*.md")):
        txt = f.read_text(encoding="utf-8", errors="replace")
        for part in re.split(r"\n(?=#{1,3} )", txt):
            part = part.strip()
            if len(part) >= min_len:
                chunks.append((f.name, part))
    return chunks


def corpus_hits(text, db_path, protocol_name, top=3):
    if not db_path.exists():
        return []
    corpus_scripts = Path(__file__).resolve().parents[2] / "disclosed-findings-corpus" / "scripts"
    sys.path.insert(0, str(corpus_scripts))
    try:
        from retrieval.index import FindingsIndex
        idx = FindingsIndex(db_path)
        hits = idx.dedup_search(text, protocol_name=protocol_name, top_k=top)
    except Exception as e:
        log(f"[review] corpus unavailable: {e}")
        return []
    docs = [tokens(text)] + [tokens(h.title + " " + h.root_cause) for h in hits]
    vecs = tfidf(docs) if docs else []
    out = []
    for i, h in enumerate(hits, 1):
        out.append({
            "ref": h.title,
            "severity": h.severity,
            "sim": cos(vecs[0], vecs[i]),
            "text": h.title + " " + (h.root_cause or ""),
        })
    return sorted(out, key=lambda x: -x["sim"])


_SEMANTIC_GENERIC = STOP | {
    "access", "control", "logic", "issue", "error", "state", "funds", "loss",
    "lack", "missing", "wrong", "unchecked", "improper", "validation", "input",
}


def domain_overlap(c, target_text):
    """Cheap trigger for the semantic second pass.

    TF-IDF is only a lexical pre-filter.  A paraphrased duplicate often shares
    the same file or vulnerability type while its wording differs, so only
    those pairs deserve an LLM judge call.  This keeps the expensive judge off
    the long tail of unrelated findings.
    """
    text = (target_text or "").lower()
    if not text:
        return False
    file_name = Path(c.get("file") or "").name.lower()
    stem = Path(c.get("file") or "").stem.lower()
    if file_name and len(file_name) >= 4 and file_name in text:
        return True
    if stem and len(stem) >= 4 and stem in text:
        return True
    for tok in re.findall(r"[a-z0-9_]+", (c.get("vuln_type") or "").lower()):
        if len(tok) >= 4 and tok not in _SEMANTIC_GENERIC and tok in text:
            return True
    return False


def _parse_judge_decision(raw):
    text = (raw or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("judge output has no JSON object")
    data = json.loads(m.group(0))
    if not isinstance(data.get("match"), bool):
        raise ValueError("judge output has no boolean 'match'")
    return data["match"], str(data.get("reason", ""))[:240]


def semantic_judge(cmd, c, target, similarity, timeout=60):
    """Ask the configured judge whether two differently-worded reports are the same bug.

    Contract matches skills/eval-harness/scripts/judge_llm.py and
    judge_opencode.py stdin/stdout JSON protocols.
    """
    payload = {
        "produced": {
            "id": c.get("id", ""),
            "title": c.get("title", ""),
            "file": c.get("file", ""),
            "vulnerability_type": c.get("vuln_type", ""),
            "text": c.get("text", ""),
        },
        "truth": {
            "id": target.get("id", ""),
            "title": target.get("title", ""),
            "body": target.get("body", ""),
        },
        "similarity": round(float(similarity or 0.0), 4),
    }
    proc = subprocess.run(
        shlex.split(cmd),
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-300:]
        raise RuntimeError(f"judge exit {proc.returncode}: {detail}")
    return _parse_judge_decision(proc.stdout)


def novelty_priority(row):
    """Return 0 for the novelty-signal bucket, 1 otherwise.

    Empty corpus_context + referee-CONFIRMED is a novelty *signal*, not proof
    (SKILL.md corpus caution); it only reorders PoC work, never promotes a
    finding past review.
    """
    corpus = (row.get("corpus_context") or "").strip()
    confirmed = (
        (row.get("referee_verdict") or "").strip().upper() == "CONFIRMED"
        or (row.get("status") or "").strip().lower().startswith("confirmed")
    )
    return 0 if (not corpus and confirmed) else 1


def check_impact(c, ruleset):
    reasons = []
    if not ruleset:
        return True, ["impact-ruleset.md missing; impact checked manually"]
    for m in re.finditer(r"([\w./*-]+)\s*=\s*ONLY\s+Critical", ruleset, re.I):
        pat = m.group(1)
        if c["file"] and (c["file"].startswith(pat.rstrip("*")) or fnmatch.fnmatch(c["file"], pat)):
            if c["sev"] != "Critical":
                reasons.append(f"domain {pat} accepts ONLY Critical; claim={c['sev']}")
    if c["sev"] in ("Low", "Info") and re.search(r"Low/Info\s*:\s*out of scope", ruleset, re.I):
        reasons.append("Low/Info declared out of scope by the program")
    only_critical = re.search(
        r"^\s*only\s+critical\b(?![^\n]*\b(?:high|medium|low|info)\b)|"
        r"critical\s+only\b(?![^\n]*\b(?:high|medium|low|info)\b)|"
        r"(?:accepted|accepted severit(?:y|ies)|in[- ]scope|payout|severit(?:y|ies))"
        r"\s*[:=-]\s*critical\s+only\b",
        ruleset, re.I | re.M)
    if only_critical and c["sev"] != "Critical":
        reasons.append(f"program accepts only Critical findings; claim={c['sev']}")
    return (not reasons), reasons


_GENERIC_HYGIENE = re.compile(
    r"safeerc20|unchecked.erc20|return value|returns? false|fee.on.transfer|"
    r"rebasing|non.standard|transfer\(\)|2300",
    re.I,
)
_SYMPTOM_ONLY = re.compile(
    r"\b(no|without)\s+(return|revert)|silent(ly)?\s+(exit|fail|return)|"
    r"returns?\s+(a\s+)?zero|zero\s+default|left at (its )?zero",
    re.I,
)
_VALUE_IMPACT = re.compile(
    r"steal|theft|drain|insolven|loss of funds|funds? lost|overvalu|undervalu|"
    r"mint(ed)? (unbacked|excess)|withdraw.*(more|excess)|swap.*(loss|profit)",
    re.I,
)
_CENTRAL = re.compile(
    r"\bpaused?\b|onlyadmin|admin[- ]?(config|misconfig)|misconfiguration|"
    r"centraliz|privileged role|owner can",
    re.I,
)
# "pause" can describe two opposite findings: a privileged actor who CAN pause
# (centralization) or a protocol where pause/unpause is MISSING/inaccessible
# (capability parity). The second is not an admin-config claim, so it must not
# be parked by the centralization hold.
_CAPABILITY_ABSENCE = re.compile(
    r"\b(?:no|none|missing|absent|without|inaccessible)\b[^.]{0,80}"
    r"\b(?:pause|unpause|pausable)\b|"
    r"\b(?:pause|unpause|pausable)\b[^.]{0,80}"
    r"\b(?:missing|absent|inaccessible|not\s+(?:exposed|implemented|callable))\b|"
    r"\b(?:cannot|can't|unable\s+to)\s+(?:be\s+)?paused?\b",
    re.I,
)
# "owner can" is ambiguous: the contract owner is privileged, but an NFT/token
# holder burning or transferring their own asset is not. A holder action that
# harms a third party (e.g. burn reduces the original minter's allocation) is a
# user-vs-user griefing path, not an admin-config claim.
_HOLDER_ACTOR = re.compile(
    r"\b(?:token|nft|erc-?721|erc-?1155)\s+owners?\b|\bcurrent\s+owner\b",
    re.I,
)
_HOLDER_ACTION = re.compile(
    r"\b(?:burn|transfer|sell|list|forge|nuke|merge|redeem)\w*",
    re.I,
)
_UNPRIV = re.compile(
    r"steal|theft|drain|insolven|anyone can|permissionless|unprivileged|any user",
    re.I,
)
_PERSISTENT = re.compile(
    r"permanent\w*|persistent\w*|repeated\w*|brick\w*|halt\w*|freez\w*|"
    r"lock\w*|stuck|unusable|indefinite\w*",
    re.I,
)
_CORE_LIFECYCLE = re.compile(
    r"withdraw\w*|redeem\w*|liquidat\w*|settle\w*|repay\w*|unstak\w*|"
    r"auction\w*|claim\w*|borrow\w*|deposit\w*|swap\w*|mint\w*|burn\w*|payout\w*",
    re.I,
)
_VICTIM = re.compile(
    r"\b(users?|lps?|liquidity providers?|depositors?|borrowers?|stakers?|"
    r"holders?|claimants?|lenders?|investors?|participants?|victims?|protocol|"
    r"vault|pool|market|treasury|dao|shareholders?|owners?|minters?|forgers?|"
    r"mergers?|buyers?|sellers?|traders?|nukers?|beneficiar(?:y|ies)|recipients?)\b",
    re.I,
)
_CONSEQUENCE = re.compile(
    r"\b(lose[s]?|lost|loss|stolen|steals?|theft|drains?|drained|insolven\w*|"
    r"undercollateral\w*|freez\w*|frozen|lock\w*|brick\w*|halt\w*|revert\w*|"
    r"deprived|overpay\w*|underpay\w*|overpaid|underpaid|extract\w*|withdraw\w*\s+more|"
    r"less than|worth less|value loss|funds?\s+(?:are\s+|is\s+)?(?:lost|at risk)|"
    r"unable\s+to\s+(?:withdraw|redeem|repay|unstake|claim|transfer)|"
    r"cannot\s+(?:withdraw|redeem|repay|unstake|claim|transfer)|"
    r"no\s+emergency\s+(?:stop|pause)|cannot\s+be\s+paused|"
    r"inflat\w*|dilut\w*|impaired|denial[- ]of[- ]service|permanently\s+(?:brick\w*|halt\w*|disable\w*))\b",
    re.I,
)
_ANCHOR_STOP = STOP | {
    "function", "functions", "contract", "contracts", "vault", "pool", "market",
    "token", "tokens", "user", "users", "fund", "funds", "amount", "amounts",
    "value", "values", "state", "logic", "issue", "issues", "bug", "bugs",
    "attack", "exploit", "missing", "unchecked", "wrong", "incorrect", "silent",
    "return", "returns", "zero", "default", "owner", "admin", "external",
    "internal", "public", "private", "input", "output", "check", "checks",
    "call", "calls", "claim", "claims", "wrongly", "fails", "failure",
}


def _quality_hay(c):
    return " ".join([
        c.get("title", ""), c.get("summary", ""), c.get("harm", ""),
        c.get("trigger", ""), c.get("input_example", ""), c.get("vuln_type", ""),
    ])


def is_dos_exception(c):
    """Persistent core-lifecycle DoS survives the generic-hygiene holds.

    Krait's exception: an unprivileged, low-cost DoS that permanently or
    repeatedly bricks a core lifecycle path is at least Medium, not generic QA.
    """
    hay = _quality_hay(c)
    if not (_PERSISTENT.search(hay) and _CORE_LIFECYCLE.search(hay)):
        return False
    if _CENTRAL.search(hay) and not _UNPRIV.search(hay) and not _CAPABILITY_ABSENCE.search(hay):
        return False
    return True


def check_harm(c):
    """Require a WHO-loses-WHAT statement for confirmed, PoC-backed findings."""
    harm = (c.get("harm") or "").strip()
    if not harm:
        return ["harm statement (WHO loses WHAT; name the affected user class and consequence)"]
    if _VICTIM.search(harm) and _CONSEQUENCE.search(harm):
        return []
    return [
        "harm is mechanism-only (name the affected user class and the fund/liveness "
        "consequence, not just the broken machinery)"
    ]


def mechanism_anchors(c):
    """Function/contract/root-cause tokens that make a known-issue match precise."""
    text = " ".join([
        c.get("title", ""), c.get("summary", ""), c.get("trigger", ""),
        c.get("input_example", ""), c.get("vuln_type", ""), c.get("file", ""),
    ])
    anchors = set()
    for m in re.finditer(r"([A-Za-z_]\w{3,})\s*\(", text):
        anchors.add(m.group(1).lower())
    stem = Path(c.get("file") or "").stem
    if stem:
        anchors.add(stem.lower())
    for tok in re.split(r"[^A-Za-z0-9_]+", c.get("vuln_type") or ""):
        if len(tok) >= 4:
            anchors.add(tok.lower())
    return {a for a in anchors if len(a) >= 4 and a not in _ANCHOR_STOP}


def mechanism_match(c, known_text):
    anchors = mechanism_anchors(c)
    if not anchors:
        return False
    low = (known_text or "").lower()
    return any(a in low for a in anchors)


def _holder_griefing(c):
    """True when a token holder's own-asset action harms a third party.

    Such a path needs no protocol-admin role, so the centralization hold is the
    wrong bucket; let the harm/scope/evidence gates judge it instead.
    """
    hay = _quality_hay(c)
    if not (_HOLDER_ACTOR.search(hay) and _HOLDER_ACTION.search(hay)):
        return False
    if not (_VICTIM.search(hay) and _CONSEQUENCE.search(hay)):
        return False
    return not re.search(r"\bonly\s+(?:the\s+)?(?:owner|admin)\b", hay, re.I)


def check_quality(c, poc_backed=False):
    hay = _quality_hay(c)
    reasons = []
    if _GENERIC_HYGIENE.search(hay):
        reasons.append(
            "generic-hygiene claim (token/config robustness) - needs an unprivileged "
            "theft/insolvency PoC before it is submission-grade")
    elif (_CENTRAL.search(hay) and not _UNPRIV.search(hay)
          and not _holder_griefing(c)
          and not _CAPABILITY_ABSENCE.search(hay)):
        reasons.append(
            "admin-config/centralization claim - needs an unprivileged impact path")
    elif _SYMPTOM_ONLY.search(hay) and not _VALUE_IMPACT.search(hay):
        reasons.append(
            "symptom-only claim (silent return / missing revert / zero value) - "
            "needs a concrete victim and value-loss path before it is submission-grade")
    if reasons and is_dos_exception(c):
        return []
    if reasons and poc_backed and (_UNPRIV.search(hay) or _VALUE_IMPACT.search(hay)):
        return []
    return reasons


def is_poc_backed(status, poc_status):
    st = (status or "").strip().lower()
    poc = (poc_status or "").strip().lower()
    if poc.startswith("not") or poc in ("", "none", "no", "n/a", "pending", "suspected"):
        return False
    markers = ("executable", "differential", "written", "passing", "verified", "poc", "tested")
    return any(m in poc for m in markers)


_FORK_RE = re.compile(r"\bfork\b", re.I)


def check_fork(c, required):
    if not required:
        return []
    eb = (c["row"].get("evidence_boundary") or "").strip()
    if _FORK_RE.search(eb):
        return []
    return ["fork evidence (evidence_boundary must be fork:<chain>@<block>, not local-run/static)"]


def check_evidence(c):
    missing = []
    if not c["file"] or not str(c["line"]).strip():
        missing.append("file:line")
    if not (c["trigger"] or c["input_example"]):
        missing.append("trigger path / malicious input")
    confirmed = c["status"].lower().startswith("confirmed") or c["verdict"].upper() == "CONFIRMED"
    poc_backed = is_poc_backed(c["status"], (c["row"].get("poc_status") or ""))
    if not (confirmed and poc_backed):
        missing.append("confirmed + PoC-backed (status=confirmed-* and poc_status=written/passing/executable)")
    else:
        missing.extend(check_harm(c))
    return missing


def main():
    ap = argparse.ArgumentParser(description="Pre-submission Review gate for openaudit candidates.csv")
    ap.add_argument("--candidates", default=None, help="default: out/{slug}/candidates.csv")
    ap.add_argument("--slug", default=None)
    ap.add_argument("--handoff", default=None, help="default: out/{slug}/handoff/")
    ap.add_argument("--prior-audits", default=None, help="default: out/{slug}/prior-audits/")
    ap.add_argument("--impact-ruleset", default=None, help="default: out/{slug}/kb/impact-ruleset.md")
    ap.add_argument("--corpus-db", default=str(
        Path(__file__).resolve().parents[2] / "disclosed-findings-corpus" / "data" / "findings.db"))
    ap.add_argument("--protocol-name", default=None,
                    help="corpus dedup filter (protocol-name substring, e.g. Tornado)")
    ap.add_argument("--memory-db", default=_DEFAULT_MEM, help="institutional memory SQLite (empty disables)")
    ap.add_argument("--out", default=None, help="default: out/{slug}/review/")
    ap.add_argument("--dup-threshold", type=float, default=0.55)
    ap.add_argument("--known-threshold", type=float, default=0.50)
    ap.add_argument("--intra-threshold", type=float, default=0.85)
    ap.add_argument("--semantic-judge-cmd", default="",
                    help="optional command (judge_llm.py / judge_opencode.py contract) for a "
                         "second-pass semantic dup check on domain-overlapping pairs below the "
                         "lexical threshold")
    ap.add_argument("--semantic-judge-timeout", type=float, default=60.0)
    ap.add_argument("--semantic-top-k", type=int, default=3,
                    help="max domain-overlapping targets sent to the semantic judge per category")
    ap.add_argument("--semantic-max-checks", type=int, default=20,
                    help="global cap on semantic judge calls per review run")
    ap.add_argument("--sort-by-novelty", action="store_true",
                    help="order poc_queue with empty-corpus-context confirmed findings first "
                         "(a novelty signal, not proof)")
    ap.add_argument("--require-fork", action="store_true",
                    help="address targets: require evidence_boundary=fork:<chain>@<block>")
    ap.add_argument("--fail-on-blocker", action="store_true")
    args = ap.parse_args()

    if not args.candidates:
        if not args.slug:
            log("need --candidates or --slug")
            return 1
        args.candidates = f"out/{args.slug}/candidates.csv"
    cand_path = Path(args.candidates)
    if not cand_path.exists():
        log(f"candidates not found: {cand_path}")
        return 1

    slug = args.slug or cand_path.parent.name
    base = cand_path.parent
    handoff_dir = Path(args.handoff) if args.handoff else base / "handoff"
    prior_dir = Path(args.prior_audits) if args.prior_audits else base / "prior-audits"
    ruleset_p = Path(args.impact_ruleset) if args.impact_ruleset else base / "kb" / "impact-ruleset.md"
    out_dir = Path(args.out) if args.out else base / "review"
    out_dir.mkdir(parents=True, exist_ok=True)

    cands = load_candidates(cand_path)
    submitted, known = load_handoff(handoff_dir)
    prior = load_prior_chunks(prior_dir)
    ruleset = ruleset_p.read_text(encoding="utf-8", errors="replace") if ruleset_p.exists() else ""

    pool = [c["text"] for c in cands] + [s["text"] for s in submitted] + \
           [k["text"] for k in known] + [ch for _, ch in prior]
    vecs = tfidf([tokens(t) for t in pool]) if pool else []
    n_c = len(cands)
    n_s = len(submitted)
    n_k = len(known)
    prior_vecs = vecs[n_c + n_s + n_k:]

    semantic_calls = 0
    semantic_disabled = False
    semantic_notes = []

    def semantic_match(c, target, similarity):
        nonlocal semantic_calls, semantic_disabled
        if not args.semantic_judge_cmd or semantic_disabled:
            return None
        if semantic_calls >= max(args.semantic_max_checks, 0):
            return None
        semantic_calls += 1
        try:
            matched, reason = semantic_judge(
                args.semantic_judge_cmd, c, target, similarity,
                timeout=args.semantic_judge_timeout,
            )
        except Exception as exc:  # judge failure must not hide lexical results
            semantic_disabled = True
            semantic_notes.append(f"semantic judge unavailable: {exc}")
            log(f"[review] semantic judge unavailable ({exc}); continuing with lexical gate")
            return None
        return matched, reason

    sub_sigs = {s["dup_signature"] for s in submitted if s["dup_signature"]}
    intra = {}
    for i in range(n_c):
        for j in range(i):
            if i in intra:
                continue
            if cands[i]["dup_signature"] and cands[i]["dup_signature"] == cands[j]["dup_signature"]:
                intra[i] = (j, 1.0)
            elif vecs:
                sim = cos(vecs[i], vecs[j])
                if sim >= args.intra_threshold:
                    intra[i] = (j, sim)
                elif args.semantic_judge_cmd and domain_overlap(cands[i], cands[j]["text"]):
                    decision = semantic_match(cands[i], {
                        "id": cands[j]["id"],
                        "title": cands[j]["title"],
                        "body": cands[j]["text"],
                    }, sim)
                    if decision and decision[0]:
                        intra[i] = (j, f"semantic judge: {decision[1] or 'same root cause'}")

    results = []
    for i, c in enumerate(cands):
        reasons, fixes = [], []
        dup_refs = []

        if c["dup_signature"] and c["dup_signature"] in sub_sigs:
            dup_refs.append(f"submitted dup_signature={c['dup_signature']}")
        if n_s and vecs:
            scored = [(cos(vecs[i], vecs[n_c + j]), j) for j in range(n_s)]
            s, best = max(scored)
            if s >= args.dup_threshold:
                dup_refs.append(f"handoff submitted {submitted[best]['id'] or '?'} (sim {s:.2f})")
            elif args.semantic_judge_cmd:
                options = [
                    (sim, j) for sim, j in scored
                    if domain_overlap(c, submitted[j]["text"])
                ]
                for sim, j in sorted(options, reverse=True)[:max(args.semantic_top_k, 1)]:
                    decision = semantic_match(c, {
                        "id": submitted[j]["id"],
                        "title": "submitted finding",
                        "body": submitted[j]["text"],
                    }, sim)
                    if decision and decision[0]:
                        dup_refs.append(
                            f"semantic handoff submitted {submitted[j]['id'] or '?'} "
                            f"(lexical sim {sim:.2f}; judge: {decision[1] or 'same root cause'})"
                        )
                        break
        if prior_vecs:
            pscored = [(cos(vecs[i], prior_vecs[j]), j) for j in range(len(prior_vecs))]
            sp, best_p = max(pscored)
            if sp >= args.dup_threshold:
                dup_refs.append(f"prior audit {prior[best_p][0]} (sim {sp:.2f})")
            elif args.semantic_judge_cmd:
                options = [
                    (sim, j) for sim, j in pscored
                    if domain_overlap(c, prior[j][1] + " " + prior[j][0])
                ]
                for sim, j in sorted(options, reverse=True)[:max(args.semantic_top_k, 1)]:
                    decision = semantic_match(c, {
                        "id": prior[j][0],
                        "title": "prior audit",
                        "body": prior[j][0] + "\n" + prior[j][1],
                    }, sim)
                    if decision and decision[0]:
                        dup_refs.append(
                            f"semantic prior audit {prior[j][0]} "
                            f"(lexical sim {sim:.2f}; judge: {decision[1] or 'same root cause'})"
                        )
                        break
        chits = corpus_hits(c["text"], Path(args.corpus_db), args.protocol_name)
        for h in chits:
            if h["sim"] >= args.dup_threshold:
                dup_refs.append(f"corpus: {h['ref']} ({h['severity']}, sim {h['sim']:.2f})")
            elif args.semantic_judge_cmd and not dup_refs and domain_overlap(c, h.get("text", "")):
                decision = semantic_match(c, {
                    "id": h["ref"],
                    "title": h["ref"],
                    "body": h.get("text", ""),
                }, h["sim"])
                if decision and decision[0]:
                    dup_refs.append(
                        f"semantic corpus: {h['ref']} ({h['severity']}, lexical sim "
                        f"{h['sim']:.2f}; judge: {decision[1] or 'same root cause'})"
                    )
        if i in intra:
            j, sim = intra[i]
            if isinstance(sim, str):
                dup_refs.append(f"intra-run duplicate of {cands[j]['id']} ({sim})")
            else:
                dup_refs.append(f"intra-run duplicate of {cands[j]['id']} (sim {sim:.2f})")

        known_refs = []
        known_soft = []
        if n_k and vecs:
            best_k = max(range(n_k), key=lambda j: cos(vecs[i], vecs[n_c + n_s + j]))
            sk = cos(vecs[i], vecs[n_c + n_s + best_k])
            if sk >= args.known_threshold:
                ref = f"known issue {known[best_k]['id'] or '?'} (sim {sk:.2f})"
                if mechanism_match(c, known[best_k]["text"]):
                    known_refs.append(ref)
                else:
                    known_soft.append(ref + " [topic-only; no mechanism anchor]")

        if _MEM is not None and args.memory_db:
            try:
                hits = _MEM.memory_matches(
                    args.memory_db, slug, c["text"], c["dup_signature"],
                    c["file"], c.get("vuln_type", ""),
                    min_score=args.known_threshold, limit=3)
            except Exception as e:  # noqa: BLE001 - memory must never block the gate
                log(f"memory query failed: {e}")
                hits = []
            for h in hits:
                ref = f"memory {h['verdict']} #{h['id']} '{h['title'][:40]}' (sim {h['score']:.2f})"
                if h["verdict"] in ("duplicate", "accepted"):
                    dup_refs.append(ref)
                else:
                    known_refs.append(ref)

        ev_missing = check_evidence(c) + check_fork(c, args.require_fork)
        impact_ok, impact_reasons = check_impact(c, ruleset)
        poc_backed = is_poc_backed(c["status"], c.get("poc_status", ""))
        quality_reasons = check_quality(c, poc_backed=poc_backed)
        dos_exception = is_dos_exception(c)

        if dup_refs:
            verdict = "duplicate"
            reasons += dup_refs
            fixes.append("drop, or reframe only if root cause differs - cite the differing mechanism")
        elif known_refs:
            verdict = "known-issue"
            reasons += known_refs
            fixes.append("do not submit; map to the project's stated known issue")
        elif not impact_ok:
            verdict = "high-risk"
            reasons += impact_reasons
            fixes.append("re-map to a payable impact class or drop")
        elif known_soft:
            verdict = "uncertain"
            reasons += known_soft
            fixes.append(
                "compare entry point + root cause + impact; topic similarity alone is not a "
                "known-issue match")
        elif quality_reasons:
            verdict = "uncertain"
            reasons += quality_reasons
            fixes.append("show an unprivileged impact/PoC or drop (generic hygiene/admin-config)")
        elif ev_missing:
            hard = ("file:line", "trigger path / malicious input", "fork evidence")
            if any(any(k in m for k in hard) for m in ev_missing):
                verdict = "high-risk"
            else:
                verdict = "uncertain"
            reasons += [f"missing: {m}" for m in ev_missing]
            fixes.append("add the missing receipts before submitting")
        else:
            verdict = "ready"

        results.append({
            "id": c["id"], "title": c["title"], "severity": c["sev"],
            "verdict": verdict, "reasons": reasons, "fixes": fixes,
            "evidence_missing": ev_missing, "impact_ok": impact_ok,
            "corpus": [
                {"ref": h["ref"], "severity": h["severity"], "sim": h["sim"]}
                for h in chits
            ],
            "corpus_context": (c["row"].get("corpus_context") or "").strip(),
            "referee_verdict": c.get("verdict", ""),
            "file": c["file"], "line": c["line"],
            "vuln_type": c.get("vuln_type", ""),
            "status": c["status"], "tracking": c["tracking"],
            "advice": c["advice"], "poc_status": c["poc_status"],
            "dup_signature": c["dup_signature"], "summary": c["summary"],
            "harm": c.get("harm", ""), "known_soft": known_soft,
            "dos_exception": dos_exception,
        })

    with (out_dir / "review.jsonl").open("w", encoding="utf-8") as fh:
        for r in results:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    counts = Counter(r["verdict"] for r in results)
    lines = [f"# Submission review - {slug}", ""]
    lines.append(f"Candidates: {len(results)}  |  " + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    lines.append("")
    lines.append("| ID | Sev | Verdict | Title | Why |")
    lines.append("|---|---|---|---|---|")
    for r in results:
        why = "; ".join(r["reasons"][:2]) or "-"
        lines.append(f"| {r['id']} | {r['severity']} | **{r['verdict']}** | {r['title'][:70]} | {why[:110]} |")
    lines.append("")
    for verdict in ("duplicate", "known-issue", "high-risk", "uncertain", "ready"):
        group = [r for r in results if r["verdict"] == verdict]
        if not group:
            continue
        lines.append(f"## {verdict} ({len(group)})")
        lines.append("")
        for r in group:
            lines.append(f"- **{r['id']}** ({r['severity']}): {r['title']}")
            for x in r["reasons"]:
                lines.append(f"    - {x}")
            for x in r["fixes"]:
                lines.append(f"    - fix: {x}")
        lines.append("")
    poc_queue = [
        r for r in results
        if r["status"].lower().startswith("confirmed")
        and not is_poc_backed(r["status"], r["poc_status"])
        and r["impact_ok"]
        and r["tracking"].lower() != "ignored"
        and r["advice"].lower() not in ("drop",)
        and not any(
            "generic-hygiene" in x or "admin-config/centralization" in x
            for x in r["reasons"]
        )
    ]
    sev_rank = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "Info": 4, "Unknown": 5}
    if args.sort_by_novelty:
        # Empty corpus_context + referee-CONFIRMED is a novelty signal only, not
        # proof of novelty (see SKILL.md corpus caution): it reorders PoC work,
        # never waives the review gate.
        poc_queue.sort(key=lambda r: (
            novelty_priority(r),
            sev_rank.get(r["severity"], 9),
            r["id"],
        ))
    else:
        poc_queue.sort(key=lambda r: (sev_rank.get(r["severity"], 9), r["id"]))
    if poc_queue:
        lines.append(f"## PoC queue ({len(poc_queue)})")
        lines.append("")
        if args.sort_by_novelty:
            lines.append(
                "Confirmed candidates with impact evidence but no PoC; empty corpus_context + "
                "referee-CONFIRMED first (novelty signal only, not proof), then severity."
            )
        else:
            lines.append("Confirmed candidates with impact evidence but no PoC, ordered by severity.")
        lines.append("")
        lines.append("| Order | ID | Sev | File:line | Why |")
        lines.append("|---:|---|---|---|---|")
        for n, r in enumerate(poc_queue, 1):
            why = "; ".join(r["reasons"][:1]) or "missing PoC"
            lines.append(
                f"| {n} | {r['id']} | {r['severity']} | "
                f"`{r['file']}:{r['line']}` | {why[:90]} |"
            )
        lines.append("")
    (out_dir / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / "poc_queue.json").write_text(
        json.dumps(poc_queue, indent=2, ensure_ascii=False), encoding="utf-8")

    log(f"[review] {dict(counts)}  poc_queue={len(poc_queue)} -> {out_dir/'review.md'}")
    for note in semantic_notes:
        log(f"[review] {note}")
    blockers = counts.get("duplicate", 0) + counts.get("high-risk", 0)
    if args.fail_on_blocker and blockers:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
