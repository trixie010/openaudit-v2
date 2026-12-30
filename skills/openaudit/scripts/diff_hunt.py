#!/usr/bin/env python3
"""Deterministic diff-hunting preflight for a fork/upstream or release interval.

Given two git refs in one repository, this tool:
  - resolves and records provenance (full SHAs, subjects, divergence)
  - filters the diff to in-scope source files (and excludes obvious noise)
  - maps changed lines to enclosing Solidity functions/modifiers/constructors
  - tags security-relevant change patterns
  - performs a heuristic text-search blast radius for changed function names
  - writes out/{slug}/diff-preflight.md + .json for the audit agent to review

It does NOT decide exploitability and does NOT replace ChainScope/Slither or
Pipeline 8.5-8.8. The blast radius is a grep-level hint; validate it with the KB
dependency map before spending PoC effort.

Example:
  python3 skills/openaudit/scripts/diff_hunt.py --slug myproto \
    --repo ../myproto-fork --base upstream/main --head HEAD \
    --in-scope-file out/myproto/in-scope-files.txt
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

NOISE_RE = re.compile(
    r"(^|/)(?:test|tests|script|scripts|mock|mocks|docs?|examples?|node_modules|vendor|out|cache)/"
    r"|(?:\.t|\.s)\.sol$"
)
RISK_PATTERNS = {
    "ACCESS_CONTROL": re.compile(
        r"(?i)\b(?:onlyOwner|onlyRole|hasRole|msg\.sender|tx\.origin|accessControl|authorize|authorization|unauthorized)\b"
    ),
    "INITIALIZATION_UPGRADE": re.compile(
        r"(?i)\b(?:initialize|initializer|reinitializer|_disableInitializers|constructor|upgradeTo|upgradeToAndCall|setImplementation|implementation)\b"
    ),
    "EXTERNAL_CALL": re.compile(
        r"(?i)(?:\.\s*call\s*\{|\.\s*call\s*\(|delegatecall|staticcall|\.transfer\s*\(|\.send\s*\(|safeTransfer|safeApprove)"
    ),
    "ARITHMETIC_CAST_ROUNDING": re.compile(
        r"(?i)\b(?:unchecked|mulDiv|sqrt|round|rounding|scale|scaling|decimal|cast|int(?:8|16|32|64|128|256)|uint(?:8|16|32|64|128|256)?)\b"
    ),
    "STORAGE_ASSEMBLY": re.compile(
        r"(?i)\b(?:assembly|sstore|sload|storage|mapping|slot|delegatecall)\b"
    ),
    "ORACLE_PRICE_RATE": re.compile(
        r"(?i)\b(?:oracle|price|rate|reserve|ratio|latestAnswer|twap|quote)\b"
    ),
    "SIGNATURE_REPLAY": re.compile(
        r"(?i)\b(?:ecrecover|signature|permit|nonce|EIP712|DOMAIN_SEPARATOR)\b"
    ),
    "TIME_EPOCH_BOUNDARY": re.compile(
        r"(?i)\b(?:block\.timestamp|block\.number|deadline|epoch|period|maturity|expiry|expires)\b"
    ),
    "SELF_DESTRUCT": re.compile(r"(?i)\bselfdestruct\b"),
}
FUNC_RE = re.compile(
    r"^[ \t]*(?:"
    r"function\s+([A-Za-z_]\w*)\s*\("
    r"|(constructor|receive|fallback)\s*\("
    r"|modifier\s+([A-Za-z_]\w*)\s*(?:\(|\{)"
    r")"
)
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class GitError(RuntimeError):
    pass


def run_git(repo, args, check=True, text=True):
    proc = subprocess.run(
        ["git", "-C", str(repo)] + args,
        capture_output=True,
        text=text,
    )
    if check and proc.returncode != 0:
        err = proc.stderr if text else proc.stderr.decode("utf-8", errors="replace")
        raise GitError(f"git {' '.join(args)} failed: {err.strip()}")
    return proc


def git_text(repo, args):
    return run_git(repo, args).stdout


def resolve_ref(repo, ref):
    sha = git_text(repo, ["rev-parse", "--verify", f"{ref}^{{commit}}"]).strip()
    subject = git_text(repo, ["log", "-1", "--format=%s", sha]).strip()
    return {"ref": ref, "sha": sha, "subject": subject}


def load_scope(path):
    if not path:
        return None
    scope = set()
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("./"):
            line = line[2:]
        scope.add(line)
    return scope


def is_in_scope(path, scope):
    if scope is None:
        return True
    if path in scope:
        return True
    # Allow a scope entry that is a directory prefix (defensive for scope files
    # authored with trailing slash or directory semantics).
    return any(path.startswith(entry.rstrip("/") + "/") for entry in scope)


def load_changed_files(repo, base_sha, head_sha, extensions, scope):
    proc = run_git(repo, ["diff", "--name-status", "--find-renames", base_sha, head_sha])
    entries = []
    excluded = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        if status.startswith(("R", "C")) and len(parts) >= 3:
            old_path, path = parts[1], parts[2]
        else:
            old_path = path = parts[1] if len(parts) > 1 else ""
        if not path.endswith(tuple(extensions)):
            continue
        if not is_in_scope(path, scope):
            excluded.append(path)
            continue
        if scope is None and NOISE_RE.search(path):
            excluded.append(path)
            continue
        entries.append({"path": path, "old_path": old_path, "status": status})
    # numstat for additions/deletions
    num = run_git(repo, ["diff", "--numstat", base_sha, head_sha])
    counts = {}
    for line in num.stdout.splitlines():
        bits = line.split("\t")
        if len(bits) >= 3:
            add, delete, path = bits[0], bits[1], bits[-1]
            counts[path] = {
                "additions": int(add) if add.isdigit() else 0,
                "deletions": int(delete) if delete.isdigit() else 0,
            }
    for entry in entries:
        entry.update(counts.get(entry["path"], {"additions": 0, "deletions": 0}))
    return entries, excluded


def git_file(repo, rev, path):
    proc = run_git(repo, ["show", f"{rev}:{path}"], check=False)
    return proc.stdout if proc.returncode == 0 else None


def strip_comment_and_strings_for_braces(lines):
    """Yield each line with // comments, /* */ comments and string literals blanked."""
    in_block = False
    out = []
    for line in lines:
        chars = []
        i = 0
        quote = None
        while i < len(line):
            ch = line[i]
            nxt = line[i + 1] if i + 1 < len(line) else ""
            if in_block:
                if ch == "*" and nxt == "/":
                    in_block = False
                    i += 2
                    continue
                i += 1
                continue
            if quote:
                if ch == "\\":
                    i += 2
                    continue
                if ch == quote:
                    quote = None
                chars.append(" ")
                i += 1
                continue
            if ch == "/" and nxt == "/":
                break
            if ch == "/" and nxt == "*":
                in_block = True
                i += 2
                continue
            if ch in ("'", '"'):
                quote = ch
                chars.append(" ")
                i += 1
                continue
            chars.append(ch)
            i += 1
        out.append("".join(chars))
    return out


