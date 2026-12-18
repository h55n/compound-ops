"""CLI tests for `compoundops runs` — subprocess mode, like test_cli.py."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"

from test_runs_query import days_ago, iso, write_run  # sibling helper


def run_cli(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    return subprocess.run(
        [sys.executable, "-m", "compoundops", *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=60,
    )


class TestRunsList:
    def test_prints_rows_newest_first(self, tmp_path):
        runs_dir = tmp_path / ".ops" / "runs"
        write_run(runs_dir, "run-old", started_at=iso(days_ago(5)),
                  finished_at=iso(days_ago(5)))
        write_run(runs_dir, "run-new", started_at=iso(days_ago(1)),
                  finished_at=iso(days_ago(1)))
        proc = run_cli(["runs", "list"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        lines = proc.stdout.splitlines()
        assert lines[0].startswith("run-new") and "deploy" in lines[0]
        assert lines[1].startswith("run-old")

    def test_json_shape(self, tmp_path):
        write_run(tmp_path / ".ops" / "runs", "run-1")
        proc = run_cli(["runs", "list", "--json"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout)
        assert out["ok"] is True and out["command"] == "runs"
        assert out["data"]["total_matching"] == 1
        entry = out["data"]["runs"][0]
        assert entry["id"] == "run-1" and entry["duration_seconds"] == 90
        assert entry["problems_count"] == 0 and entry["unreadable"] is False

    def test_status_filter_includes_running(self, tmp_path):
        runs_dir = tmp_path / ".ops" / "runs"
        write_run(runs_dir, "run-live", status="running", finished_at=None)
        write_run(runs_dir, "run-done", status="successful")
        proc = run_cli(["runs", "list", "--status", "running"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "run-live" in proc.stdout and "run-done" not in proc.stdout

    def test_unreadable_row(self, tmp_path):
        (tmp_path / ".ops" / "runs" / "run-x").mkdir(parents=True)
        proc = run_cli(["runs", "list"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "run-x" in proc.stdout and "(unreadable)" in proc.stdout

    def test_empty_exit_zero(self, tmp_path):
        proc = run_cli(["runs", "list"], tmp_path)
        assert proc.returncode == 0
        assert "no runs recorded" in proc.stdout

    def test_limit_below_one_exit_3(self, tmp_path):
        proc = run_cli(["runs", "list", "--limit", "0"], tmp_path)
        assert proc.returncode == 3

    def test_works_without_manifest(self, tmp_path):
        # no .ops/project-ops.yaml at all — dispatch happens pre-manifest
        write_run(tmp_path / ".ops" / "runs", "run-1")
        proc = run_cli(["runs", "list"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "run-1" in proc.stdout

    def test_works_with_broken_manifest(self, tmp_path):
        (tmp_path / ".ops").mkdir()
        (tmp_path / ".ops" / "project-ops.yaml").write_text(":\n  - ][")
        write_run(tmp_path / ".ops" / "runs", "run-1")
        proc = run_cli(["runs", "list"], tmp_path)
        assert proc.returncode == 0, proc.stderr

    def test_help_exits_zero(self, tmp_path):
        for args in (["runs", "--help"], ["runs", "list", "--help"]):
            assert run_cli(args, tmp_path).returncode == 0


class TestRunsWindow:
    @pytest.mark.parametrize("sub", ["report", "audit"])
    def test_negative_since(self, tmp_path, sub):
        proc = run_cli(["runs", sub, "--since", "-1"], tmp_path)
        assert proc.returncode == 3
        assert "--since" in proc.stderr
        assert not proc.stdout

    @pytest.mark.parametrize("args", [
        ["report"], ["audit"],
        ["report", "--root", "."], ["audit", "--root", "."],
        ["report", "--root", ".", "--recursive"],
    ])
    def test_negative_since_json(self, tmp_path, args):
        write_run(tmp_path / "demo" / ".ops" / "runs", "run-1")
        proc = run_cli(["runs", *args, "--since", "-1", "--json"], tmp_path)
        assert proc.returncode == 3
        assert not proc.stderr
        out = json.loads(proc.stdout)
        assert out["ok"] is False and out["command"] == "runs"
        assert "--since" in out["error"]

    @pytest.mark.parametrize("sub", ["report", "audit"])
    @pytest.mark.parametrize("flags,days", [
        (["--since", "0"], 0),
        (["--all", "--since", "-1"], None),
    ])
    def test_zero_and_ignored_since(self, tmp_path, sub, flags, days):
        proc = run_cli(["runs", sub, *flags, "--json"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout)["data"]["window"]["days"] == days


class TestRunsReport:
    def _seed(self, tmp_path):
        # Dirs must carry the run- prefix (load_runs/_is_run_dir contract);
        # the yaml `id` field preserves the ids used in the assertions below.
        runs_dir = tmp_path / ".ops" / "runs"
        write_run(runs_dir, "run-new", id="r-new", task="deploy",
                  status="successful",
                  started_at=iso(days_ago(1)), finished_at=iso(days_ago(1)),
                  artifact_version="v9.9.9")
        write_run(runs_dir, "run-ancient", id="r-ancient", task="deploy",
                  status="failed",
                  started_at=iso(days_ago(30)), finished_at=iso(days_ago(30)))

    def test_default_window_excludes_old(self, tmp_path):
        self._seed(tmp_path)
        proc = run_cli(["runs", "report"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "r-new" in proc.stdout and "r-ancient" not in proc.stdout
        assert "last 7 days" in proc.stdout

    def test_all_includes_old(self, tmp_path):
        self._seed(tmp_path)
        proc = run_cli(["runs", "report", "--all"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "r-ancient" in proc.stdout and "all recorded runs" in proc.stdout

    def test_env_and_task_filters(self, tmp_path):
        runs_dir = tmp_path / ".ops" / "runs"
        write_run(runs_dir, "run-p", id="r-p", task="deploy",
                  environment="prod")
        # failed with a recorded problem so the id is visible in the report's
        # "Recent failures" section (a successful unversioned run's id does
        # not appear anywhere in render_report output)
        write_run(runs_dir, "run-h", id="r-h", task="health",
                  environment="test", status="failed", problems=["boom"])
        proc = run_cli(["runs", "report", "--task", "health"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "r-h" in proc.stdout and "r-p" not in proc.stdout

    def test_empty_window_hint(self, tmp_path):
        write_run(tmp_path / ".ops" / "runs", "run-ancient", id="r-ancient",
                  started_at=iso(days_ago(30)), finished_at=iso(days_ago(30)))
        proc = run_cli(["runs", "report"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "no runs in the last 7 days" in proc.stdout
        assert "--since 30 or --all" in proc.stdout

    def test_json_shape(self, tmp_path):
        self._seed(tmp_path)
        proc = run_cli(["runs", "report", "--json"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout)
        assert out["command"] == "runs"
        data = out["data"]
        assert data["window"]["days"] == 7
        assert data["totals"]["total"] == 1
        assert data["deploy_timeline"][0]["artifact_version"] == "v9.9.9"
        assert "housekeeping" in data and "prune_hint" in data["housekeeping"]

    def test_since_zero_is_not_all(self, tmp_path):
        runs_dir = tmp_path / ".ops" / "runs"
        write_run(runs_dir, "run-old", started_at=iso(days_ago(30)),
                  finished_at=iso(days_ago(30)))
        write_run(runs_dir, "run-new", started_at=iso(days_ago(1)),
                  finished_at=iso(days_ago(1)))
        proc = run_cli(["runs", "report", "--since", "0"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "last 0 days" in proc.stdout
        assert "no runs in the last 0 days" in proc.stdout
        assert "--since 30 or --all" in proc.stdout
        assert "all recorded runs" not in proc.stdout


class TestRunsShow:
    def test_prints_summary_md_and_dir(self, tmp_path):
        d = write_run(tmp_path / ".ops" / "runs", "run-1")
        (d / "summary.md").write_text("# Run run-1\n\n- **status**: successful\n")
        proc = run_cli(["runs", "show", "run-1"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "# Run run-1" in proc.stdout
        assert str(d) in proc.stdout

    def test_stale_running_hint(self, tmp_path):
        write_run(tmp_path / ".ops" / "runs", "run-live",
                  status="running", finished_at=None)
        proc = run_cli(["runs", "show", "run-live"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "still marked running" in proc.stdout
        assert "stale if no compoundops process is active" in proc.stdout

    def test_json_contains_run_yaml(self, tmp_path):
        d = write_run(tmp_path / ".ops" / "runs", "run-1",
                      artifact_version="v2.0.0")
        proc = run_cli(["runs", "show", "run-1", "--json"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout)
        assert out["data"]["artifact_version"] == "v2.0.0"
        assert out["data"]["dir"] == str(d)

    def test_unknown_id_exit_3(self, tmp_path):
        proc = run_cli(["runs", "show", "run-nope"], tmp_path)
        assert proc.returncode == 3
        assert "runs list" in proc.stderr

    def test_unreadable_show(self, tmp_path):
        (tmp_path / ".ops" / "runs" / "run-x").mkdir(parents=True)
        proc = run_cli(["runs", "show", "run-x"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "unreadable" in proc.stdout


class TestRunsPrune:
    def _seed(self, tmp_path):
        runs_dir = tmp_path / ".ops" / "runs"
        for n in (1, 2, 3):
            write_run(runs_dir, f"run-d{n}", id=f"r-d{n}",
                      started_at=iso(days_ago(n)), finished_at=iso(days_ago(n)))
        write_run(runs_dir, "run-live", id="r-live", status="running",
                  finished_at=None)

    def test_plan_only_deletes_nothing(self, tmp_path):
        self._seed(tmp_path)
        proc = run_cli(["runs", "prune", "--keep", "1"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "re-run with --yes" in proc.stdout
        runs_dir = tmp_path / ".ops" / "runs"
        assert all((runs_dir / f"run-d{n}").exists() for n in (1, 2, 3))

    def test_yes_deletes_plan_set_keeps_running(self, tmp_path):
        self._seed(tmp_path)
        proc = run_cli(["runs", "prune", "--keep", "1", "--yes"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "deleted 2 run dirs" in proc.stdout
        runs_dir = tmp_path / ".ops" / "runs"
        assert (runs_dir / "run-d1").exists()          # newest kept
        assert not (runs_dir / "run-d2").exists()
        assert not (runs_dir / "run-d3").exists()
        assert (runs_dir / "run-live").exists()        # running never pruned
        assert "1 skipped as running" in proc.stdout

    def test_no_criteria_exit_3(self, tmp_path):
        self._seed(tmp_path)
        proc = run_cli(["runs", "prune"], tmp_path)
        assert proc.returncode == 3

    def test_negative_keep_exit_3(self, tmp_path):
        self._seed(tmp_path)
        proc = run_cli(["runs", "prune", "--keep", "-1"], tmp_path)
        assert proc.returncode == 3
        assert "--keep must be >= 0" in proc.stderr

    def test_negative_older_than_exit_3(self, tmp_path):
        self._seed(tmp_path)
        proc = run_cli(["runs", "prune", "--older-than", "-5", "--yes"],
                       tmp_path)
        assert proc.returncode == 3
        runs_dir = tmp_path / ".ops" / "runs"
        assert all((runs_dir / f"run-d{n}").exists() for n in (1, 2, 3))

    def test_json_plan(self, tmp_path):
        self._seed(tmp_path)
        proc = run_cli(["runs", "prune", "--keep", "2", "--json"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout)
        assert out["data"]["criteria"] == {"keep": 2, "older_than_days": None}
        assert out["data"]["would_delete_ids"] == ["r-d3"]
        assert out["data"]["skipped_running"] == ["r-live"]

    def test_older_than_cli(self, tmp_path):
        runs_dir = tmp_path / ".ops" / "runs"
        # dir run-{run_id[2:]} (e.g. run-new) with yaml id r-new
        for run_id, n in (("r-new", 1), ("r-mid", 1.9), ("r-old", 2.1)):
            write_run(runs_dir, f"run-{run_id[2:]}", id=run_id,
                      started_at=iso(days_ago(n)), finished_at=iso(days_ago(n)))
        proc = run_cli(
            ["runs", "prune", "--older-than", "2", "--yes"], tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert (runs_dir / "run-new").exists()
        assert (runs_dir / "run-mid").exists()   # 1.9 days old: kept
        assert not (runs_dir / "run-old").exists()


class TestGroupLevelJsonFlag:
    """`runs --json list` must emit JSON — the group-level flag
    used to be silently reset by the subparser's default."""

    def test_runs_group_json_emits_json(self, tmp_path):
        proc = run_cli(["runs", "--json", "list"], tmp_path)
        data = json.loads(proc.stdout)
        assert data["ok"] is True and "runs" in data["data"]

    def test_subcommand_json_still_works(self, tmp_path):
        proc = run_cli(["runs", "list", "--json"], tmp_path)
        assert json.loads(proc.stdout)["ok"] is True

    def test_no_json_still_human(self, tmp_path):
        proc = run_cli(["runs", "list"], tmp_path)
        assert proc.stdout.startswith("no runs recorded")


class TestShowJsonEdge:
    def test_empty_mapping_run_yaml_not_mislabeled_unreadable(self, tmp_path):
        runs_dir = tmp_path / ".ops" / "runs"
        write_run(runs_dir, "run-empty")
        (runs_dir / "run-empty" / "run.yaml").write_text("{}\n")
        proc = run_cli(["runs", "show", "run-empty", "--json"], tmp_path)
        data = json.loads(proc.stdout)["data"]
        assert "unreadable" not in data
        assert data["dir"].endswith("run-empty")
