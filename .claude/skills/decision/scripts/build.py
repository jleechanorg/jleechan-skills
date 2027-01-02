#!/usr/bin/env python3
"""Generate consistent, self-contained HTML decision sheets from a JSON spec.

Zero external dependencies. Refuses to overwrite existing files (appends -v2,
-v3, ... automatically) and fails non-zero if any required DOM ID, theme
default, or JS syntax check fails.

Usage:
    python3 build.py spec.json [--out /path/to/decisions-YYYY-MM-DD-HHMM.html]
"""
from __future__ import annotations

import argparse
from datetime import datetime
import html
import json
from pathlib import Path
import shutil
import subprocess
import sys

REQUIRED_IDS = (
    "themeBtn",
    "saveBack",
    "copyMd",
    "status",
    "moreBtn",
    "moreMenu",
    "diskBtn",
    "dlJson",
    "resetBtn",
    "toast",
)

STYLE = """  :root[data-theme="dark"] {
    --bg: #0d1117; --card: #161b22; --input: #010409; --line: #30363d;
    --ink: #f0f6fc; --muted: #a5b0bd; --accent: #e5be6e; --accent-bg: rgba(229,190,110,.14);
    --badge-bg: #21262d; --green: #3fb950; --yellow: #d29922; --red: #f85149; --code-bg: #010409;
  }
  :root[data-theme="light"] {
    --bg: #f7f5f0; --card: #ffffff; --input: #faf9f6; --line: #d1d9e0;
    --ink: #1f2328; --muted: #4d5661; --accent: #8a5a10; --accent-bg: rgba(138,90,16,.10);
    --badge-bg: #eaeef2; --green: #1a7f37; --yellow: #9a6700; --red: #cf222e; --code-bg: #f6f8fa;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: var(--bg); color: var(--ink); padding: 14px 14px 86px; max-width: 840px; margin-inline: auto; }
  header { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; border-bottom: 1px solid var(--line); padding-bottom: 10px; margin-bottom: 14px; }
  h1 { margin: 0 0 3px; font-size: 19px; line-height: 1.25; }
  .sub { color: var(--muted); font-size: 13.5px; }
  .btn { min-height: 40px; padding: 6px 12px; border-radius: 8px; border: 1px solid var(--line); background: var(--card); color: var(--ink); font-size: 14px; cursor: pointer; white-space: nowrap; }
  .btn.primary { background: var(--accent); color: #0d1117; border-color: var(--accent); font-weight: 600; flex: 1 1 auto; }
  .summary { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 11px 13px; margin-bottom: 14px; font-size: 13.5px; color: var(--muted); }
  .summary strong { color: var(--ink); }
  .summary div + div { margin-top: 6px; }
  section.q { background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 14px; margin-bottom: 12px; }
  section.q h2 { margin: 0 0 6px; font-size: 16.5px; line-height: 1.35; }
  .badges { display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 8px; }
  .meta { font-size: 12px; color: var(--muted); background: var(--badge-bg); padding: 2px 7px; border-radius: 6px; border: 1px solid var(--line); }
  .meta.ok { color: var(--green); border-color: var(--green); }
  .meta.warn { color: var(--yellow); border-color: var(--yellow); }
  .meta.bad { color: var(--red); border-color: var(--red); }
  .tldr { margin: 5px 0 8px; font-size: 15px; }
  .context { margin: 4px 0 9px; font-size: 14px; color: var(--muted); line-height: 1.5; }
  .context p { margin: 4px 0; }
  .diff { background: var(--code-bg); border: 1px solid var(--line); border-radius: 8px; padding: 8px 11px; font-size: 13.5px; margin: 7px 0 9px; }
  .diff div + div { margin-top: 4px; }
  .q-media { margin: 8px 0; }
  .q-media img, .q-media video { display: block; max-width: 100%; border-radius: 8px; border: 1px solid var(--line); }
  .q-media figcaption { font-size: 12.5px; color: var(--muted); margin: 4px 0 6px; }
  .opts { display: flex; flex-direction: column; gap: 7px; margin: 8px 0; }
  label.opt { display: flex; align-items: flex-start; gap: 9px; min-height: 44px; padding: 9px 11px; border: 1px solid var(--line); border-radius: 8px; cursor: pointer; background: var(--input); font-size: 14.5px; }
  label.opt.checked { border-color: var(--accent); background: var(--accent-bg); }
  label.opt input { margin-top: 3px; transform: scale(1.15); flex-shrink: 0; }
  .note-box { margin-top: 7px; border: 1px dashed var(--line); border-radius: 8px; padding: 6px; background: var(--input); }
  .note-box.drag { border-color: var(--accent); background: var(--accent-bg); }
  textarea { width: 100%; min-height: 48px; padding: 7px 8px; border-radius: 6px; border: 1px solid var(--line); background: var(--card); color: var(--ink); font: 16px/1.35 inherit; resize: vertical; }
  .attach-row { display: flex; align-items: center; gap: 8px; margin-top: 4px; font-size: 12px; color: var(--muted); }
  .attach-btn { min-height: 30px; padding: 2px 8px; border-radius: 6px; border: 1px solid var(--line); background: var(--card); color: var(--ink); font-size: 12px; cursor: pointer; }
  .media-list { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 5px; }
  .media-item { position: relative; border: 1px solid var(--line); border-radius: 6px; overflow: hidden; max-width: 160px; background: var(--card); }
  .media-item img, .media-item video { display: block; max-width: 160px; max-height: 110px; }
  .media-item button { position: absolute; top: 2px; right: 2px; background: rgba(13,17,23,.85); color: #fff; border: 0; border-radius: 50%; width: 22px; height: 22px; cursor: pointer; }
  details.pr-summary { margin-top: 8px; font-size: 13.5px; color: var(--muted); border-top: 1px solid var(--line); padding-top: 6px; }
  details.pr-summary summary { cursor: pointer; color: var(--accent); min-height: 32px; display: flex; align-items: center; font-weight: 500; }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12.5px; background: var(--badge-bg); padding: 1px 4px; border-radius: 4px; }
  a { color: var(--accent); }
  .bar { position: fixed; left: 0; right: 0; bottom: 0; background: var(--card); border-top: 1px solid var(--line); padding: 8px 12px calc(8px + env(safe-area-inset-bottom)); z-index: 30; }
  .bar-inner { max-width: 840px; margin: 0 auto; display: flex; align-items: center; gap: 8px; flex-wrap: nowrap; }
  .bar .status-dot { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 120px; display: none; }
  @media (min-width: 560px) { .bar .status-dot { display: inline; } }
  .more-wrap { position: relative; }
  .more-menu { position: absolute; right: 0; bottom: 48px; background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 6px; display: none; flex-direction: column; gap: 4px; min-width: 210px; box-shadow: 0 8px 24px rgba(13,17,23,.4); }
  .more-menu.open { display: flex; }
  .more-menu button { width: 100%; text-align: left; }
  #toast { position: fixed; left: 50%; bottom: calc(64px + env(safe-area-inset-bottom)); transform: translateX(-50%); background: var(--badge-bg); color: var(--ink); border: 1px solid var(--line); padding: 6px 12px; border-radius: 999px; font-size: 13px; display: none; z-index: 40; max-width: 92vw; text-align: center; }"""