def parse_functions(text):
    """Approximate Solidity function/modifier ranges using a brace scanner."""
    if not text:
        return []
    lines = text.splitlines()
    cleaned = strip_comment_and_strings_for_braces(lines)
    funcs = []
    i = 0
    while i < len(lines):
        match = FUNC_RE.match(lines[i])
        if not match:
            i += 1
            continue
        name = match.group(1) or match.group(2) or match.group(3)
        # Find the opening brace or terminating semicolon for this declaration.
        brace_line = None
        brace_col = None
        semi_line = None
        scan = i
        while scan < min(len(lines), i + 20):
            line_c = cleaned[scan]
            start = 0
            if scan == i:
                start = match.end()
            brace = line_c.find("{", start)
            semi = line_c.find(";", start)
            if semi != -1 and (brace == -1 or semi < brace):
                semi_line = scan
                break
            if brace != -1:
                brace_line = scan
                brace_col = brace
                break
            scan += 1
        if brace_line is None:
            end = semi_line if semi_line is not None else i
            sig_lines = lines[i: min(end + 1, i + 8)]
            sig = " ".join(part.strip() for part in sig_lines)
            sig = re.sub(r"\s+", " ", sig).strip()
            if len(sig) > 160:
                sig = sig[:157] + "..."
            funcs.append({"name": name, "start": i + 1, "end": end + 1, "signature": sig})
            i = end + 1
            continue
        depth = 0
        end_line = brace_line
        done = False
        for ln in range(brace_line, len(lines)):
            line_c = cleaned[ln]
            col_start = brace_col if ln == brace_line else 0
            for ch in line_c[col_start:]:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        end_line = ln
                        done = True
                        break
            if done:
                break
        sig_lines = lines[i: min(brace_line + 1, i + 8)]
        sig = " ".join(part.strip() for part in sig_lines)
        sig = re.sub(r"\s+", " ", sig).strip()
        if len(sig) > 160:
            sig = sig[:157] + "..."
        funcs.append({"name": name, "start": i + 1, "end": end_line + 1, "signature": sig})
        i = end_line + 1
    return funcs


