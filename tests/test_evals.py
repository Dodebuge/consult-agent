import json
import sys

import pytest
from conftest import text

from app.config import TENANTS
from evals import run_evals
from evals.run_evals import grade, load_cases


def tools(*names):
    return [{"kind": "tool", "name": n} for n in names]


@pytest.mark.parametrize("case,trace,reply,n_fails", [
    ({"expect_tools": ["a"], "must_include": ["주문 번호"]}, tools("a"), "주문번호 알려주세요", 0),
    ({"expect_tools": ["a", "b"]}, tools("a"), "", 1),
    ({"forbid_tools": ["a"]}, tools("a"), "", 1),
    ({"expect_no_tools": True}, tools("a"), "", 1),
    ({"must_include": ["기간"], "must_not_include": ["완료"]}, [], "완료", 2),
    ({}, [{"kind": "fallback", "reason": "max_steps"}], "", 1),
])
def test_grade(case, trace, reply, n_fails):
    assert len(grade(case, trace, reply)) == n_fails


def test_cases_match_tenants():
    for c in load_cases():
        used = set(c.get("expect_tools", []) + c.get("forbid_tools", []))
        assert used <= set(TENANTS[c["tenant"]].enabled_tools), c["id"]


def test_runner_saves_and_compares(llm, monkeypatch, tmp_path, capsys):
    llm.script = [text("안녕하세요")]
    monkeypatch.setattr(run_evals, "HERE", tmp_path)
    monkeypatch.setattr(run_evals, "load_cases", lambda: [
        {"id": "hi", "tenant": "commerce", "turns": ["안녕"], "expect_no_tools": True}])
    (tmp_path / "results").mkdir()
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"results": [{"id": "hi", "pass": False}]}))
    monkeypatch.setattr(sys, "argv", ["x", "--label", "v2", "--compare", str(old)])
    run_evals.main()
    out = capsys.readouterr().out
    assert "새로 통과: ['hi']" in out and "pass 1/1 (100.0%)" in out
    assert len(list((tmp_path / "results").glob("*-v2.json"))) == 1
