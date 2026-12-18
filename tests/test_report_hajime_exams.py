"""N80（11-30 / 12-01 Windows）：结束报告「6 场考试：0 / 1 / 848 / 9 / 2 / 4,123」——把初的课程也算成考试，中间 / 最终考试的分
又是考试最后一步的画面分（结算 900 Pt / 5899 Pt）。现在：课程不列；初的结算名次页（考试循环自己 observe、记在下一步的
observations_before 里）挂到这场考试上，用结算分。"""

import json

from hiro.cli import report


def _exam(seq, label, score, rem):
    return {"seq": seq, "state": {"page": {"name": "HIF_EXAM"}, "exam": {"score": score, "remaining_turns": rem},
                                  "exam_session": {"label": label}},
            "observation": {"page": {"name": "HIF_EXAM"}}, "decision": {"action": {"kind": "play_card"}, "source": "algo"}}  # fmt: skip


def _after(seq, result_score, rank=1):
    """考完回到选行动页的那一步：结算名次页在 observations_before 里（hiro.runtime.hajime 的 exam_result）。"""
    return {"seq": seq, "state": {"page": {"name": "ACTION_SELECT"}}, "observation": {"page": {"name": "ACTION_SELECT"}},
            "observations_before": [{"seq": seq - 1, "page": {"name": "HIF_EXAM_RESULT"},
                                     "fields": {"score": result_score, "rank": rank, "passed": True}}],
            "decision": {"action": {"kind": "produce_next"}, "source": "rule"}}  # fmt: skip


def _write(tmp_path, steps):
    seg = tmp_path / "20261201-175057-54d5"
    seg.mkdir()
    (seg / "steps.jsonl").write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
    return seg.name


def test_lessons_not_listed_and_settled_scores_used(tmp_path):
    base = _write(tmp_path, [
        _exam(1, "hajime-lesson-da-sp", 0, 7), _exam(2, "hajime-lesson-da-sp", 9, 6),
        _exam(3, "hajime-mid1", 700, 2), _exam(4, "hajime-mid1", 848, 1), _after(6, 900),
        _exam(7, "hajime-lesson-vo-hard", 2, 9),
        _exam(8, "hajime-final", 4000, 2), _exam(9, "hajime-final", 4123, 1), _after(11, 5899),
    ])  # fmt: skip
    exams = report.exam_scores(base, tmp_path)
    assert exams == [{"label": "hajime-mid1", "score": 900}, {"label": "hajime-final", "score": 5899}]
    assert report.score_line(exams) == "2 场考试：900 / 5,899"


def test_without_result_page_falls_back_to_last_exam_score(tmp_path):
    base = _write(tmp_path, [_exam(1, "hajime-final", 4123, 1)])
    assert report.exam_scores(base, tmp_path) == [{"label": "hajime-final", "score": 4123}]


def test_hajime_result_observation_keeps_score():
    """考试循环传给 observe 的结算字段经转换后分数还在（原来传 score、转换只认 my_score，trace 里一直是空）。"""
    from hiro.vision.observe import observation

    obs = observation(1, 0.0, "HIF_EXAM_RESULT", {"my_score": 900, "rank": 1, "passed": True, "retry": None})
    assert obs.fields["score"] == 900 and obs.fields["rank"] == 1


def test_is_lesson():
    assert report.is_lesson("hajime-lesson-vo-sp") and report.is_lesson("nia-lesson-da")
    assert not report.is_lesson("hajime-mid1") and not report.is_lesson("hajime-final") and not report.is_lesson("r1")


def test_hif_exam_lists_multiplier_source(tmp_path):
    """12-07：H.I.F 每场考试的倍率怎么来的（推算 / 读数 / 估算、识别异常）写进报告和复盘数据（advisor 记在局面 exam 里）。"""

    def hif(seq, rem, **pm):
        s = _exam(seq, "qualify-2", 100 * seq, rem)
        s["state"]["exam"].update(pm)
        return s

    base = _write(tmp_path, [
        hif(1, 12, permil_source="推算", permil_final={"Vo": 14130, "Da": 12470, "Vi": 10850}, permil_anomalies=[]),
        hif(2, 11, permil_source="推算", permil_final={"Vo": 14130, "Da": 12470, "Vi": 10850},
            permil_anomalies=["Da 读到 123702%，超出按三维推算的范围 290%–1660%，不用"],
            permil_notes=["Vo 读到 1589%，推算 1467%（差 8%），按读数；推算用的三维可能是旧的（考前上过课 / 加过属性）"]),
    ])  # fmt: skip
    (e,) = report.exam_scores(base, tmp_path)
    assert e["permil"]["source"] == "推算" and e["permil"]["final"] == {"Vo": 14130, "Da": 12470, "Vi": 10850}
    assert e["permil"]["anomalies"] == ["Da 读到 123702%，超出按三维推算的范围 290%–1660%，不用"]
    assert e["permil"]["notes"] and e["permil"]["notes"][0].startswith("Vo 读到 1589%")


