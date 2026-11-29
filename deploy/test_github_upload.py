"""All Git writes and pushes use disposable local repositories, never GitHub."""
from argparse import Namespace
from contextlib import redirect_stdout, redirect_stderr
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from deploy import github_upload as uploader


class SafetyTests(unittest.TestCase):
    def test_official_https_or_ssh_without_embedded_tokens(self):
        for url in ("https://github.com/example/waf.git", "git@github.com:example/waf.git", "ssh://git@github.com/example/waf.git"):
            self.assertEqual(uploader.github_repository(url), "example/waf")
        for url in ("https://token@github.com/example/waf.git", "https://git:token@github.com/example/waf.git",
                    "https://github.com.invalid/example/waf", "file:///tmp/repo", "http://github.com/example/waf",
                    "ssh://git@other.example/example/waf", "https://github.com/example/waf?token=example"):
            with self.subTest(url=url), self.assertRaises(uploader.UploadError):
                uploader.github_repository(url)

    def test_private_files_and_generated_files(self):
        for path in (".env", ".env.production", "app/runtime.env", ".local-deploy/config.json", "backup.db",
                     "secret.pem", "logs/access.log", "archive.zip", ".ssh/config"):
            self.assertTrue(uploader.private_path(path), path)
        for path in (".env.example", ".env.production.example", "backend/app/main.py"):
            self.assertFalse(uploader.private_path(path), path)
        self.assertTrue(uploader.generated("backend/package.egg-info/PKG-INFO"))
        self.assertTrue(uploader.generated("frontend/node_modules/package/index.js"))

    def test_known_token_is_rejected_without_printing_it(self):
        for token in ("ghp_" + "a" * 36, "wafsvc_" + "0" * 32 + "_" + "x" * 43):
            with self.assertRaises(uploader.UploadError) as caught:
                uploader.inspect_content(token.encode(), "synthetic.txt")
            self.assertNotIn(token, str(caught.exception))
        uploader.inspect_content(b"sk-example-only", "example.txt")


