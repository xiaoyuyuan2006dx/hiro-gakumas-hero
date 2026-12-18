"""考试复盘页：把一局的 trace（含 -rN 续跑段）生成单个本地 HTML，逐回合展示出牌、饮料、专家候选、状态曲线，并可在步骤上写批注导出。

用法：
    .venv/bin/python tools/viewer/build_exam_view.py <run>
    .venv/bin/python tools/viewer/build_exam_view.py <run> --out reports/viewer

数据都嵌在 HTML 里（含截图缩略图），可以单独拷到手机上打开。

有低级失误报告（tools/audit/blunders.py 产出的 reports/analysis/*-blunders.json，segments 含本局）时自动读入：
页首列出失误汇总，失误步在回合条和步骤上标红。也可以用 --blunders 指定文件。
每场考试的开局牌库（手牌 + 山札 + 弃牌，按一次性 / 再動 / 塞眠気标注，R2 对比 R1 的增减）见 deck_view.py。
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path(__file__).with_name("exam_view.html")
THUMB_W = 270
EXAM_PAGES = {"HIF_EXAM"}
# TOWER_EXAM_RESULT：偶像之路名次页的结算分（N306）
RESULT_PAGES = {"HIF_EXAM_RESULT", "HIF_FINALS_RANKING", "TOWER_EXAM_RESULT"}
_SETTLE_LOG_RE = re.compile(
    r"(?:^|[\s\]])([A-Za-z0-9_#-]+)\s+结算：第\s*(\d+)\s*名[（(]\s*([\d,]+)\s*Pt\s*[）)]"
    r"(?:[，,\s]*(过线|合格|不合格|没进前\s*\d+))?"
)
_DECISION_LOG_RE = re.compile(r"Decision log:\s*(reports[/\\]+runs[/\\]+[^；\s\"']+)")


def _result_score(result: dict | None) -> int | None:
    """从结算字典中提取分数（兼容 round_score / score / entries[me=True]）。"""
    if not isinstance(result, dict):
        return None
    if result.get("round_score") is not None:
        return result["round_score"]
    if result.get("score") is not None:
        return result["score"]
    for ent in result.get("entries") or ():
        if isinstance(ent, dict) and ent.get("me"):
            if ent.get("round_score") is not None:
                return ent["round_score"]
            if ent.get("score") is not None:
                return ent["score"]
    return None


def _discover_events_files(
    base: str, traces: Path, segs: list[Path], events_files: list[Path] | None = None
) -> list[Path]:
    """收集本局相关的 events.jsonl（显式传入 / trace 段 / jobs 任务日志 / 录像器 runs）。"""
    found: list[Path] = []
    seen: set[Path] = set()

    def add(p: Path | None) -> None:
        if p is None or not p.is_file():
            return
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            found.append(p)

    for p in events_files or ():
        add(Path(p))
    for seg in segs:
        add(seg / "events.jsonl")

    seg_names = {base, *(seg.name for seg in segs)}
    job_events: list[Path] = []
    for jobs_dir in (traces.parent.parent / "jobs", traces.parent / "jobs"):
        if not jobs_dir.is_dir():
            continue
        for name in seg_names:
            ev = jobs_dir / name / "events.jsonl"
            if ev.is_file():
                add(ev)
                job_events.append(ev)
        try:
            for jd in jobs_dir.iterdir():
                if not jd.is_dir():
                    continue
                jp = jd / "job.json"
                if not jp.is_file():
                    continue
                try:
                    doc = json.loads(jp.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                tr = ((doc.get("params") or {}).get("trace") or "").strip()
                if tr and re.sub(r"-r\d+$", "", tr) == base:
                    ev = jd / "events.jsonl"
                    if ev.is_file():
                        add(ev)
                        job_events.append(ev)
        except OSError:
            continue

    log_texts: list[str] = []
    for ev in job_events:
        try:
            with ev.open(encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if "Decision log:" not in line:
                        continue
                    try:
                        d = json.loads(line)
                        if isinstance(d, dict) and isinstance(d.get("text"), str):
                            log_texts.append(d["text"])
                            continue
                    except ValueError:
                        pass
                    log_texts.append(line)
        except OSError:
            continue
    for seg in segs:
        live_log = traces.parent / "reports" / "live" / f"{seg.name}.log"
        if live_log.is_file():
            with contextlib.suppress(OSError):
                log_texts.append(live_log.read_text(encoding="utf-8", errors="ignore"))
    for text in log_texts:
        for rel in dict.fromkeys(_DECISION_LOG_RE.findall(text)):
            rel_norm = re.sub(r"[/\\]+", "/", rel)
            for anchor in (traces.parent, traces.parent.parent, ROOT):
                add(anchor / rel_norm / "events.jsonl")
    return found


def _parse_event_results(paths: list[Path]) -> list[dict]:
    """解析 events.jsonl 中的考试结算记录（录像器 exam_result 与任务结算日志）。"""
    raw: list[dict] = []
    for p in paths:
        try:
            lines = p.open(encoding="utf-8")
        except OSError:
            continue
        with lines:
            for line in lines:
                if "exam_result" not in line and "结算：" not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("kind") == "exam_result" and d.get("exam"):
                    res = d.get("result") or {}
                    score = _result_score(res)
                    if score is not None:
                        raw.append(
                            {
                                "label": str(d["exam"]),
                                "t": d.get("t"),
                                "score": int(score),
                                "rank": res.get("rank"),
                                "passed": res.get("passed"),
                                "structured": True,
                            }
                        )
                    continue
                text = d.get("text")
                if isinstance(text, str) and (m := _SETTLE_LOG_RE.search(text)):
                    label_str, rank_str, score_str, status_str = m.groups()
                    passed = None
                    if status_str in ("过线", "合格"):
                        passed = True
                    elif status_str and (status_str == "不合格" or status_str.startswith("没进前")):
                        passed = False
                    raw.append(
                        {
                            "label": label_str,
                            "t": d.get("t"),
                            "score": int(score_str.replace(",", "")),
                            "rank": int(rank_str),
                            "passed": passed,
                            "structured": False,
                        }
                    )
    raw.sort(key=lambda x: (0 if x["structured"] else 1, x["t"] if x["t"] is not None else float("inf")))
    out: list[dict] = []
    for item in raw:
        dup = False
        for prev in out:
            if prev["label"] != item["label"] or prev["score"] != item["score"]:
                continue
            if prev["t"] is None or item["t"] is None or abs(prev["t"] - item["t"]) <= 15.0:
                dup = True
                break
        if not dup:
            out.append(item)
    out.sort(key=lambda x: x["t"] if x["t"] is not None else float("inf"))
    return out


def _attach_event_results(
    exams: list[dict], base: str, traces: Path, segs: list[Path], events_files: list[Path] | None = None
) -> None:
    """steps.jsonl 漏记 HIF_EXAM_RESULT 时，从 events.jsonl 补齐真实结算分。"""
    if not any(e.get("steps") and _result_score(e.get("result")) is None for e in exams):
        return
    records = _parse_event_results(_discover_events_files(base, traces, segs, events_files=events_files))
    if not records:
        return
    used: set[int] = set()
    for idx, e in enumerate(exams):
        steps = e.get("steps") or []
        if not steps or _result_score(e.get("result")) is not None:
            continue
        label = str(e.get("label") or "")
        base_label = label.split("#", 1)[0]
        t_end = steps[-1].get("t")
        nxt_start = None
        for nxt in exams[idx + 1 :]:
            if nxt.get("steps"):
                nxt_start = nxt["steps"][0].get("t")
                break
        chosen = None
        for allow_base in (False, True):
            cands = []
            for ri, ev in enumerate(records):
                if ri in used:
                    continue
                ev_lab = ev["label"]
                if not allow_base:
                    if ev_lab != label:
                        continue
                elif ev_lab.split("#", 1)[0] != base_label:
                    continue
                if t_end is not None and ev["t"] is not None:
                    hi = min(t_end + 600.0, nxt_start + 5.0) if nxt_start is not None else t_end + 600.0
                    if not (t_end - 5.0 <= ev["t"] <= hi):
                        continue
                cands.append((ri, ev))
            if cands:
                if t_end is not None and any(ev["t"] is not None for _, ev in cands):
                    chosen = min(
                        cands,
                        key=lambda pair: (
                            abs(pair[1]["t"] - t_end) if pair[1]["t"] is not None else float("inf"),
                            0 if pair[1]["structured"] else 1,
                            pair[0],
                        ),
                    )
                else:
                    chosen = cands[0]
                break
        if chosen is not None:
            ri, ev = chosen
            used.add(ri)
            e["result"] = {
                "kind": "result",
                "score": ev["score"],
                "round_score": ev["score"],
                "rank": ev["rank"],
                "passed": ev["passed"],
                "rank_line": None,
                "entries": [],
                "thumb": None,
                "source": "events.jsonl",
            }


def exam_name(label: str | None) -> str:
    """考试 / 课程标签（hajime-final、hajime-lesson-vo-hard…）给人看的说法。和 app/labels/labels.go 的 Exam 一一对应，
    两边共用 app/labels/testdata/exam_names.json 里的用例；认不出的原样返回（N47：复盘页的考试名、回合条露出内部标签）。"""
    label = label or ""
    low = label.strip().lower().split("#", 1)[0]
    stage = {"mid": "中间考试", "mid1": "中间考试", "mid2": "第 2 次中间考试", "final": "最终考试"}
    for mode in ("hajime-", "nia-"):
        if not low.startswith(mode):
            continue
        rest = low[len(mode) :]
        if rest in stage:
            return stage[rest]
        if rest.startswith("lesson"):
            lesson = rest[len("lesson") :]
            if lesson == "":
                return "课程"
            parts = lesson.removeprefix("-").split("-")
            attr = {"vo": "Vo", "da": "Da", "vi": "Vi"}.get(parts[0])
            if attr is None or len(parts) > 2 or not lesson.startswith("-"):
                return label
            out = f"{attr} 课程"
            if len(parts) == 2:
                if parts[1] == "hard":
                    out = "冲刺 " + out
                elif parts[1] == "sp":
                    out = "SP " + out
                else:
                    return label
            return out
    if low == "r1":
        return "本战 R1"  # H.I.F 本战两轮（选拔是 qualify-N）
    if low == "r2":
        return "本战 R2"
    if low.startswith("tower-"):
        n = low[len("tower-") :]
        return f"第 {n} 层" if n and n != "x" else "偶像之路"
    return label


def _segments(traces: Path, base: str) -> list[Path]:
    segs = [traces / base] + sorted(traces.glob(base + "-r*"), key=lambda p: int(p.name.rsplit("-r", 1)[1]))
    return [s for s in segs if (s / "steps.jsonl").exists()]


def _thumb(path: Path, cache: dict) -> str | None:
    if path in cache:
        return cache[path]
    if not path.exists():
        cache[path] = None
        return None
    try:
        from PIL import Image

        im = Image.open(path).convert("RGB")
        h = round(im.height * THUMB_W / im.width)
        im = im.resize((THUMB_W, h))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=62, optimize=True)
        cache[path] = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        cache[path] = None
    return cache[path]


def _card_role(text: str) -> str | None:
    t = text or ""
    if "元気を0" in t:
        return "finisher"
    if "ターン後" in t:
        return "delayed"
    if "以降" in t and "ターン開始時" in t and "パラメータ上昇" in t:
        return "sustained"
    if "分パラメータ上昇" in t:
        return "cashout"
    return None


def _label(action: dict, ex: dict) -> str:
    kind, args = action.get("kind"), action.get("args") or {}
    if kind == "PlayCard":
        slot = args.get("slot")
        hit = next((c for c in ex.get("hand") or [] if c.get("slot") == slot), None)
        return hit["name"] if hit else f"第 {slot} 张"
    if kind == "UseDrink":
        slot = args.get("slot")
        hit = next((d for d in ex.get("drinks") or [] if isinstance(d, dict) and d.get("slot") == slot), None)
        return f"饮料：{hit['name']}" if hit and hit.get("name") else f"饮料第 {slot} 格"
    if kind == "Skip":
        return "结束回合"
    return kind or "?"


def _preview_label(p: dict) -> str:
    s = (p.get("summary") or {}).get("动作") or ""
    if s.startswith("play:"):
        return s[5:]
    if s.startswith("drink:"):
        return "饮料：" + s[6:]
    if s in ("end_turn", "skip"):
        return "结束回合"
    return s or (p.get("action") or {}).get("kind", "?")


def _statuses(ex: dict) -> list[dict]:
    out = []
    for s in ex.get("statuses") or []:
        if s and s.get("name"):
            out.append({"name": s["name"], "value": s.get("value"), "unit": s.get("unit")})
    for k, v in (ex.get("buffs") or {}).items():
        if not any(o["name"] == k for o in out):
            out.append({"name": k, "value": v, "unit": None})
    return out


def _immediate(im: dict) -> dict:
    """预演的即时结果：依赖抽牌时给的是 [最小, 最大] 范围，这里取中间值并标 approx。"""
    out, approx = {}, False
    for k, v in (im or {}).items():
        if isinstance(v, (list, tuple)) and v and all(isinstance(x, (int, float)) for x in v):
            out[k] = round((min(v) + max(v)) / 2)
            approx = True
        else:
            out[k] = v
    out["approx"] = approx
    return out


def _mult(ex: dict) -> float | None:
    if ex.get("multiplier_pct") is not None:
        return round(ex["multiplier_pct"] / 100, 2)
    if ex.get("multiplier_permil") is not None:
        return round(ex["multiplier_permil"] / 1000, 2)
    return None


def find_blunders(base: str, analysis: Path = ROOT / "reports" / "analysis") -> Path | None:
    """reports/analysis 下 segments 含本局（基名或其 -rN 段）的失误报告；有多份取最新。"""
    hits = []
    for p in analysis.glob("*-blunders.json"):
        try:
            segs = json.loads(p.read_text(encoding="utf-8")).get("segments") or []
        except (OSError, ValueError):
            continue
        if any(re.sub(r"-r\d+$", "", x) == base for x in segs):
            hits.append(p)
    return max(hits, key=lambda p: p.stat().st_mtime) if hits else None


def attach_blunders(data: dict, report: dict) -> None:
    """把失误挂到考试步上（按 段 + seq），并在 data["blunders"] 里给页首汇总；不在考试视图里的失误也列出（无跳转）。"""
    base = data["run"]
    where = {}
    for ei, e in enumerate(data["exams"]):
        for si, s in enumerate(e["steps"]):
            seg = base if s["seg"] == "原段" else base + s["seg"]
            where[(seg, s["seq"])] = (ei, si)
            s["blunders"] = []
    items = []
    for f in report.get("findings") or []:
        loc = where.get((f.get("segment"), f.get("seq")))
        item = {"category": f["category"], "kind": f["kind"], "label": f["label"], "detail": f["detail"], "seq": f.get("seq"),
                "seg": (f.get("segment") or "")[len(base):] or "原段", "at": list(loc) if loc else None}  # fmt: skip
        items.append(item)
        if loc:
            data["exams"][loc[0]]["steps"][loc[1]]["blunders"].append(
                {k: item[k] for k in ("category", "kind", "label", "detail")}
            )
    counts = [{"category": c, "kind": k, "label": label, "n": n} for c, kinds in (report.get("kinds") or {}).items()
              for k, label in kinds.items() if (n := (report.get("counts") or {}).get(c, {}).get(k))]  # fmt: skip
    data["blunders"] = {"name": report.get("name"), "total": len(items), "counts": counts, "items": items}


def build(base: str, traces: Path, *, events_files: list[Path] | None = None) -> dict:
    exams: list[dict] = []
    cur: dict | None = None
    prev_rem = None
    pending_result: dict | None = None  # noqa: F841
    thumbs: dict = {}
    segs = _segments(traces, base)
    for seg in segs:
        for line in (seg / "steps.jsonl").open(encoding="utf-8"):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            st = d.get("state") or {}
            page = (st.get("page") or {}).get("name")
            # 结果页：挂到最近一场还没有结果的考试上
            # 初 / N.I.A 的结算名次页是考试循环自己 observe 的，记在下一步的 observations_before 里（N80：原来只看本步和
            # observations_after，初的结算分一直挂不上，最终分退回考试最后一步的画面分）
            obs_all = (
                (d.get("observations_before") or []) + [d.get("observation")] + (d.get("observations_after") or [])
            )
            for o in obs_all:
                if not o or o.get("page", {}).get("name") not in RESULT_PAGES:
                    continue
                f = o.get("fields") or {}
                if f.get("kind") == "standings" or (f.get("score") is None and not f.get("entries")):
                    continue
                target = next((e for e in reversed(exams) if e.get("result") is None), None)
                if target is not None and target is (exams[-1] if exams else None):
                    shot = seg / o["screenshot"] if o.get("screenshot") else None
                    target["result"] = {
                        "kind": f.get("kind") or "result", "score": f.get("score"), "round_score": f.get("round_score"),
                        "rank": f.get("rank"), "passed": f.get("passed"), "rank_line": f.get("rank_line"),
                        "entries": [{"name": e.get("name"), "score": e.get("score"), "round_score": e.get("round_score"),
                                     "me": bool(e.get("me"))} for e in (f.get("entries") or [])],
                        "thumb": _thumb(shot, thumbs) if shot else None,
                    }  # fmt: skip
                break
            ex = st.get("exam")
            dec = d.get("decision")
            if page not in EXAM_PAGES or not ex or not dec:
                continue
            label = (st.get("exam_session") or {}).get("label") or "exam"
            rem = ex.get("remaining_turns")
            new = (
                cur is None
                or cur["label"] != label
                or (rem is not None and prev_rem is not None and rem > prev_rem + 1)
            )
            if new:
                attempt = 1 + sum(1 for e in exams if e["label"] == label)
                cur = {"label": label, "name": exam_name(label), "attempt": attempt, "steps": [], "result": None}
                exams.append(cur)
                prev_rem = None
            turn_idx = (cur["steps"][-1]["turn"] if cur["steps"] else 0) + (1 if rem != prev_rem else 0)
            prev_rem = rem
            act = dec.get("action") or {}
            previews = []
            for p in d.get("previews") or []:
                previews.append({
                    "label": _preview_label(p), "expected": p.get("expected"), "spread": p.get("spread"),
                    "vs_best": p.get("vs_best"), "se": p.get("vs_best_se"), "immediate": _immediate(p.get("immediate")),
                    "chosen": (p.get("action") or {}) == act,
                })  # fmt: skip
            previews.sort(key=lambda p: -(p["expected"] or 0))
            hand = []
            for c in ex.get("hand") or []:
                hand.append({
                    "slot": c.get("slot"), "name": c.get("name"), "text": c.get("text") or "", "badge": c.get("badge_score"),
                    "available": c.get("available"), "upgrade": c.get("upgrade"), "once": bool((c.get("tags") or {}).get("once")),
                    "category": c.get("category"), "cost": c.get("cost"), "hp_cost": c.get("hp_cost"), "role": _card_role(c.get("text")),
                })  # fmt: skip
            drinks = [{"slot": x.get("slot"), "name": x.get("name"), "text": x.get("text") or ""}
                      for x in ex.get("drinks") or [] if isinstance(x, dict) and x.get("name")]  # fmt: skip
            shot = seg / d["observation"]["screenshot"] if (d.get("observation") or {}).get("screenshot") else None
            exe = d.get("execution") or {}
            cur["steps"].append({
                "seq": d.get("seq"), "seg": seg.name[len(base):] or "原段", "t": d.get("t"), "turn": turn_idx, "rem": rem,
                "attr": ex.get("attr"), "mult": _mult(ex), "score": ex.get("score"), "genki": ex.get("genki"), "hp": ex.get("hp"),
                "motivation": ex.get("motivation"), "impression": ex.get("impression"), "npc": ex.get("npc_scores") or [],
                "pitem_charges": ex.get("pitem_charges"), "statuses": _statuses(ex), "hand": hand, "drinks": drinks,
                "action": {"kind": act.get("kind"), "label": _label(act, ex), "args": act.get("args") or {}},
                "source": dec.get("source"), "reason": dec.get("reason") or "", "warnings": dec.get("warnings") or [],
                "plan": [str(x) for x in dec.get("plan") or []], "previews": previews,
                "exec_ok": exe.get("ok"), "exec_error": exe.get("error"), "thumb": _thumb(shot, thumbs) if shot else None,
            })  # fmt: skip
            if ex.get("permil_source"):
                # H.I.F 倍率来源（advisor._resolve_hif_permil 记在局面里，12-07）：按场汇总，识别异常去重累积
                pm = cur.setdefault("permil", {"anomalies": [], "notes": []})
                pm.update(source=ex["permil_source"], final=ex.get("permil_final"), note=ex.get("permil_note"))
                pm["anomalies"] += [x for x in ex.get("permil_anomalies") or [] if x not in pm["anomalies"]]
                # 按读数 / 说明页的说明（推算输入旧了等，不是识别异常）
                pm.setdefault("notes", [])
                pm["notes"] += [x for x in ex.get("permil_notes") or [] if x not in pm["notes"]]
    _attach_event_results(exams, base, traces, segs, events_files=events_files)
    for e in exams:
        e["turns"] = _turns(e["steps"])
        last = e["steps"][-1] if e["steps"] else {}
        res_score = _result_score(e.get("result"))
        e["final_score"] = res_score if res_score is not None else last.get("score")
    hidden = False  # 2026-11-25 插件架构：任一段用过数据来源插件给的隐藏信息就在标题上标出来
    for seg in segs:
        with contextlib.suppress(OSError, ValueError, AttributeError):
            hidden = hidden or bool(json.loads((seg / "plugins.json").read_text(encoding="utf-8")).get("uses_hidden"))
    return {
        "run": base,
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "exams": [e for e in exams if e["steps"]],
        "uses_hidden": hidden,
    }


def _turns(steps: list[dict]) -> list[dict]:
    turns: list[dict] = []
    for k, s in enumerate(steps):
        if not turns or turns[-1]["turn"] != s["turn"]:
            turns.append({"turn": s["turn"], "rem": s["rem"], "attr": s["attr"], "mult": s["mult"], "start": s["score"],
                          "npc": (s["npc"] or [None])[0], "steps": [], "events": []})  # fmt: skip
        t = turns[-1]
        t["steps"].append(k)
        kind = s["action"]["kind"]
        if kind == "UseDrink":
            t["events"].append({"type": "drink", "label": s["action"]["label"]})
        elif kind == "PlayCard":
            card = next((c for c in s["hand"] if c["slot"] == s["action"]["args"].get("slot")), None)
            if card and card["role"]:
                t["events"].append({"type": card["role"], "label": card["name"]})
    for i, t in enumerate(turns):
        nxt = turns[i + 1] if i + 1 < len(turns) else None
        t["end"] = nxt["start"] if nxt else None
        t["gain"] = (t["end"] - t["start"]) if (t["end"] is not None and t["start"] is not None) else None
        # 回合切换得分 = 下一回合开始分 - 本回合最后一步观测分；有预演时减去最后一手的即时得分，剩下的算作回合开始结算
        last = steps[t["steps"][-1]]
        chosen = next((p for p in last["previews"] if p["chosen"]), None)
        if nxt and nxt["start"] is not None and last["score"] is not None:
            switch = nxt["start"] - last["score"]
            imm = (chosen or {}).get("immediate", {}).get("score")
            nxt["settle"] = switch - imm if imm is not None else None
            nxt["switch"] = switch
    return turns


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("base", help="trace 基名（不带 -rN），例如 run-main11-20261101-153423")
    ap.add_argument("--traces", default=str(ROOT / "traces"))
    ap.add_argument("--out", default=str(ROOT / "reports" / "viewer"))
    ap.add_argument("--blunders", help="低级失误报告 json（默认在 reports/analysis 里找 segments 含本局的）")
    ap.add_argument("--api", default=None, help="标注后端地址（默认相对路径 api/notes，页面和后端同域时用）")
    args = ap.parse_args()
    data = build(args.base, Path(args.traces))
    if not data["exams"]:
        raise SystemExit(f"{args.base}：没有找到考试步骤")
    from deck_view import attach_decks

    attach_decks(data, _segments(Path(args.traces), args.base))
    bl = Path(args.blunders) if args.blunders else find_blunders(args.base)
    if bl is not None and bl.exists():
        attach_blunders(data, json.loads(bl.read_text(encoding="utf-8")))
        print(f"失误报告：{bl}（{data['blunders']['total']} 条）")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False))
    if args.api:
        html = html.replace('/*__API__*/"api/notes"', json.dumps(args.api))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{args.base}.html"
    path.write_text(html, encoding="utf-8")
    n = sum(len(e["steps"]) for e in data["exams"])
    print(f"{path}（{len(data['exams'])} 场考试，{n} 步，{path.stat().st_size / 1e6:.1f} MB）")


if __name__ == "__main__":
    main()
