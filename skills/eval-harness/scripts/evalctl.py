#!/usr/bin/env python3
import argparse
import csv
import json
import math
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ORG = "code-423n4"
DEFAULT_OUT = Path.home() / "openaudit" / "out"
DEFAULT_RUNS = Path.home() / "openaudit" / "eval-runs"
SEV_HM = ("Critical", "High", "Medium")
STOP = set(
    "the a an and or of to in for on with by is are be this that it its as at from into when if "
    "then than which who whom whose can could should would may might must not no nor so such own "
    "same too very s t will just don now also only any all each per via one two use used using "
    "value values amount amounts function functions".split()
)


def log(*a):
    print(*a, file=sys.stderr)


def slug_base(s):
    s = s.strip().strip("/")
    if s.endswith("-findings"):
        s = s[: -len("-findings")]
    return s


def workdir_for(args):
    return Path(args.workdir).expanduser() if args.workdir else DEFAULT_RUNS / slug_base(args.slug)


def run_git_clone(url, dest):
    if dest.exists():
        log(f"[fetch] reuse existing clone: {dest}")
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    log(f"[fetch] git clone {url} -> {dest}")
    r = subprocess.run(
        ["git", "clone", "--depth", "1", "--single-branch", url, str(dest)],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        log(f"[fetch] clone FAILED: {r.stderr.strip()[:400]}")
        return False
    return True


def parse_front_matter(text):
    fm = {}
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    fm[k.strip()] = v.strip().strip('"').strip("'")
    return fm


FIND_RE = re.compile(r"\[\s*\[?\s*([HM])-(\d+)\s*\]")
URL_RE = re.compile(r"\((https?://[^)]+)\)\s*$")


def parse_report(md_path):
    text = md_path.read_text(encoding="utf-8", errors="replace")
    fm = parse_front_matter(text)
    sections = []
    cur = None
    for line in text.splitlines():
        if line.startswith("## "):
            m = FIND_RE.search(line)
            if not m:
                cur = None
                continue
            sev = "High" if m.group(1) == "H" else "Medium"
            num = int(m.group(2))
            raw = line[3:].strip()
            url_m = URL_RE.search(raw)
            url = url_m.group(1) if url_m else ""
            title = FIND_RE.sub("", raw, count=1).strip().lstrip("]").strip()
            if url_m:
                title = title[: title.rfind("]")].strip() if "]" in title else title
            cur = {"id": f"{m.group(1)}-{num:02d}", "severity": sev,
                   "title": title, "issue_url": url, "body": []}
            sections.append(cur)
            continue
        if cur is not None:
            cur["body"].append(line)
    for s in sections:
        s["body"] = "\n".join(s["body"]).strip()
    return fm, sections


RISK_MAP = {"3": "High", "2": "Medium", "1": "Low", "Q": "QA"}


def parse_data(data_dir):
    out = []
    if not data_dir.exists():
        return out
    for f in sorted(data_dir.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        out.append({
            "risk": RISK_MAP.get(str(d.get("risk")), str(d.get("risk"))),
            "risk_raw": str(d.get("risk")),
            "title": d.get("title", ""),
            "issueId": str(d.get("issueId", "")),
            "issueUrl": d.get("issueUrl", ""),
            "originalIssueId": str(d.get("originalIssueId", "")),
            "handle": d.get("handle", ""),
        })
    return out


def cmd_fetch(args):
    slug = slug_base(args.slug)
    wd = workdir_for(args)
    ak = wd / "_answer_key"
    ak.mkdir(parents=True, exist_ok=True)

    if args.findings_src:
        findings = Path(args.findings_src).expanduser()
        if not findings.exists():
            log(f"[fetch] --findings-src not found: {findings}")
            return 1
    else:
        findings = ak / "findings"
        if not run_git_clone(f"https://github.com/{ORG}/{slug}-findings.git", findings):
            return 1

    report = None
    for name in ("report.md", "README.md"):
        if (findings / name).exists():
            report = findings / name
            break
    if report is None:
        log(f"[fetch] no report.md/README.md in {findings}")
        return 1

    fm, sections = parse_report(report)
    data = parse_data(findings / "data")
    by_issue = {r["issueId"]: r for r in data if r["issueId"]}

    gt = []
    for s in sections:
        rec = dict(s)
        rec["source"] = report.name
        m = re.search(r"/issues/(\d+)", s.get("issue_url", ""))
        if m:
            did = m.group(1)
            rec["issue_id"] = did
            d = by_issue.get(did)
            if d:
                rec["original_issue"] = d["originalIssueId"] or did
                rec["dup_handle"] = d["handle"]
        gt.append(rec)

    with (ak / "ground_truth.jsonl").open("w", encoding="utf-8") as fh:
        for rec in gt:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    hm = [g for g in gt if g["severity"] in ("High", "Medium")]
    sub_hm = [r for r in data if r["risk"] in ("High", "Medium")]
    roots = Counter(r["originalIssueId"] or r["issueId"] for r in sub_hm)
    meta = {
        "slug": slug,
        "title": fm.get("title", ""),
        "date": fm.get("date", ""),
        "contest": fm.get("contest", ""),
        "findings_url": fm.get("findings", ""),
        "findings_source": str(findings),
        "gt_counts": dict(Counter(g["severity"] for g in hm)),
        "gt_total": len(hm),
        "submission_counts": dict(Counter(r["risk"] for r in sub_hm)),
        "submission_total": len(sub_hm),
        "unique_roots": len(roots),
        "duplicate_submissions": max(0, len(sub_hm) - len(roots)),
    }

    if not args.skip_target:
        if args.target_src:
            tsrc = Path(args.target_src).expanduser()
            tdir = wd / "target"
            if tsrc.exists() and not tdir.exists():
                try:
                    os.symlink(tsrc, tdir)
                except OSError:
                    tdir = tsrc
            else:
                tdir = tdir if tdir.exists() else tsrc
        else:
            tdir = wd / "target"
            if not run_git_clone(f"https://github.com/{ORG}/{slug}.git", tdir):
                meta["target_error"] = "clone failed"
                tdir = None
        if tdir and (Path(tdir) / ".git").exists():
            r = subprocess.run(["git", "-C", str(tdir), "rev-parse", "HEAD"],
                               capture_output=True, text=True)
            if r.returncode == 0:
                meta["target_sha"] = r.stdout.strip()
        if tdir:
            meta["target_path"] = str(tdir)
        meta["scope_txt"] = str(Path(tdir) / "scope.txt") if tdir and (Path(tdir) / "scope.txt").exists() else ""

    (ak / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    log("[fetch] answer key written")
    log(f"[fetch] GT H/M: {meta['gt_counts']} total={meta['gt_total']}  "
        f"submissions={meta['submission_counts']} unique_roots={meta['unique_roots']} "
        f"dups={meta['duplicate_submissions']}")
    if meta.get("target_path"):
        log(f"[fetch] target: {meta['target_path']} @ {meta.get('target_sha','?')}")
    return 0


def norm_sev(raw):
    r = (raw or "").strip().lower()
    m = re.match(r"^\s*(critical|high|medium|med|low|info)\b", r)
    if m:
        t = m.group(1)
        return "Medium" if t == "med" else t.capitalize()
    if "critical" in r:
        return "Critical"
    if "high" in r:
        return "High"
    if "medium" in r or re.search(r"\bmed\b", r):
        return "Medium"
    if "low" in r:
        return "Low"
    if "info" in r:
        return "Info"
    return "Unknown"


def is_poc_backed(status, poc_status):
    st = (status or "").strip().lower()
    poc = (poc_status or "").strip().lower()
    if poc.startswith("not") or poc in ("", "none", "no", "n/a", "pending", "suspected"):
        return False
    markers = ("executable", "differential", "written", "passing", "verified", "poc", "tested")
    return any(m in poc for m in markers) or any(m in st for m in markers)


def cmd_parse(args):
    slug = slug_base(args.slug)
    wd = workdir_for(args)
    if args.candidates:
        cand = Path(args.candidates).expanduser()
    else:
        cand = DEFAULT_OUT / slug / "candidates.csv"
        if not cand.exists():
            cand = DEFAULT_OUT / args.slug / "candidates.csv"
    if not cand.exists():
        log(f"[parse] candidates.csv not found: {cand} (pass --candidates)")
        return 1

    with cand.open(encoding="utf-8", errors="replace") as fh:
        rows = list(csv.DictReader(fh))

    produced = []
    skipped = 0
    for r in rows:
        sev_raw = (r.get("referee_severity") or r.get("severity_claim") or "").strip()
        sev = norm_sev(sev_raw)
        tracking = (r.get("tracking") or "").strip().lower()
        verdict_raw = (r.get("referee_verdict") or "").strip().upper()
        advice = (r.get("submission_advice") or "").strip().lower()
        if tracking == "ignored" or verdict_raw == "BLOCKED" or advice == "drop":
            skipped += 1
            continue
        title = (r.get("title") or "").strip()
        if not title:
            vt = (r.get("vulnerability_type") or "").strip()
            sm = (r.get("summary") or "").strip()
            title = (vt + ": " + sm[:120]).strip(": ").strip()
        status = (r.get("status") or "").strip()
        verdict = (r.get("referee_verdict") or "").strip()
        poc_status = (r.get("poc_status") or "").strip()
        read_confirmed = status.lower().startswith("confirmed") or verdict.upper() == "CONFIRMED"
        poc_backed = is_poc_backed(status, poc_status)
        submitted = read_confirmed and poc_backed
        fname = Path(r.get("file") or "").name
        text = " ".join(x for x in (title, r.get("summary", ""), r.get("trigger_flow", ""), fname) if x)
        produced.append({
            "id": r.get("id", ""),
            "source_pipeline": (r.get("source_pipeline") or "").strip(),
            "severity": sev,
            "severity_raw": sev_raw,
            "title": title,
            "summary": r.get("summary", ""),
            "file": r.get("file", ""),
            "line": r.get("line", ""),
            "status": status,
            "referee_verdict": verdict,
            "submission_advice": advice,
            "poc_status": poc_status,
            "read_confirmed": read_confirmed,
            "poc_backed": poc_backed,
            "submitted": submitted,
            "text": text,
        })

    with (wd / "produced.jsonl").open("w", encoding="utf-8") as fh:
        for rec in produced:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    hm = [p for p in produced if p["severity"] in SEV_HM]
    overclaims = [p for p in hm if p["submission_advice"] == "submit" and not p["submitted"]]
    log(f"[parse] {len(produced)} rows -> {len(hm)} H/M  "
        f"skipped_blocked={skipped}  "
        f"sev={dict(Counter(p['severity'] for p in produced))}  "
        f"read_confirmed={sum(1 for p in hm if p['read_confirmed'])}  "
        f"poc_backed={sum(1 for p in hm if p['submitted'])}  "
        f"submit_without_poc={len(overclaims)}")
    if overclaims:
        log("[parse] overclaims: " + ", ".join(p["id"] or p["title"] for p in overclaims))
    return 0


def tok(s):
    return [w for w in re.findall(r"[a-z0-9]{3,}", (s or "").lower()) if w not in STOP]


def build_vectors(docs):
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


def judge(cmd, produced, truth, sim):
    payload = json.dumps({"produced": produced, "truth": truth, "similarity": round(sim, 4)})
    try:
        r = subprocess.run(cmd, shell=True, input=payload, capture_output=True, text=True, timeout=180)
        m = re.search(r"\{.*\}", r.stdout, re.S)
        if not m:
            return None
        d = json.loads(m.group(0))
        return {"match": bool(d.get("match")), "reason": str(d.get("reason", ""))}
    except Exception as e:
        log(f"[judge] error: {e}")
        return None


def load_jsonl(p):
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


TRIGGER_REPORTS = {
    "8.6": "accounting-first.md",
    "8.7": "state-inconsistency.md",
    "8.8": "economic-game-theory.md",
}
TRIGGER_RE = re.compile(
    r"^\s*(?:[-*]\s*)?8\.([678])\s*:\s*(run|waived)\b(.*)$",
    re.IGNORECASE,
)


def parse_trigger_attestations(text):
    """Return {pipeline: (status, reason)} parsed from cross-cutting.md."""
    found = {}
    for line in text.splitlines():
        clean = line.replace("**", "").replace("`", "")
        m = TRIGGER_RE.match(clean)
        if not m:
            continue
        key = f"8.{m.group(1)}"
        status = m.group(2).lower()
        rest = m.group(3).strip()
        reason = rest.lstrip("-—:").strip()
        found[key] = (status, reason)
    return found


def run_artifact_warnings(out_root, slug, wd):
    """Check mandatory 8.5/8.6/8.7/8.8 artifacts and lint the ledger."""
    warnings = []
    reports = out_root / slug / "reports"
    cross = reports / "cross-cutting.md"
    if not cross.exists():
        warnings.append(
            "8.5 cross-cutting report missing "
            f"(out/{slug}/reports/cross-cutting.md); this score may reflect a "
            "partial pipeline roster")
    else:
        att = parse_trigger_attestations(
            cross.read_text(encoding="utf-8", errors="replace")
        )
        for key, report_name in TRIGGER_REPORTS.items():
            if key not in att:
                warnings.append(
                    f"{key} trigger attestation missing from cross-cutting.md"
                )
                continue
            status, reason = att[key]
            if status == "waived":
                if not reason or reason == "<reason>":
                    warnings.append(f"{key} waived without a reason")
            elif not (reports / report_name).exists():
                warnings.append(
                    f"{key} triggered (run) but reports/{report_name} is missing"
                )

    ledger = reports / "dismissal-ledger.csv"
    if not ledger.exists():
        if cross.exists():
            warnings.append(f"dismissal ledger missing (out/{slug}/reports/dismissal-ledger.csv)")
    else:
        lint = Path(__file__).resolve().parents[2] / "openaudit" / "templates" / "dismissal_lint.py"
        if not lint.is_file():
            warnings.append("dismissal_lint.py not found; ledger was not checked")
        else:
            cmd = [sys.executable, str(lint), str(ledger)]
            target = wd / "target"
            if target.is_dir():
                cmd += ["--target-root", str(target)]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                detail = (r.stderr or r.stdout or "").strip().splitlines()
                msg = detail[0] if detail else f"exit {r.returncode}"
                warnings.append(f"dismissal ledger lint failed: {msg}")
    return warnings


def cmd_score(args):
    slug = slug_base(args.slug)
    wd = workdir_for(args)
    gt = [g for g in load_jsonl(wd / "_answer_key" / "ground_truth.jsonl")
          if g.get("severity") in ("High", "Medium")]
    produced = load_jsonl(wd / "produced.jsonl")
    meta = {}
    mp = wd / "_answer_key" / "meta.json"
    if mp.exists():
        meta = json.loads(mp.read_text())
    if not gt:
        log("[score] empty ground truth (run fetch first)")
        return 1
    if not produced:
        log("[score] empty produced.jsonl (run parse first)")
        return 1

    artifact_warnings = run_artifact_warnings(DEFAULT_OUT, slug, wd)

    gt_docs = [tok((g.get("title", "") + " " + g.get("body", ""))) for g in gt]
    p_docs = [tok(p.get("text", "")) for p in produced]
    vecs = build_vectors(gt_docs + p_docs)
    gv = vecs[: len(gt_docs)]
    pv = vecs[len(gt_docs):]

    aligned = []
    lowconf = []
    overrides = {}
    ov_path = Path(args.overrides).expanduser() if args.overrides else wd / "match-overrides.json"
    if ov_path.exists():
        try:
            overrides = json.loads(ov_path.read_text(encoding="utf-8"))
        except Exception as e:
            log(f"[score] bad overrides {ov_path}: {e}")
    gt_by_id = {g.get("id", ""): j for j, g in enumerate(gt)}
    cache_path = wd / "judge-cache.json"
    cache = {}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    def cached_judge(p, g, sim):
        key = f"{p.get('id','')}::{g.get('id','')}::{sim:.4f}"
        hit = cache.get(key)
        if hit is not None:
            return hit
        d = judge(args.judge_cmd, p, g, sim)
        if d is not None:
            cache[key] = d
            cache_path.write_text(json.dumps(cache, indent=1, sort_keys=True), encoding="utf-8")
        return d

    for i, p in enumerate(produced):
        sims = sorted(((cos(pv[i], gv[j]), j) for j in range(len(gt))), reverse=True)
        best_sim, best_j = sims[0]
        ov = overrides.get(p.get("id", ""))
        if ov and ov.get("gt_id") in gt_by_id:
            j = gt_by_id[ov["gt_id"]]
            aligned.append((i, j, cos(pv[i], gv[j]), "manual", ov.get("reason", "")))
            continue
        chosen = None
        if best_sim >= args.threshold:
            chosen = (best_j, best_sim, "threshold", "")
        elif args.judge_cmd:
            # Judge the top-k plausible GT rows, not just the single best cosine.
            # A true match often sits below an unrelated high-similarity row.
            for s, j in sims[: max(1, args.topk)]:
                if s < args.judge_floor:
                    break
                d = cached_judge(p, gt[j], s)
                if d is not None and d.get("match") is True:
                    chosen = (j, s, "judge", d.get("reason", ""))
                    break
        if chosen:
            aligned.append((i, *chosen))
        elif best_sim >= args.judge_floor:
            lowconf.append((i, best_j, best_sim))

    matched_all = {j for _, j, *_ in aligned}
    matched_conf = {j for i, j, *_ in aligned if produced[i]["submitted"]}
    matched_read = {j for i, j, *_ in aligned if produced[i].get("read_confirmed")}
    hm_idx = [i for i, p in enumerate(produced) if p["severity"] in SEV_HM]
    sub_idx = [i for i in hm_idx if produced[i]["submitted"]]
    read_idx = [i for i in hm_idx if produced[i].get("read_confirmed")]
    aligned_sub = {i for i, *_ in aligned if produced[i]["submitted"]}
    aligned_read = {i for i, *_ in aligned if produced[i].get("read_confirmed")}
    per_gt = Counter(j for _, j, *_ in aligned)
    dups = [(j, per_gt[j]) for j in per_gt if per_gt[j] > 1]

    def recall(idx):
        return (sum(1 for j in idx if j in matched_all) / len(idx)) if idx else None

    def recall_conf(idx):
        return (sum(1 for j in idx if j in matched_conf) / len(idx)) if idx else None

    def recall_read(idx):
        return (sum(1 for j in idx if j in matched_read) / len(idx)) if idx else None

    high_idx = [j for j, g in enumerate(gt) if g["severity"] == "High"]
    med_idx = [j for j, g in enumerate(gt) if g["severity"] == "Medium"]
    fp = [produced[i] for i in sub_idx if i not in aligned_sub]
    fp_read = [produced[i] for i in read_idx if i not in aligned_read]
    overclaims = [produced[i] for i in hm_idx
                  if (produced[i].get("submission_advice") or "") == "submit"
                  and not produced[i]["submitted"]]

    score = {
        "slug": slug,
        "gt_total": len(gt),
        "gt_counts": dict(Counter(g["severity"] for g in gt)),
        "produced_total": len(produced),
        "produced_hm": len(hm_idx),
        "pipelines": dict(Counter(
            (p.get("source_pipeline") or "unknown") for p in produced)),
        "produced_submitted": len(sub_idx),
        "produced_read_confirmed": len(read_idx),
        "matched_gt_all": len(matched_all),
        "matched_gt_confirmed": len(matched_conf),
        "matched_gt_read_confirmed": len(matched_read),
        "matched_gt_ids": [gt[j].get("id", "") for j in sorted(matched_all)],
        "missed_gt_ids": [g.get("id", "") for j, g in enumerate(gt) if j not in matched_all],
        "missed_gt": [
            {"id": g.get("id", ""), "severity": g.get("severity", ""),
             "title": g.get("title", "")}
            for j, g in enumerate(gt) if j not in matched_all
        ],
        "recall_all": recall(list(range(len(gt)))),
        "recall_confirmed": recall_conf(list(range(len(gt)))),
        "recall_read_confirmed": recall_read(list(range(len(gt)))),
        "recall_high": recall(high_idx),
        "recall_medium": recall(med_idx),
        "recall_high_confirmed": recall_conf(high_idx),
        "recall_medium_confirmed": recall_conf(med_idx),
        "precision_submitted": (len(aligned_sub) / len(sub_idx)) if sub_idx else None,
        "precision_read_confirmed": (len(aligned_read) / len(read_idx)) if read_idx else None,
        "poc_backed_coverage": (len(sub_idx) / len(read_idx)) if read_idx else None,
        "false_positives": len(fp),
        "false_positives_read_confirmed": len(fp_read),
        "submit_overclaims": len(overclaims),
        "submit_overclaim_ids": [p.get("id", "") for p in overclaims],
        "duplicates": sum(c - 1 for _, c in dups),
        "threshold": args.threshold,
        "judge_floor": args.judge_floor,
        "judge_used": bool(args.judge_cmd),
        "judge_topk": args.topk,
        "overrides_used": sum(1 for _, _, _, via, _ in aligned if via == "manual"),
        "artifact_warnings": artifact_warnings,
        "matches": [
            {"produced_id": produced[i].get("id", ""),
             "gt_id": gt[j].get("id", ""),
             "similarity": round(sim, 4),
             "via": via,
             "reason": reason}
            for i, j, sim, via, reason in sorted(aligned, key=lambda x: (gt[x[1]].get("id", ""), produced[x[0]].get("id", "")))
        ],
        "meta": meta,
    }
    (wd / "score.json").write_text(json.dumps(score, indent=2), encoding="utf-8")

    def pct(x):
        return "n/a" if x is None else f"{x*100:.0f}%"

    lines = []
    lines.append(f"# Eval scorecard - {slug}")
    lines.append("")
    if meta.get("title"):
        lines.append(f"**{meta['title']}**  ({meta.get('date','')}, contest {meta.get('contest','')})")
        lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    lines.append(f"| Answer key (unique H/M) | {score['gt_counts']} total={score['gt_total']} |")
    lines.append(f"| Produced H/M | {score['produced_hm']} (read-confirmed {score['produced_read_confirmed']}, PoC-backed {score['produced_submitted']}) |")
    if score["pipelines"]:
        if set(score["pipelines"]) == {"unknown"}:
            lines.append("| Discovery pipelines | not recorded (pre-roster run) |")
        else:
            roster = ", ".join(f"{name} ({count})" for name, count in sorted(score["pipelines"].items()))
            lines.append(f"| Discovery pipelines | {len(score['pipelines'])}: {roster} |")
    if score["artifact_warnings"]:
        lines.append("| Artifact warning | " + "; ".join(score["artifact_warnings"]).replace("|", "/") + " |")
    lines.append(f"| Recall - all | {pct(score['recall_all'])} ({score['matched_gt_all']}/{score['gt_total']}) |")
    lines.append(f"| Recall - PoC-backed | {pct(score['recall_confirmed'])} ({score['matched_gt_confirmed']}/{score['gt_total']}) |")
    lines.append(f"| Recall - read-confirmed | {pct(score['recall_read_confirmed'])} ({score['matched_gt_read_confirmed']}/{score['gt_total']}) |")
    lines.append(f"| Recall - High | {pct(score['recall_high'])} |")
    lines.append(f"| Recall - Medium | {pct(score['recall_medium'])} |")
    lines.append(f"| Recall - High (PoC-backed) | {pct(score['recall_high_confirmed'])} |")
    lines.append(f"| Recall - Medium (PoC-backed) | {pct(score['recall_medium_confirmed'])} |")
    lines.append(f"| PoC-backed coverage | {pct(score['poc_backed_coverage'])} |")
    lines.append(f"| Precision - PoC-backed | {pct(score['precision_submitted'])} |")
    lines.append(f"| Precision - read-confirmed | {pct(score['precision_read_confirmed'])} |")
    lines.append(f"| False positives (PoC-backed) | {score['false_positives']} |")
    lines.append(f"| False positives (read-confirmed) | {score['false_positives_read_confirmed']} |")
    lines.append(f"| Submission overclaims (submit without PoC) | {score['submit_overclaims']} |")
    lines.append(f"| Duplicate submissions | {score['duplicates']} |")
    lines.append("")

    if score["matches"]:
        lines.append(f"## Matched pairs ({len(score['matches'])})")
        lines.append("")
        lines.append("| Produced | Answer-key | sim | via |")
        lines.append("|---|---|---|---|")
        for m in score["matches"]:
            lines.append(f"| {m['produced_id']} | {m['gt_id']} | {m['similarity']:.2f} | {m['via']} |")
        lines.append("")

    missed = [g for j, g in enumerate(gt) if j not in matched_all]
    lines.append(f"## Missed answer-key findings ({len(missed)})")
    lines.append("")
    if missed:
        lines.append("| ID | Sev | Title |")
        lines.append("|---|---|---|")
        for g in missed:
            lines.append(f"| {g.get('id','')} | {g['severity']} | {g['title']} |")
    else:
        lines.append("_none - full recall_")
    lines.append("")

    lines.append(f"## False positives (PoC-backed but unmatched) ({len(fp)})")
    lines.append("")
    if fp:
        lines.append("| ID | Sev claimed | Title |")
        lines.append("|---|---|---|")
        for p in fp:
            lines.append(f"| {p['id']} | {p['severity']} | {p['title'][:110]} |")
    else:
        lines.append("_none_")
    lines.append("")

    if fp_read:
        lines.append(f"## Read-confirmed but unmatched (no PoC) ({len(fp_read)})")
        lines.append("")
        lines.append("| ID | Sev claimed | Title |")
        lines.append("|---|---|---|")
        for p in fp_read:
            lines.append(f"| {p['id']} | {p['severity']} | {p['title'][:110]} |")
        lines.append("")

    lines.append(f"## Duplicates ({score['duplicates']})")
    lines.append("")
    if dups:
        lines.append("| Answer-key ID | Title | Produced rows |")
        lines.append("|---|---|---|")
        for j, c in sorted(dups, key=lambda x: -x[1]):
            ids = ", ".join(produced[i]["id"] for i, jj, *_ in aligned if jj == j)
            lines.append(f"| {gt[j].get('id','')} | {gt[j]['title'][:80]} | {c} ({ids}) |")
    else:
        lines.append("_none_")
    lines.append("")

    if lowconf:
        lines.append(f"## Low-confidence pairs to review (sim in [{args.judge_floor}, {args.threshold}))")
        lines.append("")
        lines.append("| Produced | Answer-key | sim |")
        lines.append("|---|---|---|")
        for i, j, s in sorted(lowconf, key=lambda x: -x[2])[:20]:
            lines.append(f"| {produced[i]['id']}: {produced[i]['title'][:60]} | "
                         f"{gt[j].get('id','')}: {gt[j]['title'][:60]} | {s:.2f} |")
        lines.append("")

    (wd / "scorecard.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"[score] recall_all={pct(score['recall_all'])} recall_confirmed={pct(score['recall_confirmed'])} "
        f"precision_submitted={pct(score['precision_submitted'])} dups={score['duplicates']} "
        f"fp={score['false_positives']}")
    for warning in artifact_warnings:
        log(f"[score] WARN: {warning}")
    log(f"[score] wrote {wd/'score.json'} and {wd/'scorecard.md'}")
    return 0


def _git_head():
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parents[3],
            capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or None
    except Exception:
        return None


def cmd_baseline(args):
    wd = workdir_for(args)
    src = wd / "score.json"
    if not src.exists():
        log("[baseline] no score.json (run score first)")
        return 1
    data = json.loads(src.read_text(encoding="utf-8"))
    data["_baseline"] = {
        "saved_ts": datetime.now().isoformat(timespec="seconds"),
        "commit": _git_head(),
        "note": args.note or "",
    }
    dst = Path(args.out) if args.out else wd / "baseline.json"
    dst.write_text(json.dumps(data, indent=2), encoding="utf-8")
    log(f"[baseline] saved {src} -> {dst}")
    return 0


def cmd_regress(args):
    wd = workdir_for(args)
    cur_p = wd / "score.json"
    base_p = Path(args.baseline) if args.baseline else wd / "baseline.json"
    if not cur_p.exists():
        log("[regress] no score.json (run score first)")
        return 1
    if not base_p.exists():
        log(f"[regress] baseline {base_p} missing (run baseline first)")
        return 1
    cur = json.loads(cur_p.read_text(encoding="utf-8"))
    base = json.loads(base_p.read_text(encoding="utf-8"))

    def num(d, key):
        v = d.get(key)
        return 0 if v is None else v

    fails = []
    warns = []

    # Any new false positive is an automatic regression (Krait shadow:regress rule).
    for key, label in (
        ("false_positives", "false positives (PoC-backed)"),
        ("false_positives_read_confirmed", "false positives (read-confirmed)"),
    ):
        b, c = num(base, key), num(cur, key)
        if c > b:
            fails.append(f"{label}: {b} -> {c} (+{c - b})")

    # Recall must not drop by more than the allowed margin (default 2pp).
    for key in ("recall_all", "recall_confirmed", "recall_high"):
        b, c = base.get(key), cur.get(key)
        if b is None or c is None:
            continue
        drop = b - c
        if drop > args.max_recall_drop:
            fails.append(
                f"{key}: {b*100:.1f}% -> {c*100:.1f}% (-{drop*100:.1f}pp, "
                f"limit {args.max_recall_drop*100:.1f}pp)")

    # Flat recall can hide a root swap: losing one answer-key root while gaining
    # another leaves the percentage unchanged. Track root identities directly.
    base_matched = base.get("matched_gt_ids")
    cur_matched = cur.get("matched_gt_ids")
    if base_matched is not None and cur_matched is not None:
        new_misses = sorted(set(base_matched) - set(cur_matched))
        recovered = sorted(set(cur_matched) - set(base_matched))
        if new_misses:
            fails.append(
                "newly missed answer-key roots: " + ", ".join(new_misses))
        if recovered:
            warns.append(
                "recovered roots vs baseline: " + ", ".join(recovered))

    # Submission-grade discipline must not slip.
    b, c = num(base, "submit_overclaims"), num(cur, "submit_overclaims")
    if c > b:
        fails.append(f"submit overclaims: {b} -> {c} (+{c - b})")
    b, c = num(base, "duplicates"), num(cur, "duplicates")
    if c > b:
        warns.append(f"duplicates: {b} -> {c} (+{c - b})")

    def fmt(key, d):
        v = d.get(key)
        if v is None:
            return "n/a"
        if key.startswith(("recall", "precision", "poc_backed")):
            return f"{v*100:.1f}%"
        return str(v)

    rows = [
        ("recall_all", "Recall - all"),
        ("recall_confirmed", "Recall - PoC-backed"),
        ("recall_high", "Recall - High"),
        ("false_positives", "False positives (PoC-backed)"),
        ("false_positives_read_confirmed", "False positives (read-confirmed)"),
        ("precision_submitted", "Precision - PoC-backed"),
        ("submit_overclaims", "Submission overclaims"),
        ("duplicates", "Duplicates"),
    ]
    print(f"# Eval regression - {cur.get('slug') or args.slug}")
    print()
    print("| Metric | Baseline | Current | Delta |")
    print("|---|---|---|---|")
    for key, label in rows:
        bv, cv = base.get(key), cur.get(key)
        if isinstance(bv, float) and isinstance(cv, float):
            delta = f"{(cv - bv)*100:+.1f}pp"
        elif isinstance(bv, (int, float)) and isinstance(cv, (int, float)):
            delta = f"{cv - bv:+g}"
        else:
            delta = "n/a"
        print(f"| {label} | {fmt(key, base)} | {fmt(key, cur)} | {delta} |")
    print()
    if warns:
        for w in warns:
            print(f"WARN: {w}")
        print()
    if fails:
        for f in fails:
            print(f"FAIL: {f}")
        print(f"\nREGRESSION: {len(fails)} blocking change(s) vs {base_p}")
        return 1
    print(f"OK: no blocking regression vs {base_p}")
    return 0


def cmd_misses(args):
    """List every unmatched H/M root with its nearest produced row.

    Diagnostic only: the cosine distance says whether discovery touched the
    root ("surfaced-adjacent") or never surfaced it. It is not a score and
    never changes `score.json`.
    """
    slug = slug_base(args.slug)
    wd = workdir_for(args)
    gt = [g for g in load_jsonl(wd / "_answer_key" / "ground_truth.jsonl")
          if g.get("severity") in ("High", "Medium")]
    produced = load_jsonl(wd / "produced.jsonl")
    score = {}
    sp = wd / "score.json"
    if sp.exists():
        score = json.loads(sp.read_text(encoding="utf-8"))
    matched = set(score.get("matched_gt_ids") or [])
    if not matched and score.get("matched_gt_all"):
        log("[misses] score.json predates matched_gt_ids; re-run score first")
        return 1
    gt_ids = {g.get("id", "") for g in gt}
    matched &= gt_ids
    missed = [g for g in gt if g.get("id", "") not in matched]
    out_path = Path(args.out) if args.out else wd / "missed-roots.md"

    lines = [f"# Missed roots - {slug}", ""]
    roster = score.get("pipelines") or {}
    if roster and set(roster) - {"unknown"}:
        lines.append("Pipelines: " + ", ".join(
            f"{name} ({count})" for name, count in sorted(roster.items())))
        lines.append("")
    elif roster:
        lines.append("Pipeline roster: not recorded (pre-roster run).")
        lines.append("")
    lines.append(f"{len(missed)} of {len(gt)} answer-key H/M roots unmatched.")
    lines.append("")
    lines.append("`cosine-near` = nearest produced row is at or above the")
    lines.append(f"diagnostic cosine floor ({args.floor:.2f}). It is a shortlist")
    lines.append("for inspection, not evidence that discovery touched the root.")
    lines.append("")

    if missed and produced:
        gt_docs = [tok((g.get("title", "") + " " + g.get("body", ""))) for g in gt]
        p_docs = [tok(p.get("text", "")) for p in produced]
        vecs = build_vectors(gt_docs + p_docs)
        gv, pv = vecs[:len(gt_docs)], vecs[len(gt_docs):]
        index = {g.get("id", ""): j for j, g in enumerate(gt)}
        lines.append("| GT | Sev | Title | Nearest produced | sim | status |")
        lines.append("|---|---|---|---|---|---|")
        for g in missed:
            j = index[g.get("id", "")]
            best = max(((cos(pv[i], gv[j]), i) for i in range(len(produced))),
                       default=(0.0, None))
            if best[1] is not None and best[0] >= args.floor:
                near = produced[best[1]].get("id", "?")
                sim = f"{best[0]:.2f}"
                status = "cosine-near"
            else:
                near, sim, status = "-", "-", "no near row"
            lines.append(
                f"| {g.get('id','')} | {g.get('severity','')} | "
                f"{g.get('title','').replace('|', '/')[:100]} | {near} | {sim} | {status} |")
    elif missed:
        lines.append("No produced rows to compare.")
    else:
        lines.append("_none - full recall_")
    lines.append("")
    lines.append("Backfill is forbidden: this file is a regression target for the")
    lines.append("next run, not an addition to the frozen candidate set.")
    lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:12]))
    log(f"[misses] {len(missed)} unmatched root(s) -> {out_path}")
    return 0


