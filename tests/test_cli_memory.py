"""CLI integration tests for the operational-memory commands."""

import json
from pathlib import Path

import pytest

from test_cli import run_cli
from test_cli_workflows import local_project


@pytest.fixture
def failed_test_run(local_project: Path) -> Path:
    """A real test-workflow run that failed (script exits 1)."""
    scripts = local_project / "scripts"
    (scripts / "test.sh").write_text("#!/bin/sh\necho 'boom' >&2\nexit 1\n")
    (scripts / "test.sh").chmod(0o755)
    proc = run_cli(["test", "--env", "dev", "--mode", "apply", "--json"], local_project)
    assert proc.returncode == 1
    return Path(json.loads(proc.stdout)["run"])


class TestLearnAndLifecycle:
    def test_learn_creates_candidate_from_failed_run(self, local_project, failed_test_run):
        proc = run_cli(["learn", "--json"], local_project)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        payload = json.loads(proc.stdout)
        exp_path = Path(payload["data"]["path"])
        assert exp_path.exists()
        assert payload["data"]["id"] == "EXP-0001"
        assert payload["data"]["status"] == "candidate"

    def test_learn_refuses_duplicate(self, local_project, failed_test_run):
        run_cli(["learn", "--json"], local_project)
        # another failing run -> same task, overlapping components
        proc = run_cli(["test", "--env", "dev", "--mode", "apply", "--json"], local_project)
        assert proc.returncode == 1
        proc = run_cli(["learn", "--json"], local_project)
        assert proc.returncode == 3
        assert "EXP-0001" in proc.stdout + proc.stderr

    def test_learn_noise_gate_on_clean_run(self, local_project):
        proc = run_cli(["test", "--env", "dev", "--mode", "apply", "--json"], local_project)
        assert proc.returncode == 0  # clean pass
        proc = run_cli(["learn", "--json"], local_project)
        assert proc.returncode == 3
        assert "nothing durable" in (proc.stdout + proc.stderr)

    def test_verify_promotes_candidate(self, local_project, failed_test_run):
        run_cli(["learn", "--json"], local_project)
        proc = run_cli(["experience", "verify", "EXP-0001", "--json"], local_project)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        content = (local_project / ".ops" / "knowledge" / "experiences" / "EXP-0001.md").read_text()
        assert "status: verified" in content
        assert "verified_at:" in content

    def test_deprecate_records_reason(self, local_project, failed_test_run):
        run_cli(["learn", "--json"], local_project)
        proc = run_cli(["experience", "deprecate", "EXP-0001",
                        "--reason", "superseded", "--json"], local_project)
        assert proc.returncode == 0
        proc = run_cli(["experience", "list", "--json"], local_project)
        entries = json.loads(proc.stdout)["data"]["experiences"]
        assert entries[0]["status"] == "deprecated"

    def test_experience_list_shows_status(self, local_project, failed_test_run):
        run_cli(["learn", "--json"], local_project)
        proc = run_cli(["experience", "list", "--json"], local_project)
        assert proc.returncode == 0
        entries = json.loads(proc.stdout)["data"]["experiences"]
        assert entries and entries[0]["id"] == "EXP-0001"


class TestRecallCLI:
    def test_recall_returns_verified_experience(self, local_project, failed_test_run):
        run_cli(["learn", "--json"], local_project)
        run_cli(["experience", "verify", "EXP-0001", "--json"], local_project)
        proc = run_cli(["recall", "--task", "test", "--env", "dev", "--json"], local_project)
        assert proc.returncode == 0
        results = json.loads(proc.stdout)["data"]["results"]
        assert results and results[0]["id"] == "EXP-0001"
        assert results[0]["trust"] == "verified"

    def test_recall_excludes_candidates_by_default(self, local_project, failed_test_run):
        run_cli(["learn", "--json"], local_project)  # stays candidate
        proc = run_cli(["recall", "--task", "test", "--env", "dev", "--json"], local_project)
        results = json.loads(proc.stdout)["data"]["results"]
        assert results == []

    def test_recall_human_output(self, local_project, failed_test_run):
        run_cli(["learn", "--json"], local_project)
        run_cli(["experience", "verify", "EXP-0001", "--json"], local_project)
        proc = run_cli(["recall", "--task", "test"], local_project)
        assert "EXP-0001" in proc.stdout

    def test_recall_rejects_negative_top(self, local_project, failed_test_run):
        run_cli(["learn", "--json"], local_project)
        run_cli(["experience", "verify", "EXP-0001", "--json"], local_project)
        proc = run_cli(["recall", "--task", "test", "--top", "-1", "--json"], local_project)
        assert proc.returncode == 3
        payload = json.loads(proc.stdout)
        assert payload["ok"] is False
        assert "--top" in payload["error"]

    def test_recall_negative_top_plain_output(self, local_project):
        proc = run_cli(["recall", "--top", "-1"], local_project)
        assert proc.returncode == 3
        assert "--top" in proc.stderr

    def test_recall_zero_top_returns_no_results(self, local_project, failed_test_run):
        run_cli(["learn", "--json"], local_project)
        run_cli(["experience", "verify", "EXP-0001", "--json"], local_project)
        proc = run_cli(["recall", "--task", "test", "--top", "0", "--json"], local_project)
        assert proc.returncode == 0
        assert json.loads(proc.stdout)["data"]["results"] == []