BOTTOM_BAR = """<div id="toast"></div>

<div class="bar">
  <div class="bar-inner">
    <button id="saveBack" class="btn primary" type="button">Save &amp; Send Back</button>
    <button id="copyMd" class="btn" type="button">Copy</button>
    <span id="status" class="status-dot">Ready</span>
    <div class="more-wrap">
      <button id="moreBtn" class="btn" type="button" aria-expanded="false">More ▾</button>
      <div id="moreMenu" class="more-menu" role="menu">
        <button id="diskBtn" class="btn" type="button">Auto-save to Disk File…</button>
        <button id="dlJson" class="btn" type="button">Download JSON</button>
        <button id="resetBtn" class="btn" type="button">Reset answers</button>
      </div>
    </div>
  </div>
</div>"""

SCRIPT_TEMPLATE = """const SHEET = __SHEET_JSON__;
const KEY = "decision_answers_" + SHEET;
const THEME_KEY = "decision_theme_v1";
const root = document.documentElement;
const statusEl = document.getElementById("status");
const toastEl = document.getElementById("toast");
const moreBtn = document.getElementById("moreBtn");
const moreMenu = document.getElementById("moreMenu");
const mediaStore = {};
let diskHandle = null, toastTimer = null;

function toast(msg) {
  toastEl.textContent = msg; toastEl.style.display = "block";
  statusEl.textContent = msg;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { toastEl.style.display = "none"; }, 2600);
}
const setTheme = t => {
  root.dataset.theme = t;
  try { localStorage.setItem(THEME_KEY, t); } catch (e) {}
  document.getElementById("themeBtn").textContent = t === "dark" ? "Light" : "Dark";
};
setTheme((() => { try { return localStorage.getItem(THEME_KEY) || "dark"; } catch (e) { return "dark"; } })());
document.getElementById("themeBtn").onclick = () => setTheme(root.dataset.theme === "dark" ? "light" : "dark");
moreBtn.onclick = e => { e.stopPropagation(); const open = moreMenu.classList.toggle("open"); moreBtn.setAttribute("aria-expanded", String(open)); };
document.addEventListener("click", () => { moreMenu.classList.remove("open"); moreBtn.setAttribute("aria-expanded", "false"); });
moreMenu.onclick = e => e.stopPropagation();

function collect(includeMediaData = true) {
  const answers = {};
  document.querySelectorAll("section.q").forEach(sec => {
    const qid = sec.dataset.qid;
    const picked = sec.querySelector('input[type="radio"]:checked');
    const tas = Array.from(sec.querySelectorAll("textarea[data-custom]"));
    const notes = {};
    tas.forEach(t => { if (t.value) notes[t.dataset.custom] = t.value; });
    const note = tas.map(t => t.value.trim()).filter(Boolean).join(" | ");
    const items = [];
    sec.querySelectorAll(".note-box[data-drop]").forEach(box => {
      const boxKey = box.dataset.drop;
      (mediaStore[boxKey] || []).forEach(m => items.push(includeMediaData
        ? { box: boxKey, name: m.name, type: m.type, isVideo: m.isVideo, dataUrl: m.isVideo ? undefined : m.dataUrl }
        : { box: boxKey, name: m.name, type: m.type, isVideo: m.isVideo }));
    });
    answers[qid] = { title: sec.dataset.title, choice: picked ? picked.value : "", note, notes, media: items };
  });
  return { sheet: SHEET, savedAt: new Date().toISOString(), answers };
}
function paintChecked() {
  document.querySelectorAll("label.opt").forEach(l => l.classList.toggle("checked", !!l.querySelector("input:checked")));
}
async function writeDiskIfLinked() {
  if (!diskHandle) return;
  try { const w = await diskHandle.createWritable(); await w.write(JSON.stringify(collect(true), null, 2)); await w.close(); }
  catch (e) { toast("Disk save failed"); }
}
function saveLocal() {
  const withImgs = collect(true); const textOnly = collect(false);
  try { localStorage.setItem(KEY, JSON.stringify(withImgs)); }
  catch (e) { try { localStorage.setItem(KEY, JSON.stringify(textOnly)); } catch (e2) {} toast("Storage full — text saved"); }
  try { const enc = btoa(unescape(encodeURIComponent(JSON.stringify(textOnly)))); if (enc.length < 30000) history.replaceState(null, "", "#a=" + enc); } catch (e) {}
  paintChecked(); writeDiskIfLinked();
  statusEl.textContent = "Saved " + new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
function renderMedia(box) {
  const key = box.dataset.drop; const list = box.querySelector(".media-list"); list.innerHTML = "";
  (mediaStore[key] || []).forEach((m, idx) => {
    const wrap = document.createElement("div"); wrap.className = "media-item";
    const el = document.createElement(m.isVideo ? "video" : "img");
    if (m.isVideo) { el.controls = true; el.preload = "metadata"; }
    if (m.dataUrl) el.src = m.dataUrl; el.title = m.name;
    const x = document.createElement("button"); x.type = "button"; x.textContent = "×";
    x.onclick = () => { mediaStore[key].splice(idx, 1); renderMedia(box); sched(); };
    wrap.appendChild(el); wrap.appendChild(x); list.appendChild(wrap);
  });
}
function compressImage(file) {
  return new Promise(resolve => {
    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {
        const scale = Math.min(1, 1280 / Math.max(img.width, img.height));
        const c = document.createElement("canvas"); c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        resolve(c.toDataURL("image/jpeg", 0.85));
      };
      img.onerror = () => resolve(reader.result); img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}
async function addFiles(box, files) {
  const key = box.dataset.drop; mediaStore[key] = mediaStore[key] || [];
  for (const f of Array.from(files || [])) {
    if (f.type.startsWith("image/")) mediaStore[key].push({ name: f.name || "image.jpg", type: f.type, isVideo: false, dataUrl: await compressImage(f) });
    else if (f.type.startsWith("video/")) { mediaStore[key].push({ name: f.name || "video.mp4", type: f.type, isVideo: true, dataUrl: URL.createObjectURL(f) }); toast("Video preview kept in memory"); }
  }
  renderMedia(box); sched();
}
document.querySelectorAll(".note-box[data-drop]").forEach(box => {
  const input = box.querySelector('input[type="file"]');
  box.querySelector(".attach-btn").onclick = () => input.click();
  input.onchange = e => { addFiles(box, e.target.files); input.value = ""; };
  box.addEventListener("dragover", e => { e.preventDefault(); box.classList.add("drag"); });
  box.addEventListener("dragleave", () => box.classList.remove("drag"));
  box.addEventListener("drop", e => { e.preventDefault(); box.classList.remove("drag"); addFiles(box, e.dataTransfer && e.dataTransfer.files); });
  box.querySelector("textarea").addEventListener("paste", e => { const items = e.clipboardData && e.clipboardData.files; if (items && items.length) addFiles(box, items); });
});
function restore() {
  let raw = null; try { raw = localStorage.getItem(KEY); } catch (e) {}
  if (!raw && location.hash.startsWith("#a=")) { try { raw = decodeURIComponent(escape(atob(location.hash.slice(3)))); } catch (e) {} }
  if (!raw) return;
  try {
    const data = JSON.parse(raw);
    Object.entries(data.answers || {}).forEach(([qid, v]) => {
      const sec = document.querySelector(`section.q[data-qid="${qid}"]`); if (!sec) return;
      if (v.choice) sec.querySelectorAll('input[type="radio"]').forEach(r => { r.checked = (r.value === v.choice); });
      if (v.notes && typeof v.notes === "object") {
        Object.entries(v.notes).forEach(([k, val]) => {
          const ta = sec.querySelector(`textarea[data-custom="${k}"]`);
          if (ta && typeof val === "string") ta.value = val;
        });
      } else if (typeof v.note === "string") {
        const ta = sec.querySelector("textarea[data-custom]"); if (ta) ta.value = v.note;
      }
      if (Array.isArray(v.media) && v.media.length) {
        v.media.forEach(m => {
          const bKey = m.box || sec.querySelector(".note-box[data-drop]")?.dataset.drop;
          if (!bKey) return;
          mediaStore[bKey] = mediaStore[bKey] || [];
          mediaStore[bKey].push(m);
        });
        sec.querySelectorAll(".note-box[data-drop]").forEach(renderMedia);
      }
    });
    paintChecked();
  } catch (e) {}
}
function toMarkdown() {
  const data = collect(false);
  return Object.values(data.answers).filter(a => a.choice || a.note || (a.media && a.media.length)).map(a => {
    const mediaTag = (a.media && a.media.length) ? ` [Attached media: ${a.media.map(m => m.name).join(", ")}]` : "";
    return `- **${a.title}:** ${a.choice || "(no pick)"}${a.note ? ` — *${a.note.replace(/\\n/g, " ")}*` : ""}${mediaTag}`;
  }).join("\\n");
}
let timer; const sched = () => { clearTimeout(timer); timer = setTimeout(saveLocal, 150); };
document.addEventListener("change", sched); document.addEventListener("input", sched); window.addEventListener("beforeunload", saveLocal);

document.getElementById("copyMd").onclick = async () => { saveLocal(); try { await navigator.clipboard.writeText(toMarkdown() || "(no answers)"); toast("Copied Markdown"); } catch (e) { toast("Copy failed"); } };
document.getElementById("diskBtn").onclick = async () => {
  moreMenu.classList.remove("open");
  if (!window.showSaveFilePicker) { toast("Disk picker unsupported"); return; }
  try { diskHandle = await window.showSaveFilePicker({ suggestedName: SHEET + ".json", types: [{ description: "JSON", accept: { "application/json": [".json"] } }] }); await writeDiskIfLinked(); toast("Disk auto-save linked"); } catch (e) { toast("Cancelled"); }
};
document.getElementById("dlJson").onclick = () => { moreMenu.classList.remove("open"); saveLocal(); const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(collect(true), null, 2)], { type: "application/json" })); a.download = SHEET + ".json"; a.click(); toast("Downloaded JSON"); };
document.getElementById("saveBack").onclick = async () => {
  saveLocal();
  try { const res = await fetch("/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(collect(true)) }); toast(res.ok ? "Saved & sent back" : "Save failed (" + res.status + ")"); }
  catch (e) { toast("Server unreachable"); }
};
document.getElementById("resetBtn").onclick = () => {
  moreMenu.classList.remove("open");
  try { localStorage.removeItem(KEY); } catch (e) {} history.replaceState(null, "", location.pathname);
  document.querySelectorAll('input[type="radio"]').forEach(r => r.checked = false); document.querySelectorAll("textarea").forEach(t => t.value = "");
  Object.keys(mediaStore).forEach(k => delete mediaStore[k]); document.querySelectorAll(".note-box[data-drop]").forEach(renderMedia);
  paintChecked(); toast("Reset");
};
restore();"""