class RepositoryTests(unittest.TestCase):
    def raw(self, cwd, *args):
        return subprocess.check_output(["git", "-C", str(cwd), *args], stderr=subprocess.DEVNULL).decode().strip()

    def identity(self, root):
        for key, value in (("user.name", "Upload script test"), ("user.email", "test@example.invalid"),
                           ("commit.gpgsign", "false"), ("tag.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
            self.raw(root, "config", key, value)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "work"
        self.root.mkdir()
        self.raw(self.root, "init", "-b", "main")
        self.identity(self.root)
        (self.root / "README.md").write_text("Synthetic initial commit\n")
        self.raw(self.root, "add", "README.md")
        self.raw(self.root, "commit", "-m", "Initial")
        self.remote = self.base / "remote.git"
        self.raw(self.base, "init", "--bare", str(self.remote))
        self.raw(self.root, "remote", "add", "origin", str(self.remote))
        self.raw(self.root, "push", "origin", "main")
        self.git = uploader.Git(self.root)
        self.head = self.git.text("rev-parse", "HEAD")
        self.args = Namespace(remote="origin", tag=None, message="Synthetic change",
                              author_name=None, author_email=None)

    def run_upload(self, branch="main", snapshot=None):
        with redirect_stdout(io.StringIO()):
            self.git.prepare_identity(self.args)
            return uploader.upload(self.git, self.args, branch, self.head, self.git.changes()[0], snapshot)

    def commit_identity(self, revision="HEAD"):
        return self.git.text("show", "-s", "--format=%an%n%ae%n%cn%n%ce", revision).splitlines()

    def test_config_identity_is_reported_without_guessing_remote_owner(self):
        output = io.StringIO()
        config = (self.root / ".git/config").read_bytes()
        with redirect_stdout(output):
            self.git.prepare_identity(self.args)
        self.assertIn("Upload script test", output.getvalue())
        self.assertIn("test@example.invalid", output.getvalue())
        self.assertEqual((self.root / ".git/config").read_bytes(), config)
        self.assertEqual(self.git.text("rev-parse", "HEAD"), self.head)
        self.assertIn("test@example.invalid", self.git.text("var", "GIT_AUTHOR_IDENT"))

    def test_explicit_identity_commits_and_pushes_without_changing_config(self):
        config = (self.root / ".git/config").read_bytes()
        self.args.author_name = "김 분석가"
        self.args.author_email = "123456+synthetic@users.noreply.github.com"
        (self.root / "app.py").write_text("# synthetic identity\n")
        self.run_upload()
        self.assertEqual(self.commit_identity(), [self.args.author_name, self.args.author_email] * 2)
        self.assertEqual((self.root / ".git/config").read_bytes(), config)
        self.assertEqual(self.commit_identity(self.head), ["Upload script test", "test@example.invalid"] * 2)
        self.assertEqual(self.raw(self.remote, "show", "-s", "--format=%ae", "main"), self.args.author_email)

    def test_standard_identity_environment_is_preserved_but_git_control_overrides_are_removed(self):
        values = {
            "GIT_AUTHOR_NAME": "Synthetic Author", "GIT_AUTHOR_EMAIL": "author@example.invalid",
            "GIT_COMMITTER_NAME": "Synthetic Committer", "GIT_COMMITTER_EMAIL": "committer@example.invalid",
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.email", "GIT_CONFIG_VALUE_0": "injected@example.invalid",
            "GIT_DIR": str(self.base / "wrong.git"), "GIT_WORK_TREE": str(self.base / "wrong-worktree"),
        }
        with patch.dict(os.environ, values):
            self.git = uploader.Git(self.root)
        for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
            self.assertEqual(self.git.env[name], values[name])
        for name in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0",
                     "GIT_CONFIG_VALUE_0", "GIT_DIR", "GIT_WORK_TREE"):
            self.assertNotIn(name, self.git.env)
        (self.root / "app.py").write_text("# synthetic environment\n")
        self.run_upload()
        self.assertEqual(self.commit_identity(), ["Synthetic Author", "author@example.invalid",
                                                 "Synthetic Committer", "committer@example.invalid"])
        self.assertFalse(self.git.text("show", "-s", "--format=%aI", "HEAD").startswith("2000-"))

    def test_explicit_identity_takes_precedence_over_identity_environment(self):
        with patch.dict(os.environ, {"GIT_AUTHOR_NAME": "Environment Author", "GIT_AUTHOR_EMAIL": "author@example.invalid",
                                     "GIT_COMMITTER_NAME": "Environment Committer", "GIT_COMMITTER_EMAIL": "committer@example.invalid"}):
            self.git = uploader.Git(self.root)
        self.args.author_name, self.args.author_email = "Explicit Author", "explicit@example.invalid"
        (self.root / "app.py").write_text("# synthetic explicit override\n")
        self.run_upload()
        self.assertEqual(self.commit_identity(), ["Explicit Author", "explicit@example.invalid"] * 2)

    def test_explicit_identity_requires_name_and_email_together_before_git_writes(self):
        for name, email in (("Synthetic Author", None), (None, "author@example.invalid")):
            with self.subTest(name=name, email=email):
                output, errors = io.StringIO(), io.StringIO()
                arguments = ["--check"]
                if name is not None:
                    arguments += ["--author-name", name]
                if email is not None:
                    arguments += ["--author-email", email]
                with patch.object(uploader, "ROOT", self.root), \
                     patch.object(uploader, "validate_remote", return_value="example/waf"), \
                     patch.object(uploader, "upload") as upload, redirect_stdout(output), redirect_stderr(errors):
                    self.assertEqual(uploader.main(arguments), 1)
                upload.assert_not_called()
                self.assertEqual(self.git.text("rev-parse", "HEAD"), self.head)
                self.assertFalse((self.root / ".git/FETCH_HEAD").exists())
                self.git.clean_index()

    def test_invalid_explicit_identity_is_rejected_without_echoing_control_text(self):
        for name, email in (("Synthetic\nInjected", "author@example.invalid"),
                            ("Synthetic", "not-an-email"), ("Synthetic", "has space@example.invalid"),
                            ("Synthetic", "author@example.invalid\nInjected")):
            with self.subTest(name=name, email=email):
                self.args.author_name, self.args.author_email = name, email
                with redirect_stdout(io.StringIO()), self.assertRaises(uploader.UploadError):
                    self.git.prepare_identity(self.args)
                self.git.clean_index()

    def test_identity_is_frozen_between_preflight_and_commit(self):
        with redirect_stdout(io.StringIO()):
            self.git.prepare_identity(self.args)
        self.raw(self.root, "config", "user.name", "Later Config")
        self.raw(self.root, "config", "user.email", "later@example.invalid")
        (self.root / "app.py").write_text("# synthetic frozen identity\n")
        with redirect_stdout(io.StringIO()):
            uploader.upload(self.git, self.args, "main", self.head, self.git.changes()[0])
        self.assertEqual(self.commit_identity(), ["Upload script test", "test@example.invalid"] * 2)
        self.assertEqual(self.raw(self.root, "config", "user.email"), "later@example.invalid")

    def test_changed_commit_author_is_rejected_before_push(self):
        (self.root / "app.py").write_text("# synthetic author tamper\n")
        call = self.git.call

        def tampered_call(*args, **kwargs):
            if args[0] == "commit":
                args = (*args, "--author=Unexpected Author <unexpected@example.invalid>")
            return call(*args, **kwargs)

        with patch.object(self.git, "call", tampered_call), self.assertRaises(uploader.UploadError):
            self.run_upload()
        self.assertEqual(self.raw(self.remote, "rev-parse", "main"), self.head)
        self.assertNotEqual(self.git.text("rev-parse", "HEAD"), self.head)

    def test_no_new_commit_preserves_existing_author_without_rewriting_it(self):
        self.args.author_name, self.args.author_email = "Future Author", "future@example.invalid"
        self.run_upload()
        self.assertEqual(self.git.text("rev-parse", "HEAD"), self.head)
        self.assertEqual(self.commit_identity(), ["Upload script test", "test@example.invalid"] * 2)

    def test_default_branch_notice_uses_local_remote_head_without_fetching_or_switching(self):
        self.raw(self.root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        output = io.StringIO()
        with redirect_stdout(output):
            self.git.contribution_notice("origin", "candidate")
        self.assertIn("main", output.getvalue())
        self.assertIn("candidate", output.getvalue())
        self.assertEqual(self.git.text("symbolic-ref", "--short", "HEAD"), "main")
        self.assertFalse((self.root / ".git/FETCH_HEAD").exists())

    def test_commit_and_push_only_selected_files(self):
        (self.root / "app.py").write_text("print('synthetic')\n")
        (self.root / ".env").write_text("SYNTHETIC_ONLY=placeholder\n")
        package = self.root / "backend/example.egg-info"
        package.mkdir(parents=True)
        (package / "PKG-INFO").write_text("generated")
        self.run_upload()
        self.assertNotEqual(self.git.text("rev-parse", "HEAD"), self.head)
        files = self.git.paths("ls-tree", "--name-only", "-r", "-z", "HEAD")
        self.assertEqual(set(files), {"README.md", "app.py"})
        self.assertTrue((self.root / ".env").exists())
        remote_head = self.raw(self.remote, "rev-parse", "refs/heads/main")
        self.assertEqual(remote_head, self.git.text("rev-parse", "HEAD"))
        self.assertEqual(self.raw(self.remote, "tag"), "")

    def test_branch_and_tag_explicit_atomic_push_leaves_main_alone(self):
        (self.root / "app.py").write_text("# synthetic\n")
        self.args.tag = "v0.3.0-test"
        self.run_upload("candidate")
        self.assertEqual(self.raw(self.remote, "rev-parse", "refs/heads/main"), self.head)
        self.assertEqual(self.raw(self.remote, "rev-parse", "refs/heads/candidate"), self.git.text("rev-parse", "HEAD"))
        self.assertEqual(self.raw(self.remote, "rev-parse", "refs/tags/v0.3.0-test^{commit}"), self.git.text("rev-parse", "HEAD"))
        # Reusing the same tag/commit is harmless; no second commit is made.
        self.head = self.git.text("rev-parse", "HEAD")
        self.run_upload("candidate")
        self.assertEqual(self.git.text("rev-parse", "HEAD"), self.head)

    def test_remote_advances_refuse_before_local_commit(self):
        peer = self.base / "peer"
        self.raw(self.base, "clone", "--branch", "main", str(self.remote), str(peer))
        self.identity(peer)
        (peer / "remote.txt").write_text("another user's synthetic change")
        self.raw(peer, "add", ".")
        self.raw(peer, "commit", "-m", "Remote change")
        self.raw(peer, "push", "origin", "main")
        (self.root / "local.txt").write_text("local change")
        with self.assertRaisesRegex(uploader.UploadError, "원격 브랜치"):
            self.run_upload()
        self.assertEqual(self.git.text("rev-parse", "HEAD"), self.head)
        self.git.clean_index()

    def test_existing_staging_preserved(self):
        (self.root / "staged.txt").write_text("existing user's stage")
        self.raw(self.root, "add", "staged.txt")
        index = (self.root / ".git/index").read_bytes()
        with self.assertRaisesRegex(uploader.UploadError, "스테이징"):
            self.git.clean_index()
        self.assertEqual(index, (self.root / ".git/index").read_bytes())

    def test_deleted_secret_still_detected_in_outgoing_history(self):
        (self.root / ".env").write_text("SYNTHETIC_ONLY=placeholder")
        self.raw(self.root, "add", ".env")
        self.raw(self.root, "commit", "-m", "Synthetic unsafe history")
        self.raw(self.root, "rm", ".env")
        self.raw(self.root, "commit", "-m", "Delete synthetic file")
        self.head = self.git.text("rev-parse", "HEAD")
        with self.assertRaisesRegex(uploader.UploadError, "비공개"):
            self.run_upload()
        self.assertNotEqual(self.raw(self.remote, "rev-parse", "main"), self.head)

    def test_moved_git_directory_auto_detected_without_touching_dot_git(self):
        target = self.root / ".local-deploy/canonical-v5-reviewed.git"
        target.parent.mkdir()
        (self.root / ".git").rename(target)
        (self.root / ".git").mkdir()
        git = uploader.Git(self.root)
        self.assertTrue(git.alternate)
        self.assertEqual(git.text("rev-parse", "HEAD"), self.head)
        self.assertEqual(list((self.root / ".git").iterdir()), [])

    def test_explicit_identity_works_with_alternate_git_directory_without_config_writes(self):
        target = self.root / ".local-deploy/canonical-v5-reviewed.git"
        target.parent.mkdir()
        (self.root / ".git").rename(target)
        (self.root / ".git").mkdir()
        config = (target / "config").read_bytes()
        self.git = uploader.Git(self.root)
        self.args.author_name, self.args.author_email = "Alternate Author", "alternate@example.invalid"
        (self.root / "app.py").write_text("# synthetic alternate git directory\n")
        self.run_upload()
        self.assertEqual(self.commit_identity(), ["Alternate Author", "alternate@example.invalid"] * 2)
        self.assertEqual((target / "config").read_bytes(), config)
        self.assertEqual(list((self.root / ".git").iterdir()), [])

    def test_same_path_content_change_after_confirmation_refused(self):
        (self.root / "README.md").write_text("reviewed content")
        snapshot = self.git.snapshot(self.git.changes()[0])
        (self.root / "README.md").write_text("unreviewed content")
        with self.assertRaisesRegex(uploader.UploadError, "상태가 바뀌"):
            self.run_upload(snapshot=snapshot)
        self.assertEqual(self.git.text("rev-parse", "HEAD"), self.head)

    def test_existing_tag_is_not_moved(self):
        self.raw(self.root, "tag", "v0.3.0-test")
        self.raw(self.root, "push", "origin", "refs/tags/v0.3.0-test")
        (self.root / "app.py").write_text("# synthetic")
        self.args.tag = "v0.3.0-test"
        with self.assertRaisesRegex(uploader.UploadError, "원격 태그"):
            self.run_upload()
        self.assertEqual(self.raw(self.remote, "rev-parse", "main"), self.head)
        self.assertEqual(self.raw(self.remote, "rev-parse", "refs/tags/v0.3.0-test"), self.head)

    def test_check_mode_no_commit_fetch_or_push(self):
        (self.root / "app.py").write_text("# synthetic")
        with patch.object(uploader, "ROOT", self.root), patch.object(uploader, "validate_remote", return_value="example/waf"), \
             patch.object(uploader, "upload") as upload, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(uploader.main(["--check"]), 0)
        upload.assert_not_called()
        self.assertEqual(self.git.text("rev-parse", "HEAD"), self.head)
        self.assertFalse((self.root / ".git/FETCH_HEAD").exists())
        self.git.clean_index()

    def test_check_mode_reports_explicit_identity_without_config_or_index_changes(self):
        (self.root / "app.py").write_text("# synthetic check identity\n")
        config = (self.root / ".git/config").read_bytes()
        index = (self.root / ".git/index").read_bytes()
        output = io.StringIO()
        with patch.object(uploader, "ROOT", self.root), \
             patch.object(uploader, "validate_remote", return_value="example/waf"), \
             patch.object(uploader, "upload") as upload, redirect_stdout(output), redirect_stderr(io.StringIO()):
            self.assertEqual(uploader.main(["--check", "--author-name", "Check Author",
                                            "--author-email", "check@example.invalid"]), 0)
        self.assertIn("Check Author", output.getvalue())
        self.assertIn("check@example.invalid", output.getvalue())
        self.assertEqual((self.root / ".git/config").read_bytes(), config)
        self.assertEqual((self.root / ".git/index").read_bytes(), index)
        self.assertFalse((self.root / ".git/FETCH_HEAD").exists())
        upload.assert_not_called()


if __name__ == "__main__":
    unittest.main()