def cmd_funnel(args):
    """Two-stage recovery funnel for missed roots.

    The blind score only answers "was the root in the final H/M set". This
    splits the loss into two stages:

      surface    - the mechanism appeared at all (any severity, even dismissed)
      promotion  - the surfaced root became an H/M candidate with an anchor/PoC

    Surface is a human/ledger judgment: a cosine-near row is a shortlist, not
    evidence the root was understood. The input is a CSV with:
      gt_id, severity, surfaced, promoted_raw, promoted, poc, anchor
    where the four flags are 0/1. `promoted_raw` is the pre-audit severity
    filter, `promoted` is after re-adjudication.

    Diagnostic only: never changes score.json and never backfills candidates.
    """
    slug = slug_base(args.slug)
    wd = workdir_for(args)
    ledger = Path(args.ledger).expanduser()
    if not ledger.exists():
        log(f"[funnel] ledger not found: {ledger}")
        return 1
    with ledger.open(newline="", encoding="utf-8", errors="replace") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        log("[funnel] empty ledger")
        return 1

    required = ("gt_id", "severity", "surfaced", "promoted_raw", "promoted", "poc", "anchor")
    missing = [k for k in required if k not in (rows[0] or {})]
    if missing:
        log("[funnel] ledger missing column(s): " + ", ".join(missing))
        return 1

    def flag(row, key):
        v = (row.get(key) or "").strip().lower()
        if v in ("1", "yes", "true", "y"):
            return 1
        if v in ("0", "no", "false", "n", ""):
            return 0
        raise ValueError(f"{row.get('gt_id','?')}: {key}={v!r} is not 0/1")

    records = []
    errors = []
    for row in rows:
        gid = (row.get("gt_id") or "?").strip()
        try:
            surfaced = flag(row, "surfaced")
            promoted_raw = flag(row, "promoted_raw")
            promoted = flag(row, "promoted")
            poc = flag(row, "poc")
        except ValueError as exc:
            errors.append(str(exc))
            continue
        sev = (row.get("severity") or "").strip()
        anchor = (row.get("anchor") or "").strip()
        if surfaced == 0 and (promoted_raw or promoted or poc):
            errors.append(f"{gid}: promoted/poc set without surface")
        if promoted and not anchor:
            errors.append(f"{gid}: promoted row has no anchor")
        if promoted and surfaced == 0:
            errors.append(f"{gid}: promoted row was not surfaced")
        if poc and not promoted:
            errors.append(f"{gid}: poc row was not promoted")
        records.append({
            "gt_id": gid, "severity": sev, "surfaced": surfaced,
            "promoted_raw": promoted_raw, "promoted": promoted, "poc": poc,
            "anchor": anchor,
        })
    if errors:
        for err in errors:
            log(f"[funnel] ERROR {err}")
        return 1

    total = len(records)
    surfaced = sum(r["surfaced"] for r in records)
    promoted_raw = sum(r["promoted_raw"] for r in records)
    promoted = sum(r["promoted"] for r in records)
    poc = sum(r["poc"] for r in records)

    def rate(n, d):
        return (n / d) if d else None

    def pct(v):
        return "n/a" if v is None else f"{v * 100:.0f}%"

    by_sev = {}
    for sev in ("High", "Medium"):
        idx = [r for r in records if r["severity"] == sev]
        by_sev[sev] = {
            "total": len(idx),
            "surfaced": sum(r["surfaced"] for r in idx),
            "promoted_raw": sum(r["promoted_raw"] for r in idx),
            "promoted": sum(r["promoted"] for r in idx),
            "poc": sum(r["poc"] for r in idx),
        }

    result = {
        "slug": slug,
        "ledger": str(ledger),
        "total": total,
        "surfaced": surfaced,
        "promoted_raw": promoted_raw,
        "promoted": promoted,
        "poc": poc,
        "surface_rate": rate(surfaced, total),
        "promotion_rate_raw": rate(promoted_raw, surfaced),
        "promotion_rate": rate(promoted, surfaced),
        "poc_rate": rate(poc, promoted),
        "end_to_end_rate": rate(promoted, total),
        "by_severity": by_sev,
        "rows": records,
    }

    lines = [f"# Recovery funnel - {slug}", ""]
    lines.append(f"Ledger: `{ledger}`  ")
    lines.append("Stages: surface (mechanism appears) -> promotion (H/M with anchor/PoC).")
    lines.append("")
    lines.append("| Stage | Count | Rate |")
    lines.append("|---|---|---|")
    lines.append(f"| Answer-key roots | {total} | - |")
    lines.append(f"| Surfaced | {surfaced} | {pct(result['surface_rate'])} of all |")
    lines.append(f"| Promoted (pre-audit) | {promoted_raw} | {pct(result['promotion_rate_raw'])} of surfaced |")
    lines.append(f"| Promoted (after re-adjudication) | {promoted} | {pct(result['promotion_rate'])} of surfaced |")
    lines.append(f"| PoC-backed | {poc} | {pct(result['poc_rate'])} of promoted |")
    lines.append(f"| End-to-end | {promoted} | {pct(result['end_to_end_rate'])} of all |")
    lines.append("")
    lines.append("| Severity | Total | Surfaced | Promoted raw | Promoted | PoC |")
    lines.append("|---|---|---|---|---|---|")
    for sev, s in by_sev.items():
        if not s["total"]:
            continue
        lines.append(f"| {sev} | {s['total']} | {s['surfaced']} | {s['promoted_raw']} | {s['promoted']} | {s['poc']} |")
    missed_surface = [r["gt_id"] for r in records if not r["surfaced"]]
    if missed_surface:
        lines.append("")
        lines.append("Not surfaced: " + ", ".join(missed_surface) + ".")
    dropped = [r["gt_id"] for r in records if r["surfaced"] and not r["promoted"]]
    if dropped:
        lines.append("")
        lines.append("Surfaced but not promoted: " + ", ".join(dropped) + ".")
    lines.append("")
    lines.append("Diagnostic only: this file never changes `score.json`; missed roots are")
    lines.append("regression targets, not backfills. A high assisted promotion rate does not")
    lines.append("raise blind recall - the goal is fewer unanchored dismissals next run.")
    lines.append("")

    out = Path(args.out) if args.out else wd
    if out.suffix == ".md":
        md_path, json_path = out, out.with_suffix(".json")
    else:
        out.mkdir(parents=True, exist_ok=True)
        md_path, json_path = out / "funnel.md", out / "funnel.json"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    json_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("\n".join(lines))
    log(f"[funnel] surface={surfaced}/{total} raw={promoted_raw}/{surfaced} "
        f"promoted={promoted}/{surfaced} poc={poc}/{promoted} -> {md_path}")
    return 0