def _esc(value: str) -> str:
    return html.escape(str(value), quote=True)


def _note_box(key: str, placeholder: str = "Notes or conditions...") -> str:
    ek = _esc(key)
    ep = _esc(placeholder)
    return (
        f'  <div class="note-box" data-drop="{ek}">\n'
        f'    <textarea data-custom="{ek}" placeholder="{ep}"></textarea>\n'
        '    <div class="attach-row"><button type="button" class="attach-btn">+ Media</button>'
        '<input type="file" accept="image/*,video/*" hidden multiple /></div>\n'
        '    <div class="media-list"></div>\n'
        "  </div>"
    )


def _render_question(q: dict, seen_qids: set[str], seen_custom: set[str]) -> str:
    for req in ("qid", "title", "options"):
        if not q.get(req):
            raise ValueError(f"Question missing required field: {req}")
    qid = str(q["qid"])
    if qid in seen_qids:
        raise ValueError(f"Duplicate qid: {qid}")
    seen_qids.add(qid)

    heading = _esc(q.get("heading") or q["title"])
    badges = "\n".join(
        f'    <span class="meta { _esc(b.get("tone", "")) }">{_esc(b["text"])}</span>'
        if isinstance(b, dict)
        else f'    <span class="meta">{_esc(b)}</span>'
        for b in q.get("badges", [])
    )
    tldr = f'  <p class="tldr"><strong>TL;DR:</strong> {_esc(q["tldr"])}</p>\n' if q.get("tldr") else ""
    ctx_val = q.get("context")
    if isinstance(ctx_val, list):
        ctx_inner = "\n".join(f"    <p>{_esc(str(p))}</p>" for p in ctx_val if str(p).strip())
        context_html = f'  <div class="context">\n{ctx_inner}\n  </div>\n' if ctx_inner else ""
    elif isinstance(ctx_val, str) and ctx_val.strip():
        context_html = f'  <div class="context">\n    <p>{_esc(ctx_val)}</p>\n  </div>\n'
    else:
        context_html = ""
    diff_html = ""
    if isinstance(q.get("diff"), dict):
        rows = []
        if q["diff"].get("before"):
            rows.append(f'    <div><strong>Before:</strong> {_esc(q["diff"]["before"])}</div>')
        if q["diff"].get("after"):
            rows.append(f'    <div><strong>After:</strong> {_esc(q["diff"]["after"])}</div>')
        if rows:
            diff_html = '  <div class="diff">\n' + "\n".join(rows) + "\n  </div>\n"

    opts = []
    for opt in q["options"]:
        val = str(opt["value"]) if isinstance(opt, dict) else str(opt)
        label = str(opt.get("label", val)) if isinstance(opt, dict) else val
        detail = str(opt.get("detail", "")) if isinstance(opt, dict) else ""
        span = f"<strong>{_esc(label)}</strong>" + (f" — {_esc(detail)}" if detail else "")
        opts.append(
            f'    <label class="opt"><input type="radio" name="{_esc(qid)}" value="{_esc(val)}"><span>{span}</span></label>'
        )

    media_blocks = []
    for idx, m in enumerate(q.get("media", [])):
        mid = str(m.get("id") or f"m{idx + 1}")
        ckey = f"{qid}-{mid}"
        if ckey in seen_custom:
            raise ValueError(f"Duplicate media textarea key: {ckey}")
        seen_custom.add(ckey)
        src = _esc(m["src"])
        cap = f'<figcaption>{_esc(m["caption"])}</figcaption>' if m.get("caption") else ""
        if str(m.get("type", "")).startswith("video") or str(m["src"]).lower().endswith((".mp4", ".webm", ".mov")):
            el = f'<video controls preload="metadata" src="{src}"></video>'
        else:
            el = f'<img src="{src}" alt="{_esc(m.get("alt") or m.get("caption") or mid)}" />'
        media_blocks.append(f'  <figure class="q-media">\n    {el}\n    {cap}\n{_note_box(ckey, m.get("placeholder", "Comment on this media..."))}\n  </figure>')

    note_block = ""
    if not media_blocks:
        ckey = f"{qid}-note"
        if ckey in seen_custom:
            raise ValueError(f"Duplicate textarea key: {ckey}")
        seen_custom.add(ckey)
        note_block = _note_box(ckey) + "\n"

    details_html = ""
    if q.get("details_html"):
        summary_label = _esc(q.get("details_summary") or "Expand /pr-summary")
        details_html = f'  <details class="pr-summary"><summary>{summary_label}</summary>\n    {q["details_html"]}\n  </details>\n'

    return (
        f'<section class="q" data-qid="{_esc(qid)}" data-title="{_esc(q["title"])}">\n'
        f"  <h2>{heading}</h2>\n"
        f'  <div class="badges">\n{badges}\n  </div>\n'
        f"{tldr}{context_html}{diff_html}"
        + ("\n".join(media_blocks) + "\n" if media_blocks else "")
        + f'  <div class="opts">\n' + "\n".join(opts) + "\n  </div>\n"
        + note_block
        + details_html
        + "</section>"
    )