def test_build_exam_view_aligns_score_from_job_events_jsonl(tmp_path):
    """末回合切入结算动画导致 steps.jsonl 缺少 HIF_EXAM_RESULT 时，从 jobs/<jid>/events.jsonl（含续跑 job）对齐真实结算分。"""
    traces = tmp_path / "work" / "traces"
    seg = traces / "20261217-233745-bd04"
    seg.mkdir(parents=True)
    steps = [
        {
            "seq": 10,
            "t": 100.0,
            "state": {"page": {"name": "HIF_EXAM"}, "exam": {"score": 800, "remaining_turns": 1}, "exam_session": {"label": "hajime-mid1"}},
            "observation": {"page": {"name": "HIF_EXAM"}},
            "decision": {"action": {"kind": "PlayCard", "args": {"slot": 0}}, "source": "bench"},
        },
        {
            "seq": 20,
            "t": 200.0,
            "state": {"page": {"name": "HIF_EXAM"}, "exam": {"score": 5603, "remaining_turns": 1}, "exam_session": {"label": "hajime-final"}},
            "observation": {"page": {"name": "HIF_EXAM"}},
            "decision": {"action": {"kind": "PlayCard", "args": {"slot": 0}}, "source": "bench"},
        },
    ]
    (seg / "steps.jsonl").write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")

    # 续跑 job 目录名与 trace 基名不同，通过 job.json.params.trace 关联
    job_dir = tmp_path / "jobs" / "20261217-235505-2cd2"
    job_dir.mkdir(parents=True)
    (job_dir / "job.json").write_text(
        json.dumps({"id": "20261217-235505-2cd2", "params": {"trace": "20261217-233745-bd04-r1"}}),
        encoding="utf-8",
    )
    ev_lines = [
        json.dumps({"seq": 1, "t": 110.0, "type": "log", "text": "[INFO] hajime-mid1 结算：第 2 名（816 Pt），过线"}, ensure_ascii=False),
        json.dumps({"seq": 2, "t": 212.0, "type": "log", "text": "[INFO] hajime-final 结算：第 1 名（14356 Pt），过线"}, ensure_ascii=False),
    ]
    (job_dir / "events.jsonl").write_text("\n".join(ev_lines) + "\n", encoding="utf-8")

    exams = report.exam_scores("20261217-233745-bd04", traces)
    assert exams == [{"label": "hajime-mid1", "score": 816}, {"label": "hajime-final", "score": 14356}]


def test_build_exam_view_aligns_score_from_recorder_events_jsonl(tmp_path):
    """录像器 reports/runs/<ts>/events.jsonl 中的结构化 exam_result 也能对齐真实结算分，且与 job 日志去重。"""
    import sys

    sys.path.insert(0, str(report._viewer().__file__.rsplit("build_exam_view.py", 1)[0]))
    import build_exam_view

    traces = tmp_path / "work" / "traces"
    seg = traces / "20261217-131055-eafc"
    seg.mkdir(parents=True)
    steps = [
        {
            "seq": 50,
            "t": 1000.0,
            "state": {"page": {"name": "HIF_EXAM"}, "exam": {"score": 27113, "remaining_turns": 1}, "exam_session": {"label": "hajime-final"}},
            "observation": {"page": {"name": "HIF_EXAM"}},
            "decision": {"action": {"kind": "PlayCard", "args": {"slot": 1}}, "source": "bench"},
        }
    ]
    (seg / "steps.jsonl").write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")

    run_dir = tmp_path / "work" / "reports" / "runs" / "20261217-131935"
    run_dir.mkdir(parents=True)
    (run_dir / "events.jsonl").write_text(
        json.dumps({"seq": 186, "t": 1015.0, "kind": "exam_result", "exam": "hajime-final", "result": {"rank": 1, "score": 32392, "passed": True}})
        + "\n",
        encoding="utf-8",
    )

    job_dir = tmp_path / "jobs" / "20261217-131055-eafc"
    job_dir.mkdir(parents=True)
    (job_dir / "events.jsonl").write_text(
        json.dumps({"seq": 1, "t": 100.0, "type": "log", "text": r"Decision log: reports\runs\20261217-131935；trace: traces\20261217-131055-eafc"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )

    data = build_exam_view.build("20261217-131055-eafc", traces)
    assert len(data["exams"]) == 1
    assert data["exams"][0]["final_score"] == 32392
    assert data["exams"][0]["result"]["source"] == "events.jsonl"
