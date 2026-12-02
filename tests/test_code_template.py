from __future__ import annotations

from zgent.tasks.code import CodeTemplate
from zgent.tasks.models import Task
from zgent.workspace import Workspace

REPORT = (
    "## 仓库理解\n这里是一个小仓库。\n"
    "## 定位\na.py 的实现与预期不符。\n"
    "## 修改方案\n1. 调整 a.py 的返回值。\n"
    "## 验证\npython -m pytest -q\n"
    "## 风险与未决\n无。\n"
    + "补充说明。" * 60
)


def _task(tmp_path, *, write_files: bool) -> tuple[Task, CodeTemplate]:
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    workspace = Workspace(tmp_path)
    spec = CodeTemplate.build_spec(
        "修一下 a.py",
        test_command="python -m pytest -q",
        min_files=1,
        write_files=write_files,
    )
    task = Task(id="t1", spec=spec)
    task.proposal = {
        "summary": "小仓库",
        "findings": [{"file": "a.py", "issue": "返回值不对"}],
        "changes": [{"file": "a.py", "description": "改返回值"}],
    }
    task.investigation = [{"tool": "read_file", "ok": True, "args": {"path": "a.py"}}]
    return task, CodeTemplate(workspace)


def test_build_spec_records_verification_and_stage(tmp_path):
    spec = CodeTemplate.build_spec("修一下", test_command="pytest -q", write_files=False)
    assert any(item.startswith("验证命令：") for item in spec.constraints)
    assert "快照指纹前后一致" in spec.acceptance

    exec_spec = CodeTemplate.build_spec("修一下", test_command="pytest -q", write_files=True)
    assert any("执行阶段" in item for item in exec_spec.constraints)
    assert "验证命令通过" in exec_spec.acceptance


def test_check_passes_for_complete_execution(tmp_path):
    task, template = _task(tmp_path, write_files=True)
    task.execution = {
        "attempts": 1,
        "diff_ok": True,
        "changed_files": ["a.py"],
        "write_guard_ok": True,
        "test_ok": True,
        "test_detail": "退出码 0",
    }

    checks = {item["name"]: item["passed"] for item in template.check(task, REPORT)}

    assert checks["plan_length"] is True
    assert checks["has_changes"] is True
    assert checks["files_exist"] is True
    assert checks["investigated"] is True
    assert checks["patch_applied"] is True
    assert checks["write_guard"] is True
    assert checks["tests_passed"] is True
    assert checks["no_placeholders"] is True


def test_check_flags_missing_file_and_failed_tests(tmp_path):
    task, template = _task(tmp_path, write_files=True)
    task.proposal["changes"] = [{"file": "missing.py", "description": "改不存在"}]
    task.execution = {"diff_ok": False, "changed_files": [], "write_guard_ok": False, "test_ok": False}

    checks = {item["name"]: item["passed"] for item in template.check(task, REPORT)}

    assert checks["files_exist"] is False
    assert checks["patch_applied"] is False
    assert checks["tests_passed"] is False


def test_readonly_mode_requires_unchanged_snapshot(tmp_path):
    task, template = _task(tmp_path, write_files=False)
    task.repo = {"readonly_ok": False}
    checks = {item["name"]: item["passed"] for item in template.check(task, REPORT)}
    assert checks["readonly_untouched"] is False

    task.repo = {"readonly_ok": True}
    checks = {item["name"]: item["passed"] for item in template.check(task, REPORT)}
    assert checks["readonly_untouched"] is True


def test_render_plan_contains_sections(tmp_path):
    task, template = _task(tmp_path, write_files=True)
    task.execution = {"attempts": 1, "changed_files": ["a.py"], "test_ok": True, "sandbox": "local"}
    plan = template.render_plan(task)
    for section in ("## 仓库理解", "## 定位", "## 修改方案", "## 验证", "## 风险与未决", "## 执行结果"):
        assert section in plan