def render_sheet(spec: dict, sheet_id: str) -> str:
    if not spec.get("title") or not spec.get("questions"):
        raise ValueError("Spec requires non-empty 'title' and 'questions'")
    seen_qids: set[str] = set()
    seen_custom: set[str] = set()
    summary_rows = "\n".join(
        f"  <div><strong>{_esc(row['label'])}:</strong> {_esc(row['text'])}</div>"
        if isinstance(row, dict)
        else f"  <div>{_esc(row)}</div>"
        for row in spec.get("summary", [])
    )
    summary_html = f'<div class="summary">\n{summary_rows}\n</div>\n\n' if summary_rows else ""
    questions_html = "\n\n".join(_render_question(q, seen_qids, seen_custom) for q in spec["questions"])
    script = SCRIPT_TEMPLATE.replace("__SHEET_JSON__", json.dumps(sheet_id))
    subtitle = _esc(spec.get("subtitle") or "Nothing is approved by opening this page.")
    return (
        "<!doctype html>\n"
        '<html lang="en" data-theme="dark">\n'
        "<head>\n"
        '<meta charset="utf-8" />\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover" />\n'
        f"<title>{_esc(spec['title'])}</title>\n"
        f"<style>\n{STYLE}\n</style>\n"
        "</head>\n"
        "<body>\n"
        "<header>\n"
        "  <div>\n"
        f"    <h1>{_esc(spec['title'])}</h1>\n"
        f'    <div class="sub">{subtitle}</div>\n'
        "  </div>\n"
        '  <button id="themeBtn" class="btn" type="button">Light</button>\n'
        "</header>\n\n"
        f"{summary_html}{questions_html}\n\n"
        f"{BOTTOM_BAR}\n\n"
        f"<script>\n{script}\n</script>\n"
        "</body>\n"
        "</html>\n"
    )


