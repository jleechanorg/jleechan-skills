#!/usr/bin/env python3
"""Build a timeline HTML from a JSON spec and print the matching text Gantt.

Usage: build.py spec.json [out.html] [--branch B] [--pr N] [--no-publish]
Spec: {title, snapshot, subtitle, branch, pr, bead, bead_db, done:[str], span,
  phases:[{title, rows:[{id, name, owner, bead, detail, start, lo, hi, label}]}],
  flow:[[group...] | "‖" | str]}
Minutes throughout. Forecast rows: lo = 100% target (absolute fastest realistic), hi = max = 1.5 x lo
(target + 50% flex). hi=null means unknown (grey). Color is chosen from hi.
Without out.html the path is <scratch root>/timeline/<branch>-pr<N>.html, stable across
rebuilds. --publish secret-scans the HTML, creates or edits one secret gist
(id kept in <html>.gist), prints the direct preview URL, and creates or updates
one bead (id kept in <html>.bead).
"""
import argparse
import hashlib
import html
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "template.html"
LEGACY_TIMELINE_DIR = Path("/tmp/timeline")
COLS = 60
SECRET_RE = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{20,}|sk-[A-Za-z0-9_-]{20,}|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{35}|xox[abposr]-[A-Za-z0-9-]{10,}|hooks\.slack\.com/services/"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}"
    r"|AQ\.[A-Za-z0-9_-]{30,}")


def color(hi):
    if hi is None:
        return "grey", "unk"
    return ("green", "green") if hi < 10 else ("yellow", "yellow") if hi <= 30 else ("red", "red")


def round_half_up(x):
    return int(math.floor(x + 0.5))


def fmt_num(v):
    return str(round_half_up(float(v)))


def fmt_est(r):
    if r.get("label"):
        return r["label"]
    lo, hi = r["lo"], r.get("hi")
    if r.get("unknown"):
        return "unknown"
    if r.get("forecast_rule") and hi is not None and hi > lo:
        lo_r, hi_r = round_half_up(lo), max(round_half_up(lo), round_half_up(hi))
        return f"{lo_r}m target + {hi_r - lo_r}m flex ({hi_r}m max)"
    if hi is None:
        return f"{lo}m+"
    return f"{lo}m" if hi == lo else f"{lo}–{hi}m"


def axis_ticks(span):
    step = max(10, int(math.ceil(span / 100.0)) * 10)
    ticks = list(range(0, span, step))
    if len(ticks) > 1 and (span - ticks[-1]) * COLS / span < len(str(ticks[-1])) + 1:
        ticks.pop()
    return ticks + [span]


def finish_text(snapshot, mins):
    m = re.match(r"(\d{4}-\d\d-\d\d)[ T~]+(\d\d:\d\d)\s*(\S*)", snapshot or "")
    if not m:
        return None
    t = datetime.strptime(f"{m[1]} {m[2]}", "%Y-%m-%d %H:%M") + timedelta(minutes=mins)
    return t.strftime("%H:%M ") + m[3]


def _scratch_root() -> Path:
    env_root = os.environ.get("DISKM_SCRATCH")
    if not env_root:
        try:
            env_root = subprocess.run(["diskm", "volume", "path", "scratch"], capture_output=True,
                                      text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            env_root = ""
    if env_root and os.path.isdir(env_root) and os.access(env_root, os.W_OK):
        return Path(env_root)
    return Path("/tmp")


def out_file(spec, out_path):
    if out_path:
        return Path(out_path)
    if not spec.get("branch"):
        sys.exit("build.py: give out.html, or branch (and pr) in the spec or flags")
    stem = re.sub(r"[^A-Za-z0-9._-]", "-", spec["branch"])
    stem += re.sub(r"[^A-Za-z0-9._-]", "-", f"-pr{spec['pr']}") if spec.get("pr") else ""
    return _scratch_root() / "timeline" / f"{stem}.html"


def run(cmd, cwd=None, stdin=None):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=cwd, input=stdin)
    if r.returncode:
        raise RuntimeError(f"{' '.join(cmd[:3])}: {r.stderr.strip()[-300:]}")
    return r.stdout.strip()