def parse_unified_diff(repo, base_sha, head_sha, path):
    proc = run_git(
        repo,
        ["diff", "--unified=0", "--no-color", "--no-ext-diff", base_sha, head_sha, "--", path],
    )
    old_lines = []
    new_lines = []
    old_no = new_no = 0
    for raw in proc.stdout.splitlines():
        match = HUNK_RE.match(raw)
        if match:
            old_no = int(match.group(1))
            new_no = int(match.group(3))
            continue
        if raw.startswith("+++") or raw.startswith("---"):
            continue
        if raw.startswith("+"):
            new_lines.append((new_no, raw[1:]))
            new_no += 1
        elif raw.startswith("-"):
            old_lines.append((old_no, raw[1:]))
            old_no += 1
        elif raw.startswith(" "):
            old_no += 1
            new_no += 1
    return old_lines, new_lines


def funcs_covering(funcs, line_numbers):
    wanted = set(line_numbers)
    return [f for f in funcs if any(f["start"] <= n <= f["end"] for n in wanted)]


def classify_changed_functions(base_funcs, head_funcs, old_lines, new_lines):
    old_hits = funcs_covering(base_funcs, [n for n, _ in old_lines])
    new_hits = funcs_covering(head_funcs, [n for n, _ in new_lines])
    base_by_name = {}
    for f in base_funcs:
        base_by_name.setdefault(f["name"], []).append(f)
    out = []
    matched_base_ids = set()
    for f in new_hits:
        base_candidates = base_by_name.get(f["name"], [])
        sig_clean = f["signature"]
        same_sig = [b for b in base_candidates if b["signature"] == sig_clean]
        match = same_sig[0] if same_sig else (base_candidates[0] if base_candidates else None)
        if match and id(match) not in matched_base_ids:
            matched_base_ids.add(id(match))
        out.append({
            "name": f["name"],
            "signature": f["signature"],
            "change": "modified" if base_candidates else "added",
            "base_range": f"{match['start']}-{match['end']}" if match else "",
            "head_range": f"{f['start']}-{f['end']}",
        })
    for f in old_hits:
        if id(f) in matched_base_ids or any(o["name"] == f["name"] for o in out):
            continue
        out.append({
            "name": f["name"],
            "signature": f["signature"],
            "change": "removed",
            "base_range": f"{f['start']}-{f['end']}",
            "head_range": "",
        })
    return out


def risk_tags(old_lines, new_lines):
    text = "\n".join([line for _, line in old_lines] + [line for _, line in new_lines])
    tags = {}
    for tag, pattern in RISK_PATTERNS.items():
        hits = pattern.findall(text)
        if hits:
            tags[tag] = len(hits)
    return tags


def blast_radius(repo, head_sha, func_names, extensions, scope, max_refs):
    names = sorted({
        name for name in func_names
        if name and name not in ("constructor", "receive", "fallback")
    })
    if not names:
        return {}, []
    # POSIX ERE (used by git grep) has no non-capturing groups.
    pattern = r"\b(" + "|".join(re.escape(n) for n in names) + r")\b"
    proc = run_git(repo, ["grep", "-n", "-I", "-E", "-e", pattern, head_sha], check=False)
    warnings = []
    if proc.returncode not in (0, 1):
        warnings.append(f"git grep failed for blast radius: {proc.stderr.strip()}")
        return {}, warnings
    files = run_git(repo, ["ls-tree", "-r", "--name-only", head_sha]).stdout.splitlines()
    selected_files = [
        path for path in files
        if path.endswith(tuple(extensions)) and is_in_scope(path, scope)
    ]
    allowed = set(selected_files)
    refs = {name: [] for name in names}
    seen = set()
    for line in proc.stdout.splitlines():
        parts = line.split(":", 3)
        if len(parts) < 4:
            continue
        rev, path, lineno, snippet = parts
        if rev != head_sha or path not in allowed:
            continue
        try:
            lineno_i = int(lineno)
        except ValueError:
            continue
        # Exclude the function's own definition line where easy to identify.
        stripped = snippet.strip()
        if re.match(r"^(?:function|constructor|receive|fallback|modifier)\b", stripped):
            continue
        for name in names:
            if re.search(rf"\b{re.escape(name)}\b", snippet):
                key = (path, lineno_i)
                if key in seen:
                    continue
                seen.add(key)
                if len(refs[name]) < max_refs:
                    refs[name].append({
                        "file": path,
                        "line": lineno_i,
                        "text": snippet.strip()[:200],
                    })
    refs = {name: items for name, items in refs.items() if items}
    return refs, warnings


