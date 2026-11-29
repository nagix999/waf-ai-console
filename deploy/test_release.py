"""Offline orchestration tests. No GitHub requests or real Docker mutations."""
from argparse import Namespace
from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from deploy import release, redeploy
from deploy.automation.common import DeployError
from deploy.github_upload import Git, UploadError
from deploy.test_redeploy import fixture


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.args = Namespace(project=None, file=None, env_file=None, git_dir=None,
                              remote="origin", tag=None, message="Synthetic release",
                              author_name=None, author_email=None)

    def operation(self, stopped=()):
        operation = release.Release(self.args)
        operation.git = object()
        operation.head = "a" * 40
        operation.selected, operation.snapshot = [], {}
        operation.repository = "synthetic/waf"
        operation.docker.model, operation.docker.rows = fixture()
        for name in stopped:
            operation.docker.rows[name]["State"].update(Running=False, Status="exited")
        operation.docker.project = "waf-test"
        operation.original_model = deepcopy(operation.docker.model)
        operation.original_ids = {name: row["Id"] for name, row in operation.docker.rows.items()}
        operation.original_lifecycle = redeploy.lifecycle_snapshot(operation.docker.rows)
        operation.original_project = operation.docker.project
        return operation

    def test_order_and_published_commit_build_context(self):
        operation = self.operation()
        events = []
        source = self.root / "immutable-source"
        def upload(*args):
            self.assertEqual(args[2], "main")
            events.append("push")
            return "b" * 40
        def export(git, commit, directory):
            self.assertEqual(commit, "b" * 40)
            events.append("archive")
            return source
        operation.docker.discover = lambda: events.append("docker-recheck")
        operation.docker.deploy = lambda source_root: events.append(("deploy", source_root))
        with patch.object(release, "ROOT", self.root), patch.object(release, "upload", upload), \
             patch.object(release, "export_commit", export), redirect_stdout(io.StringIO()):
            operation.execute()
        self.assertEqual(events, ["push", "archive", "docker-recheck", ("deploy", source)])
        state = json.loads((operation.directory / "state.json").read_text())
        self.assertEqual(state["phase"], "전체 완료")
        self.assertEqual(state["commit"], "b" * 40)

    def test_push_failure_never_builds_or_deploys(self):
        operation = self.operation()
        with patch.object(release, "ROOT", self.root), patch.object(release, "upload", side_effect=UploadError("synthetic rejection")), \
             patch.object(release, "export_commit") as export, patch.object(operation.docker, "deploy") as deploy, redirect_stdout(io.StringIO()):
            with self.assertRaises(UploadError):
                operation.execute()
        export.assert_not_called()
        deploy.assert_not_called()

    def test_stopped_existing_services_deploy_only_after_successful_push(self):
        for stopped in (("worker",), ("api", "frontend"), (*redeploy.BACKENDS, "frontend")):
            with self.subTest(stopped=stopped):
                operation = self.operation(stopped)
                events = []
                before = deepcopy(operation.docker.rows)
                source = self.root / "immutable-source"

                def upload(*args):
                    self.assertEqual(operation.docker.rows, before)
                    events.append("push")
                    return "b" * 40

                operation.docker.discover = lambda: events.append("docker-recheck")
                operation.docker.deploy = lambda source_root: events.append(("deploy", source_root))
                with patch.object(release, "ROOT", self.root), patch.object(release, "upload", upload), \
                     patch.object(release, "export_commit", return_value=source), \
                     patch.object(operation.docker, "run") as docker_run, redirect_stdout(io.StringIO()):
                    operation.execute()
                self.assertEqual(events, ["push", "docker-recheck", ("deploy", source)])
                docker_run.assert_not_called()

    def test_stopped_services_are_not_started_when_push_fails(self):
        operation = self.operation((*redeploy.BACKENDS, "frontend"))
        before = deepcopy(operation.docker.rows)
        with patch.object(release, "ROOT", self.root), \
             patch.object(release, "upload", side_effect=UploadError("synthetic rejection")), \
             patch.object(release, "export_commit") as export, \
             patch.object(operation.docker, "discover") as discover, \
             patch.object(operation.docker, "deploy") as deploy, \
             patch.object(operation.docker, "run") as docker_run, redirect_stdout(io.StringIO()):
            with self.assertRaises(UploadError):
                operation.execute()
        self.assertEqual(operation.docker.rows, before)
        export.assert_not_called()
        discover.assert_not_called()
        deploy.assert_not_called()
        docker_run.assert_not_called()

    def test_stopped_services_pass_check_without_starting_or_publishing(self):
        model, rows = fixture()
        for row in rows.values():
            row["State"].update(Running=False, Status="exited")
        before = deepcopy(rows)

        def discover(docker):
            docker.model, docker.rows = deepcopy(model), deepcopy(rows)
            docker.project = "waf-test"

        with patch.object(release, "ROOT", self.root), patch.object(release, "Git") as git_type, \
             patch.object(release, "validate_remote", return_value="synthetic/waf"), \
             patch.object(release.Redeploy, "discover", discover), \
             patch.object(release.Redeploy, "deploy") as deploy, \
             patch.object(release.Redeploy, "run") as docker_run, \
             patch.object(release, "upload") as upload, redirect_stdout(io.StringIO()):
            git = git_type.return_value
            git.text.side_effect = ["feature/synthetic", "a" * 40]
            git.changes.return_value = ([], [])
            git.snapshot.return_value = {}
            self.assertEqual(release.main(["--check"]), 0)
        self.assertEqual(rows, before)
        deploy.assert_not_called()
        docker_run.assert_not_called()
        upload.assert_not_called()
        git.call.assert_not_called()
        git.prepare_identity.assert_called_once()
        git.contribution_notice.assert_called_once_with("origin", "main")
        self.assertFalse((self.root / ".local-deploy").exists())

    def test_prepare_records_stopped_container_lifecycle(self):
        operation = self.operation(("api", "worker"))
        expected = redeploy.lifecycle_snapshot(operation.docker.rows)
        del operation.original_lifecycle
        with patch.object(release, "Git") as git_type, \
             patch.object(release, "validate_remote", return_value="synthetic/waf"), \
             patch.object(operation.docker, "discover"), redirect_stdout(io.StringIO()):
            git = git_type.return_value
            git.text.side_effect = ["feature/synthetic", "a" * 40]
            git.changes.return_value = ([], [])
            git.snapshot.return_value = {}
            operation.prepare()
        self.assertEqual(operation.original_lifecycle, expected)
        git.prepare_identity.assert_called_once_with(self.args)
        git.contribution_notice.assert_called_once_with("origin", "main")

    def test_deploy_check_passes_explicit_identity_to_shared_git_preflight(self):
        model, rows = fixture()

        def discover(docker):
            docker.model, docker.rows = deepcopy(model), deepcopy(rows)
            docker.project = "waf-test"

        with patch.object(release, "ROOT", self.root), patch.object(release, "Git") as git_type, \
             patch.object(release, "validate_remote", return_value="synthetic/waf"), \
             patch.object(release.Redeploy, "discover", discover), \
             patch.object(release.Release, "execute") as execute, redirect_stdout(io.StringIO()):
            git = git_type.return_value
            git.text.side_effect = ["feature/synthetic", "a" * 40]
            git.changes.return_value, git.snapshot.return_value = ([], []), {}
            self.assertEqual(release.main(["--check", "--author-name", "Release Author",
                                           "--author-email", "release@example.invalid"]), 0)
        identity_args = git.prepare_identity.call_args.args[0]
        self.assertEqual(identity_args.author_name, "Release Author")
        self.assertEqual(identity_args.author_email, "release@example.invalid")
        git.prepare_identity.assert_called_once()
        git.contribution_notice.assert_called_once_with("origin", "main")
        execute.assert_not_called()
        git.call.assert_not_called()

    def test_invalid_identity_stops_before_docker_discovery_or_publication(self):
        with patch.object(release, "Git") as git_type, \
             patch.object(release, "validate_remote", return_value="synthetic/waf"), \
             patch.object(release.Redeploy, "discover") as discover, \
             patch.object(release.Release, "execute") as execute, \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            git_type.return_value.prepare_identity.side_effect = UploadError("Synthetic identity error")
            self.assertEqual(release.main(["--check", "--author-email", "release@example.invalid"]), 1)
        discover.assert_not_called()
        execute.assert_not_called()

    def test_changed_docker_target_after_push_refuses_deploy(self):
        operation = self.operation()
        def changed():
            operation.docker.rows["api"]["Id"] = "replacement-container"
        with patch.object(release, "ROOT", self.root), patch.object(release, "upload", return_value="b" * 40), \
             patch.object(release, "export_commit", return_value=self.root), \
             patch.object(operation.docker, "discover", changed), patch.object(operation.docker, "deploy") as deploy, redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(UploadError, "Docker 대상"):
                operation.execute()
        deploy.assert_not_called()
        self.assertEqual(operation.commit, "b" * 40)

    def test_changed_lifecycle_with_same_id_after_push_refuses_deploy(self):
        for was_running in (True, False):
            with self.subTest(was_running=was_running):
                operation = self.operation(() if was_running else ("api",))
                original_ids = dict(operation.original_ids)

                def changed():
                    operation.docker.rows["api"]["State"].update(
                        Running=not was_running, Status="exited" if was_running else "running")

                with patch.object(release, "ROOT", self.root), \
                     patch.object(release, "upload", return_value="b" * 40), \
                     patch.object(release, "export_commit", return_value=self.root), \
                     patch.object(operation.docker, "discover", changed), \
                     patch.object(operation.docker, "deploy") as deploy, redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex(UploadError, "Docker 서비스 상태"):
                        operation.execute()
                self.assertEqual({name: row["Id"] for name, row in operation.docker.rows.items()}, original_ids)
                deploy.assert_not_called()
                self.assertEqual(operation.commit, "b" * 40)

    def test_deploy_failure_retains_published_commit_and_no_second_push(self):
        operation = self.operation()
        with patch.object(release, "ROOT", self.root), patch.object(release, "upload", return_value="b" * 40) as upload, \
             patch.object(release, "export_commit", return_value=self.root), patch.object(operation.docker, "discover"), \
             patch.object(operation.docker, "deploy", side_effect=DeployError("synthetic build failure")), redirect_stdout(io.StringIO()):
            with self.assertRaises(DeployError):
                operation.execute()
        upload.assert_called_once()
        state = json.loads((operation.directory / "state.json").read_text())
        self.assertEqual(state["commit"], "b" * 40)
        self.assertEqual(state["phase"], "Docker 재배포 중")

    def test_check_mode_does_not_create_lock_or_mutate(self):
        with patch.object(release, "ROOT", self.root), patch.object(release.Release, "prepare") as prepare, \
             patch.object(release.Release, "execute") as execute, redirect_stdout(io.StringIO()):
            self.assertEqual(release.main(["--check"]), 0)
        prepare.assert_called_once()
        execute.assert_not_called()
        self.assertFalse((self.root / ".local-deploy").exists())

    def test_preflight_failure_stops_before_execute(self):
        with patch.object(release, "ROOT", self.root), patch.object(release.Release, "prepare", side_effect=DeployError("missing env")), \
             patch.object(release.Release, "execute") as execute, redirect_stderr(io.StringIO()):
            self.assertEqual(release.main(["--yes"]), 1)
        execute.assert_not_called()

    def test_default_target_main_and_single_confirmation(self):
        def prepare(operation):
            operation.repository = "synthetic/waf"
        with patch.object(release, "ROOT", self.root), patch.object(release.Release, "prepare", prepare), \
             patch.object(release.Release, "execute") as execute, patch("sys.stdin.isatty", return_value=True), \
             patch("builtins.input", return_value="synthetic/waf:main") as confirmation, redirect_stdout(io.StringIO()):
            self.assertEqual(release.main([]), 0)
        confirmation.assert_called_once()
        execute.assert_called_once()

    def test_cancel_never_uploads_or_deploys(self):
        def prepare(operation):
            operation.repository = "synthetic/waf"
        with patch.object(release, "ROOT", self.root), patch.object(release.Release, "prepare", prepare), \
             patch.object(release.Release, "execute") as execute, patch("sys.stdin.isatty", return_value=True), \
             patch("builtins.input", return_value="no"), redirect_stdout(io.StringIO()):
            self.assertEqual(release.main([]), 0)
        execute.assert_not_called()

    def test_docker_builds_from_explicit_snapshot(self):
        model, _ = fixture()
        result = redeploy.target_model(model, "test", "stamp", self.root / "commit-source")
        for service in result["services"].values():
            self.assertEqual(service["build"]["context"], str(self.root / "commit-source"))