def _migrate_legacy_sidecars(dest: Path, suffixes: tuple[str, ...]) -> None:
    """Copy legacy /tmp/timeline sidecars to the scratch-root dest when missing there."""
    legacy_dir = LEGACY_TIMELINE_DIR
    if dest.parent.resolve() == legacy_dir.resolve() or not legacy_dir.is_dir():
        return
    for suffix in suffixes:
        target = Path(f"{dest}{suffix}")
        legacy = legacy_dir / f"{dest.name}{suffix}"
        if target.exists() or target.is_symlink() or not legacy.is_file() or legacy.is_symlink():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(legacy.read_text())


def _preserve_legacy_publication_sidecars(dest: Path) -> None:
    """Migrate .gist and .bead from legacy /tmp/timeline unless a different owner claimed it."""
    legacy_owner = LEGACY_TIMELINE_DIR / f"{dest.name}.owner"
    dest_owner = Path(f"{dest}.owner")
    if legacy_owner.is_symlink():
        return
    if legacy_owner.is_file() and dest_owner.is_file():
        if legacy_owner.read_text().strip() != dest_owner.read_text().strip():
            return
    _migrate_legacy_sidecars(dest, (".gist", ".bead"))


def claim_path(spec, dest):
    """Record which repo/branch/PR owns a stable path; refuse to share it with another."""
    try:
        try:
            repo = re.sub(r"//[^/@]*@", "//", run(["git", "remote", "get-url", "origin"]))
        except RuntimeError:
            repo = run(["git", "rev-parse", "--show-toplevel"])
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        sys.exit("build.py: run from inside a git repo, or pass an explicit out.html")
    me = json.dumps({"repo": repo, "branch": spec["branch"], "pr": str(spec.get("pr", ""))})
    side = Path(f"{dest}.owner")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(side, "x") as fh:
            fh.write(me + "\n")
        return
    except FileExistsError:
        pass
    prev = side.read_text().strip()
    if prev != me:
        sys.exit(f"build.py: {dest} is owned by {prev}, not {me}; pass an explicit out.html "
                 "(or delete the .owner file if this path is yours) to avoid overwriting its gist")


def publish_gist(spec, path):
    text = path.read_text()
    hit = SECRET_RE.search(text)
    if hit:
        sys.exit(f"build.py: refusing to publish, secret-like token at offset {hit.start()}")
    side = Path(f"{path}.gist")
    gid = side.read_text().strip() if side.exists() else ""
    files = {path.name: {"content": text}}
    if gid:
        try:
            run(["gh", "api", "-X", "PATCH", f"gists/{gid}", "--input", "-"],
                stdin=json.dumps({"files": files}))
        except RuntimeError as err:
            if "HTTP 404" not in str(err):
                raise RuntimeError(f"gist {gid} edit failed, not republishing stale links: {err}")
            print(f"build.py: gist {gid} is gone ({err}); creating a new gist", file=sys.stderr)
            gid = ""
    if not gid:
        gid = json.loads(run(["gh", "api", "-X", "POST", "gists", "--input", "-"], stdin=json.dumps(
            {"description": f"timeline: {spec['title']}", "public": False, "files": files})))["id"]
        side.write_text(gid + "\n")
    owner = run(["gh", "api", f"gists/{gid}", "--jq", ".owner.login"])
    return f"https://gist.github.com/{owner}/{gid}", f"https://gistpreview.github.io/?{gid}/{urllib.parse.quote(path.name)}"


def publish_bead(spec, path, gist_url, preview):
    db = spec.get("bead_db")
    if not db:
        db = json.loads(run(["br", "info", "--json"]))["database_path"]
        top = run(["git", "rev-parse", "--show-toplevel"])
        # A linked worktree shares its main checkout's .beads via the common git dir.
        common = run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"])
        roots = {Path(top).resolve(), Path(common).resolve().parent}
        if not roots & set(Path(db).resolve().parents):
            raise RuntimeError(f"bead db {db} is outside this worktree; set spec bead_db")
    side = Path(f"{path}.bead")
    saved = side.read_text().split() if side.exists() else []
    bid = saved[0] if saved else spec.get("bead", "")
    if not bid:
        bid = json.loads(run(["br", "--db", db, "create", f"Timeline: {spec['title']}",
                              "--type", "task", "--priority", "3", "--json", "--description",
                              f"Provenance: /timeline for {path.name}; tracks the live timeline."]))
        bid = bid[0]["id"] if isinstance(bid, list) else bid["id"]
        side.write_text(bid + "\n")
    notes = f"Timeline gist: {gist_url}\nPreview: {preview}\nHTML: {path}"
    digest = hashlib.sha256(notes.encode()).hexdigest()
    if saved[1:] != [digest]:
        run(["br", "--db", db, "update", bid, "--append-notes", notes])
    side.write_text(f"{bid}\n{digest}\n")
    return bid