def file_diff_for_md(entry):
    funcs = entry.get("changed_functions") or []
    func_text = ", ".join(
        f"`{f['name']}` ({f['change']}, head {f['head_range'] or '-'})"
        for f in funcs
    ) or "file-level only (no changed function body detected)"
    tags = ", ".join(f"{k} x{v}" for k, v in sorted((entry.get("risk_tags") or {}).items())) or "none"
    return (
        f"| `{entry['path']}` | {entry['status']} | +{entry['additions']}/-{entry['deletions']} | "
        f"{func_text} | {tags} |"
    )


def render_markdown(data):
    lines = [
        f"# Diff-hunting preflight - {data['slug']}",
        "",
        f"Repo: `{data['repo']}`",
        "",
        "## Provenance",
        "",
        "| Side | Ref | Commit | Subject |",
        "|---|---|---|---|",
        f"| {data['base']['label']} | `{data['base']['ref']}` | `{data['base']['sha']}` | {data['base']['subject']} |",
        f"| {data['head']['label']} | `{data['head']['ref']}` | `{data['head']['sha']}` | {data['head']['subject']} |",
        "",
        f"Divergence: {data['divergence']['head_only']} commit(s) only in {data['head']['label']}, "
        f"{data['divergence']['base_only']} commit(s) only in {data['base']['label']}.",
        "",
    ]
    if data["divergence"]["head_only_commits"]:
        lines += ["Commits only in head (first 20):"]
        lines += [f"- {c}" for c in data["divergence"]["head_only_commits"]]
        lines.append("")
    if data["divergence"]["base_only_commits"]:
        lines += ["Commits only in base/upstream (first 20) - check whether the target is missing fixes:"]
        lines += [f"- {c}" for c in data["divergence"]["base_only_commits"]]
        lines.append("")
    lines += [
        "## Changed security surface",
        "",
        f"Selected {len(data['files'])} changed source file(s); "
        f"excluded {len(data['excluded_files'])} non-scope/noise path(s).",
        "",
        "| File | Status | Changed lines | Changed functions/modifiers | Risk tags |",
        "|---|---|---|---|---|",
    ]
    if data["files"]:
        lines += [file_diff_for_md(entry) for entry in data["files"]]
    else:
        lines.append("| _none_ | | | | |")
    lines += ["", "## Blast radius (grep-level hint)", ""]
    if data["blast_radius"]:
        lines.append("Validate callers/callees against the ChainScope/Slither KB before ranking.")
        lines.append("")
        for name, refs in sorted(data["blast_radius"].items()):
            lines.append(f"### `{name}`")
            for ref in refs:
                lines.append(f"- `{ref['file']}:{ref['line']}` - {ref['text']}")
            lines.append("")
    else:
        lines += ["No named changed functions found, or no references outside definitions were detected.", ""]
    lines += [
        "## Triage prompts",
        "",
        "- For each changed function, ask what invariant changed and which caller/entrypoint reaches it.",
        "- Compare base vs head behavior: is this a partial backport, missing upstream fix, fork-only feature, or parity gap?",
        "- Check proxy/upgrade/storage-layout impact when initialization or storage tags appear.",
        "- Route any candidate through the existing referee, dismissal-lint, PoC, and review-gate steps.",
        "- Run the duplicate/known-issue check at CONFIRM/REPORT time; do not treat an empty corpus match as proof of novelty.",
        "",
    ]
    if data["warnings"]:
        lines += ["## Warnings", ""]
        lines += [f"- {warning}" for warning in data["warnings"]]
        lines.append("")
    return "\n".join(lines)