class ArchiveTests(unittest.TestCase):
    def test_archive_uses_commit_not_dirty_worktree_or_ignored_env(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            repo = base / "repo"
            repo.mkdir()
            def raw(*args):
                return subprocess.check_output(["git", "-C", str(repo), *args], stderr=subprocess.DEVNULL).decode().strip()
            raw("init", "-b", "main")
            raw("config", "user.name", "Synthetic test")
            raw("config", "user.email", "test@example.invalid")
            raw("config", "commit.gpgsign", "false")
            raw("config", "core.hooksPath", "/dev/null")
            for name in (".dockerignore", "backend/Dockerfile", "frontend/Dockerfile", "deploy/redeploy_db.py"):
                target = repo / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("committed synthetic content")
            raw("add", ".")
            raw("commit", "-m", "Synthetic sources")
            git = Git(repo)
            commit = git.text("rev-parse", "HEAD")
            (repo / "backend/Dockerfile").write_text("unpublished modification")
            (repo / ".env").write_text("SYNTHETIC_ONLY=not_for_build")
            output = base / "output"
            output.mkdir(mode=0o700)
            source = release.export_commit(git, commit, output)
            self.assertEqual((source / "backend/Dockerfile").read_text(), "committed synthetic content")
            self.assertFalse((source / ".env").exists())
            self.assertEqual((source / "backend/Dockerfile").stat().st_mode & 0o777, 0o644)

    def test_archive_refuses_escape_and_symlink(self):
        for name, kind in (("../escape", tarfile.REGTYPE), ("link", tarfile.SYMTYPE)):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                target = Path(temp)
                class FakeGit:
                    def call(self, *args):
                        with tarfile.open(target / "source.tar", "w") as stream:
                            member = tarfile.TarInfo(name)
                            member.type = kind
                            member.linkname = "/tmp/does-not-exist"
                            stream.addfile(member, io.BytesIO())
                with self.assertRaises(UploadError):
                    release.export_commit(FakeGit(), "synthetic", target)


class DispatchTests(unittest.TestCase):
    def test_new_default_help_and_legacy_gateway_commands(self):
        script = Path(__file__).resolve().parent.parent / "scripts/deploy.sh"
        checks = [(["--help"], "GitHub main"), (["gateway", "--help"], "팀 원본 파일"),
                  (["deploy", "--help"], "팀 원본 파일")]
        for args, expected in checks:
            with self.subTest(args=args):
                result = subprocess.run(["sh", str(script), *args], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)

    def test_both_public_entrypoints_offer_the_same_identity_options(self):
        root = Path(__file__).resolve().parent.parent
        for command in (["sh", str(root / "scripts/deploy.sh"), "--help"],
                        ["sh", str(root / "scripts/github-upload.sh"), "--help"]):
            with self.subTest(command=command):
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("--author-name", result.stdout)
                self.assertIn("--author-email", result.stdout)


if __name__ == "__main__":
    unittest.main()