def cmd_blind(args):
    slug = slug_base(args.slug)
    wd = workdir_for(args)
    meta_p = wd / "_answer_key" / "meta.json"
    meta = json.loads(meta_p.read_text()) if meta_p.exists() else {}
    target = meta.get("target_path") or str(wd / "target")
    scope = meta.get("scope_txt") or ""
    brief = [
        f"# BLIND eval brief - {slug}",
        "",
        f"Target source: {target}",
        f"Commit: {meta.get('target_sha','(unknown - clone with evalctl fetch)')}",
        f"Scope file: {scope or '(none found; use README scope table)'}",
        "",
        "## Rules (graded blind run)",
        "1. Audit ONLY the target above; citations are path:line against its commit.",
        f"2. Do NOT read {wd}/_answer_key, any *-findings repo, or any C4 report for this contest.",
        "3. Do not search the web for this contest's published findings.",
        "4. Write findings to out/<run-slug>/candidates.csv (skills/openaudit/templates/candidates.sample.csv schema).",
        "5. Goal: maximize unique H/M recall while minimizing duplicate submissions and false positives.",
        "",
        f"Suggested: /openaudit {target} <Project> --mode audit",
        "",
        "After the run: `evalctl.py parse` then `evalctl.py score`.",
    ]
    (wd / "BLIND_BRIEF.md").write_text("\n".join(brief) + "\n", encoding="utf-8")
    print("\n".join(brief))
    return 0


