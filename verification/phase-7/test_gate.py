"""The gate with real OpenTofu and real Git. The changed thing is a harmless built-in resource."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).parents[2]
pytestmark = pytest.mark.skipif(not shutil.which("tofu"), reason="needs tofu")


@pytest.fixture
def place(tmp_path: pathlib.Path) -> pathlib.Path:
    (tmp_path / "small").mkdir()
    shutil.copy(ROOT / "infra/tofu/gate.py", tmp_path)
    write(tmp_path, "one")
    (tmp_path / ".gitignore").write_text("*.plan\n.terraform\n*.tfstate*\n", encoding="utf-8")
    git(tmp_path, "init", "-q", "-b", "main")
    commit(tmp_path)
    subprocess.run(["tofu", "init"], cwd=tmp_path / "small", check=True, capture_output=True)
    return tmp_path


def write(place: pathlib.Path, value: str, count: int = 1) -> None:
    (place / "small/main.tf").write_text(
        f'resource "terraform_data" "x" {{\n  count = {count}\n  input = "{value}"\n}}\n', encoding="utf-8"
    )


def git(place: pathlib.Path, *command: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=none", *command], cwd=place, check=True, capture_output=True)


def commit(place: pathlib.Path) -> None:
    git(place, "add", "-A")
    git(place, "commit", "-qm", "x")


def gate(place: pathlib.Path, action: str) -> tuple[int, str]:
    run = subprocess.run(
        [sys.executable, "gate.py", action, "small", "--branch", "main"], cwd=place, capture_output=True, text=True, check=False
    )
    return run.returncode, run.stdout + run.stderr


def test_only_the_approved_plan_is_applied(place: pathlib.Path) -> None:
    assert gate(place, "apply") == (1, "refused: there is no saved plan\n")
    assert gate(place, "plan")[0] == 0
    assert "holds no approved plan" in gate(place, "apply")[1]  # planned, but nobody merged it
    commit(place)
    code, text = gate(place, "apply")
    assert code == 0, text
    assert gate(place, "apply")[1] == "refused: there is no saved plan\n"  # an approval works once


def test_a_new_plan_needs_a_new_approval(place: pathlib.Path) -> None:
    gate(place, "plan")
    commit(place)
    write(place, "two")
    subprocess.run(["tofu", "plan", "-out=change.plan"], cwd=place / "small", check=True, capture_output=True)
    assert "not the plan that was approved" in gate(place, "apply")[1]


def test_a_changed_plan_file_is_refused(place: pathlib.Path) -> None:
    gate(place, "plan")
    commit(place)
    with (place / "small/change.plan").open("ab") as file:
        file.write(b"x")
    assert "not the plan that was approved" in gate(place, "apply")[1]


def test_deleting_is_never_automatic(place: pathlib.Path) -> None:
    gate(place, "plan")
    commit(place)
    assert gate(place, "apply")[0] == 0
    write(place, "one", 0)
    gate(place, "plan")
    commit(place)
    assert "deletes something" in gate(place, "apply")[1]