def verify_sheet(doc: str) -> None:
    if 'data-theme="dark"' not in doc:
        raise ValueError("Missing data-theme=\"dark\" default")
    head_html = doc.split("<script>", 1)[0]
    for req_id in REQUIRED_IDS:
        if f'id="{req_id}"' not in head_html:
            raise ValueError(f"Missing required DOM id={req_id}")
    if "Save &amp; Send Back" not in head_html:
        raise ValueError("Missing Save & Send Back button label")
    if "<details class=\"pr-summary\" open" in head_html:
        raise ValueError("pr-summary details must stay collapsed by default")
    if shutil.which("node"):
        js = doc.split("<script>", 1)[1].split("</script>", 1)[0]
        proc = subprocess.run(
            ["node", "-e", "new Function(require('fs').readFileSync(0,'utf8'));"],
            input=js,
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            raise ValueError(f"JS syntax check failed: {proc.stderr.strip()}")


def _unique_output_path(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem}-v{n}{path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a verified HTML decision sheet from JSON.")
    parser.add_argument("spec", type=Path, help="Path to JSON spec")
    parser.add_argument("--out", type=Path, help="Output HTML path (never overwrites; appends -vN)")
    args = parser.parse_args(argv)

    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    if args.out:
        out_path = _unique_output_path(args.out)
    else:
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
        slug = spec.get("slug") or "decisions"
        out_path = _unique_output_path(args.spec.parent / f"{slug}-{stamp}.html")

    doc = render_sheet(spec, out_path.stem)
    verify_sheet(doc)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    print(out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