def main():
    ap = argparse.ArgumentParser(prog="evalctl.py", description="Blind eval harness for openaudit vs past C4 contests")
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="clone answer key + target, write ground truth")
    f.add_argument("slug")
    f.add_argument("--workdir")
    f.add_argument("--findings-src", help="reuse a local <slug>-findings clone")
    f.add_argument("--target-src", help="reuse a local contest source clone")
    f.add_argument("--skip-target", action="store_true")
    f.set_defaults(func=cmd_fetch)

    p = sub.add_parser("parse", help="normalize out/<slug>/candidates.csv -> produced.jsonl")
    p.add_argument("slug")
    p.add_argument("--workdir")
    p.add_argument("--candidates")
    p.set_defaults(func=cmd_parse)

    s = sub.add_parser("score", help="match produced vs ground truth, write scorecard")
    s.add_argument("slug")
    s.add_argument("--workdir")
    s.add_argument("--threshold", type=float, default=0.34)
    s.add_argument("--judge-floor", type=float, default=0.18)
    s.add_argument("--topk", type=int, default=5)
    s.add_argument("--judge-cmd", help="shell command: stdin JSON pair -> stdout {match,reason}")
    s.add_argument("--overrides", help="JSON {produced_id: {gt_id, reason}} for reviewed matches")
    s.set_defaults(func=cmd_score)

    b = sub.add_parser("blind", help="write/print the blind brief")
    b.add_argument("slug")
    b.add_argument("--workdir")
    b.set_defaults(func=cmd_blind)

    mi = sub.add_parser("misses", help="write missed-root map with nearest produced rows")
    mi.add_argument("slug")
    mi.add_argument("--workdir")
    mi.add_argument("--out")
    mi.add_argument("--floor", type=float, default=0.10,
                    help="cosine floor for 'surfaced-adjacent' (diagnostic, default 0.10)")
    mi.set_defaults(func=cmd_misses)

    fn = sub.add_parser("funnel", help="two-stage surfaced/promoted recovery funnel from a ledger")
    fn.add_argument("slug")
    fn.add_argument("--workdir")
    fn.add_argument("--ledger", required=True,
                    help="CSV: gt_id,severity,surfaced,promoted_raw,promoted,poc,anchor")
    fn.add_argument("--out", help="output dir or .md path (default: workdir)")
    fn.set_defaults(func=cmd_funnel)

    bl = sub.add_parser("baseline", help="pin the current score.json as the regression baseline")
    bl.add_argument("slug")
    bl.add_argument("--workdir")
    bl.add_argument("--out", help="baseline path (default: <workdir>/baseline.json)")
    bl.add_argument("--note", help="what changed since the last baseline")
    bl.set_defaults(func=cmd_baseline)

    rg = sub.add_parser("regress", help="fail on new false positives or a recall drop vs baseline")
    rg.add_argument("slug")
    rg.add_argument("--workdir")
    rg.add_argument("--baseline", help="baseline path (default: <workdir>/baseline.json)")
    rg.add_argument("--max-recall-drop", type=float, default=0.02,
                    help="allowed recall drop as a fraction (default 0.02 = 2pp)")
    rg.set_defaults(func=cmd_regress)

    args = ap.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