TRACK_PX = 730  # ~1100px body - 64px margins - 300px label column


def fits_in_bar(r, span):
    """True when the solid bar is wide enough for its estimate label (11px semibold ~6.6px/char + padding)."""
    if not r.get("forecast_rule"):
        return r["lo"] / span >= 0.12
    need = len(fmt_est(r)) * 6.6 + 14
    return r["lo"] / span * TRACK_PX >= need


def print_summary(rows, lo_end):
    """Per-row 100% target / +50% flex / max table plus critical-path totals (forecast mode)."""
    cells = []
    for _, r in rows:
        name = f"{r.get('id', '')} {r['name']}".strip()
        if r["unknown"]:
            vals = ("unknown", "–", "unknown")
        elif r["hi"] is None:
            vals = (f"{fmt_num(r['lo'])}m", "unknown", "unknown")
        else:
            lo_r = round_half_up(r["lo"])
            hi_r = max(lo_r, round_half_up(r["hi"]))
            vals = (f"{lo_r}m", f"{hi_r - lo_r}m", f"{hi_r}m")
            if (r.get("forecast_rule") and abs(r["hi"] - 1.5 * r["lo"]) > 1e-6
                    and abs(r["hi"] - round_half_up(1.5 * r["lo"])) > 1e-6):
                print(f"build.py: row {name} max {fmt_num(r['hi'])}m is not 1.5 x its 100% target "
                      f"{fmt_num(r['lo'])}m; set hi = 1.5 x lo unless this is a recorded external bound",
                      file=sys.stderr)
        cells.append((name, str(r.get("owner", "")), *vals))
    heads = ("row", "owner", "100% target", "+50% flex", "max")
    widths = [max(len(h), *(len(c[i]) for c in cells)) for i, h in enumerate(heads)]
    line = lambda c: " | ".join(v.ljust(w) for v, w in zip(c, widths)).rstrip()
    print("\nCritical-path / summary table (100% target = absolute fastest realistic; flex = 50% of target)")
    print(line(heads))
    print("-+-".join("-" * w for w in widths))
    for c in cells:
        print(line(c))
    eta = round_half_up(1.5 * lo_end)
    print(f"Critical-path 100% target: {fmt_num(lo_end)} min (latest target end across rows, "
          "scheduled from true dependencies)")
    print(f"Flex-capped ETA: {fmt_num(eta)} min = 1.5 x critical-path target "
          f"(+{fmt_num(eta - lo_end)} min flex)")