class TestDeployInjectionCLI:
    def _seed_blocking_experience(self, local_project: Path) -> None:
        d = local_project / ".ops" / "knowledge" / "experiences"
        d.mkdir(parents=True, exist_ok=True)
        (d / "EXP-0001.md").write_text(
            "---\nid: EXP-0001\ntitle: blocker\ntask: deploy\n"
            "components: [api]\nenvironments: [dev]\nsymptoms: [deploy broke]\n"
            "tags: []\nseverity: high\nroot_cause: r\nresolution: s\n"
            "verification: []\nprevention: [check first]\n"
            "preflight_checks:\n  - check: 'false'\n    note: always fails\n"
            "status: verified\ncreated: 2026-09-19\nupdated: 2026-09-19\n"
            "verified_at: 2026-09-19\n---\n\nbody"
        )

    def test_deploy_blocked_by_high_severity_preflight(self, local_project):
        self._seed_blocking_experience(local_project)
        proc = run_cli(["deploy", "--env", "dev", "--mode", "apply", "--json"], local_project)
        assert proc.returncode == 2
        payload = json.loads(proc.stdout)
        assert "EXP-0001" in payload["data"]["blocked"]
        assert not (local_project / ".deploy-ran-marker").exists()

    def test_deploy_accept_risks_proceeds(self, local_project):
        self._seed_blocking_experience(local_project)
        proc = run_cli(["deploy", "--env", "dev", "--mode", "apply",
                        "--accept-risks", "--json"], local_project)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert (local_project / ".deploy-ran-marker").exists()

    def test_deploy_plan_reports_risk(self, local_project):
        self._seed_blocking_experience(local_project)
        proc = run_cli(["deploy", "--env", "dev", "--json"], local_project)
        assert proc.returncode == 0
        payload = json.loads(proc.stdout)
        risks = payload["data"]["plan"]["known_risks"]
        assert any(r["id"] == "EXP-0001" for r in risks)
        assert payload["data"]["preflight"][0]["status"] == "FAIL"


class TestExperienceGroupJsonFlag:
    def test_group_json_emits_json(self, local_project):
        proc = run_cli(["experience", "--json", "list"], local_project)
        data = json.loads(proc.stdout)
        assert data["ok"] is True and "experiences" in data["data"]


class TestExperienceProjectDirPosition:
    """--project-dir works on either side of the experience subcommand."""

    def test_before_and_after_the_subcommand_agree(
        self, local_project: Path, failed_test_run: Path, tmp_path: Path
    ):
        run_cli(["learn", "--json"], local_project)  # EXP-0001 lives in the project
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        before = run_cli(
            ["experience", "--project-dir", str(local_project), "list", "--json"], elsewhere)
        after = run_cli(
            ["experience", "list", "--project-dir", str(local_project), "--json"], elsewhere)
        assert before.returncode == 0, before.stdout + before.stderr
        assert after.returncode == 0, after.stdout + after.stderr

        def ids(proc):
            return [entry["id"] for entry in json.loads(proc.stdout)["data"]["experiences"]]

        assert ids(before) == ["EXP-0001"]
        assert ids(after) == ids(before)

    def test_default_is_still_the_current_directory(self, local_project: Path, failed_test_run: Path):
        run_cli(["learn", "--json"], local_project)
        proc = run_cli(["experience", "list", "--json"], local_project)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert [e["id"] for e in json.loads(proc.stdout)["data"]["experiences"]] == ["EXP-0001"]