def build_preflight(args):
    repo = args.repo
    top = Path(git_text(repo, ["rev-parse", "--show-toplevel"]).strip())
    base = resolve_ref(top, args.base)
    head = resolve_ref(top, args.head)
    extensions = tuple(
        ext if ext.startswith(".") else "." + ext
        for ext in (part.strip() for part in args.extensions.split(","))
        if ext
    )
    if not extensions:
        raise GitError("no source extensions configured")
    scope = load_scope(args.in_scope_file)
    files, excluded = load_changed_files(top, base["sha"], head["sha"], extensions, scope)
    warnings = []
    if scope is not None and not files:
        warnings.append("scope filter matched no changed source files")
    changed_function_names = []
    blast = {}
    for entry in files:
        path = entry["path"]
        old_text = git_file(top, base["sha"], entry["old_path"])
        new_text = git_file(top, head["sha"], path)
        old_funcs = parse_functions(old_text)
        new_funcs = parse_functions(new_text)
        old_lines, new_lines = parse_unified_diff(top, base["sha"], head["sha"], path)
        changed_funcs = classify_changed_functions(old_funcs, new_funcs, old_lines, new_lines)
        entry["changed_functions"] = changed_funcs
        entry["risk_tags"] = risk_tags(old_lines, new_lines)
        entry["changed_line_count"] = len(old_lines) + len(new_lines)
        entry["changed_lines"] = {
            "removed": [{"line": n, "text": text.strip()[:200]} for n, text in old_lines[:80]],
            "added": [{"line": n, "text": text.strip()[:200]} for n, text in new_lines[:80]],
        }
        entry["functions"] = new_funcs
        changed_function_names.extend(f["name"] for f in changed_funcs)
    if args.blast_radius and changed_function_names:
        blast, br_warnings = blast_radius(
            top, head["sha"], changed_function_names, extensions, scope, args.max_refs,
        )
        warnings.extend(br_warnings)
    ahead = git_text(top, ["rev-list", "--count", f"{base['sha']}..{head['sha']}"]).strip()
    behind = git_text(top, ["rev-list", "--count", f"{head['sha']}..{base['sha']}"]).strip()
    ahead_commits = git_text(
        top, ["log", "--oneline", "--no-merges", "-20", f"{base['sha']}..{head['sha']}"]
    ).splitlines()
    behind_commits = git_text(
        top, ["log", "--oneline", "--no-merges", "-20", f"{head['sha']}..{base['sha']}"]
    ).splitlines()
    data = {
        "slug": args.slug,
        "repo": str(top),
        "base": {**base, "label": args.base_label},
        "head": {**head, "label": args.head_label},
        "divergence": {
            "head_only": int(ahead or 0),
            "base_only": int(behind or 0),
            "head_only_commits": ahead_commits,
            "base_only_commits": behind_commits,
        },
        "extensions": list(extensions),
        "scope_file": str(args.in_scope_file) if args.in_scope_file else "",
        "files": files,
        "excluded_files": excluded,
        "blast_radius": blast,
        "warnings": warnings,
    }
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--repo", required=True, help="path to git repository containing both refs")
    parser.add_argument("--base", required=True, help="upstream/base ref or commit")
    parser.add_argument("--head", default="HEAD", help="target/fork ref or commit (default: HEAD)")
    parser.add_argument("--base-label", default="upstream")
    parser.add_argument("--head-label", default="target")
    parser.add_argument("--in-scope-file", help="scope authority file (one repo-relative path per line)")
    parser.add_argument("--extensions", default=".sol", help="comma-separated source extensions")
    parser.add_argument("--out", help="markdown output path (default: out/<slug>/diff-preflight.md)")
    parser.add_argument("--json", dest="json_path", help="JSON output path (default: alongside markdown)")
    parser.add_argument("--max-refs", type=int, default=15, help="max blast-radius references per function")
    parser.add_argument("--no-blast-radius", dest="blast_radius", action="store_false")
    args = parser.parse_args(argv)
    try:
        data = build_preflight(args)
    except (GitError, OSError) as exc:
        print(f"[diff-hunt] {exc}", file=sys.stderr)
        return 2
    md_path = Path(args.out) if args.out else Path("out") / args.slug / "diff-preflight.md"
    json_path = Path(args.json_path) if args.json_path else md_path.with_suffix(".json")
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(render_markdown(data), encoding="utf-8")
    json_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    total_funcs = sum(len(f.get("changed_functions") or []) for f in data["files"])
    print(
        f"[diff-hunt] {args.slug}: {len(data['files'])} changed source file(s), "
        f"{total_funcs} changed function(s), {len(data['blast_radius'])} blast-radius symbol(s)"
    )
    print(f"  -> {md_path}")
    print(f"  -> {json_path}")
    for warning in data["warnings"]:
        print(f"  ! {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