def main(spec_path, out_path=None, branch=None, pr=None, publish=False):
    spec = json.loads(Path(spec_path).read_text())
    if branch:
        spec["branch"] = branch
    if pr:
        spec["pr"] = pr
    retrospective = spec.get("mode", "forecast") == "retrospective"
    if retrospective and not all(spec.get(k) for k in ("window_start", "window_end")):
        raise ValueError("retrospective requires window_start and window_end")
    dest = out_file(spec, out_path)
    for suffix in ("", ".owner", ".gist", ".bead"):
        if Path(f"{dest}{suffix}").is_symlink():
            sys.exit(f"build.py: {dest}{suffix} is a symlink; refusing to write through it")
    if not out_path:
        _migrate_legacy_sidecars(dest, (".owner",))
        claim_path(spec, dest)
        _preserve_legacy_publication_sidecars(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    rows = [(p["title"], r) for p in spec["phases"] for r in p["rows"]]
    for _, r in rows:
        # lo: null = duration unknown; draw a short grey stub, exclude from totals.
        r["unknown"] = r["lo"] is None
        if r["unknown"]:
            r["lo"], r["hi"] = 10, None
        r.setdefault("hi", r["lo"])
        r.setdefault("kind", "observed" if retrospective else "forecast")
        r["forecast_rule"] = not retrospective and r["kind"] == "forecast"
        if r["kind"] not in ("observed", "forecast"):
            raise ValueError("row kind must be observed or forecast")
        if r["kind"] == "observed" and not r["unknown"] and r["hi"] != r["lo"]:
            raise ValueError("observed intervals require equal lo and hi; use detail for uncertainty")
    known = [r for _, r in rows if not r["unknown"]] or [r for _, r in rows]
    lo_end = max(r["start"] + r["lo"] for r in known)
    hi_end = max(r["start"] + (r["hi"] if r["hi"] is not None else r["lo"]) for r in known)
    span_end = hi_end if retrospective else max(hi_end, round_half_up(1.5 * lo_end))
    span = spec.get("span") or max(10, int(math.ceil(span_end / 10.0) * 10))
    for _, r in rows:
        if r["unknown"]:
            r["lo"] = max(1, min(r["lo"], span - r["start"]))
    if retrospective:
        head = f"Observed window {spec['window_start']} → {spec['window_end']} · wall-clock intervals, not summed effort"
    else:
        eta = round_half_up(1.5 * lo_end)
        est = (f"≈ {fmt_num(lo_end)} min 100% target + {fmt_num(eta - lo_end)} min flex"
               f" ({fmt_num(eta)} min flex-capped ETA)")
        f_lo, f_hi = finish_text(spec.get("snapshot"), lo_end), finish_text(spec.get("snapshot"), eta)
        finish = f" → finish ~{f_lo}, flex-capped ~{f_hi}" if f_lo else ""
        head = f"Snapshot {spec.get('snapshot', '')} · estimate {est}{finish}"
    ticks_at = axis_ticks(span)

    css = re.search(r"<style>(.*?)</style>", TEMPLATE.read_text(), re.S)[1]
    css = re.sub(r"calc\(100%/\d+\)", f"calc(100%/{span / (ticks_at[1] - ticks_at[0])})", css)
    css += "\n.ticks{display:block;position:relative;height:20px}.ticks span{position:absolute;transform:translateX(-50%)}.ticks span:first-child{transform:none}.ticks span:last-child{transform:translateX(-100%)}"
    e = html.escape
    pct = lambda v: f"{100.0 * v / span:.2f}%"
    out = [f'<!doctype html><html><head><meta charset="utf-8"><title>{e(spec["title"])}</title>',
           f"<style>{css}</style></head><body>", f"<h1>{e(spec['title'])}</h1>",
           f'<div class="sub">{e(head)}' + (f" · {e(spec['subtitle'])}" if spec.get("subtitle") else "") + "</div>"]
    if spec.get("baseline"):
        out.append(f'<div class="sub">Baseline: {e(str(spec["baseline"]))}</div>')
    if spec.get("done"):
        items = "".join(f"<div>✓ {e(d)}</div>" for d in spec["done"])
        out.append(f'<div class="status"><div class="card"><b>Done</b>{items}</div></div>')
    out.append('<div class="gantt">')
    last = None
    for ph, r in rows:
        if ph != last:
            out.append(f'<div class="phase">{e(ph)}</div>')
            last = ph
        _, var = color(r["hi"])
        if not r.get("owner"):
            print(f"build.py: row {r.get('id', r['name'])} has no owner", file=sys.stderr)
        meta = " · ".join(str(r[k]) for k in ("owner", "bead", "detail") if r.get(k))
        if retrospective:
            meta = f"{r['kind']} · {fmt_est(r)}" + (f" · {meta}" if meta else "")
        elif not fits_in_bar(r, span):
            meta = f"{fmt_est(r)}" + (f" · {meta}" if meta else "")
        det = f"<small>{e(meta)}</small>" if meta else ""
        bar_label = fmt_est(r) if fits_in_bar(r, span) else ""
        out.append(f'<div class="lbl">{e(str(r.get("id", "")))} · {e(r["name"])}{det}</div>')
        bar = (f'<div class="bar" style="left:{pct(r["start"])};width:{pct(r["lo"])};'
               f'background:var(--{var})">{e(bar_label)}</div>')
        if r["hi"] is not None and r["hi"] > r["lo"]:
            bar += (f'<div class="ext" style="left:{pct(r["start"] + r["lo"])};'
                    f'width:{pct(r["hi"] - r["lo"])};background:var(--{var})"></div>')
        out.append(f'<div class="track">{bar}</div>')
    out.append("</div>")
    ticks = "".join(f'<span style="left:{pct(t)}">{t}{" min" if t == span else ""}</span>' for t in ticks_at)
    out.append(f'<div class="axis"><div></div><div class="ticks">{ticks}</div></div>')
    sw = lambda v, t: f'<span><span class="sw" style="background:var(--{v})"></span>{t}</span>'
    legend = ("observed solid = wall interval; forecast solid = low, faded = up to high; color = duration/high"
              if retrospective else
              "color = max (target + flex) · solid = 100% target (absolute fastest realistic), faded = +50% flex tail")
    origin = "window start" if retrospective else "snapshot time"
    out.append('<div class="legend">' + sw("green", "&lt; 10 min") + sw("yellow", "10–30 min")
               + sw("red", "30+ min") + sw("unk", "unknown")
               + f"<span>{legend}</span><span>0 = {origin}</span></div>")
    if spec.get("flow"):
        out.append('<div class="flow">')
        for g in spec["flow"]:
            if isinstance(g, list):
                out.append('<div class="par">' + "".join(f'<div class="node">{e(n)}</div>' for n in g) + "</div>")
            elif g in ("→", "‖"):
                out.append(f'<span class="arr">{g}</span>')
            else:
                out.append(f'<div class="node">{e(g)}</div>')
        out.append("</div>")
    out.append("</body></html>")
    dest.write_text("\n".join(out))

    # Text Gantt (same rows, axis, totals)
    w = max(len(f"{r.get('id', '')} {r['name']}") for _, r in rows)
    cell = lambda v: int(round(v * COLS / span))
    print(f"{spec['title']}\n{head}\n")
    last = None
    for ph, r in rows:
        if ph != last:
            print(f"-- {ph}")
            last = ph
        a, b = cell(r["start"]), cell(r["start"] + r["lo"])
        c = cell(r["start"] + r["hi"]) if r["hi"] is not None else b
        b = max(b, a + 1)
        bar = " " * a + "█" * (b - a) + "░" * max(0, c - b)
        word = color(r["hi"])[0]
        who = " ".join(str(r[k]) for k in ("owner", "bead") if r.get(k))
        print(f"{(str(r.get('id', '')) + ' ' + r['name']).ljust(w)} |{bar.ljust(COLS)}| "
              + (f"{r['kind']} " if retrospective else "") + f"{fmt_est(r)} {word}" + (f" [{who}]" if who else ""))
    axis = [" "] * (COLS + 8)
    for t in ticks_at:
        s = str(t)
        for i, ch in enumerate(s):
            axis[min(cell(t) + i, len(axis) - 1)] = ch
    print(" " * w + " |" + "".join(axis).rstrip() + " min")
    print(("█ observed wall interval / forecast low  ░ forecast low→high" if retrospective else "█ 100% target  ░ +50% flex")
          + (" | green <10m, yellow 10–30m, red 30+m (by high), grey unknown" if retrospective
             else " | green <10m, yellow 10–30m, red 30+m (by max), grey unknown"))
    if not retrospective:
        print_summary(rows, lo_end)
    print()
    if not publish:
        print(f"HTML (local): {dest}")
    else:
        t0 = time.time()
        try:
            gist_url, preview = publish_gist(spec, dest)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
            print(f"build.py: publish failed, timeline still drawn: {err}", file=sys.stderr)
            print(f"HTML (local): {dest}")
            return
        print(f"Timeline: {preview}")
        print(f"Gist: {gist_url}\nHTML (local): {dest}")
        t1 = time.time()
        try:
            bid = publish_bead(spec, dest, gist_url, preview)
            print(f"Bead: {bid}  (gist {t1 - t0:.1f}s, bead {time.time() - t1:.1f}s)")
        except (RuntimeError, OSError, KeyError, ValueError, subprocess.TimeoutExpired) as err:
            print(f"build.py: bead step failed, timeline still drawn: {err}", file=sys.stderr)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("spec")
    ap.add_argument("out", nargs="?")
    ap.add_argument("--branch")
    ap.add_argument("--pr")
    ap.add_argument("--publish", action="store_true", help="default; kept for compatibility")
    ap.add_argument("--no-publish", action="store_true", help="local HTML only, no gist or bead")
    a = ap.parse_args()
    main(a.spec, a.out, a.branch, a.pr, not a.no_publish)
