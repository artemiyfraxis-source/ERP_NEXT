"""Tests of the own-runner scripts: the job gate (check-event.py, also end to end with fixture events) and the proxy's
allow/deny rules (connect-proxy.py). Standard library only:  python -m unittest discover -s scripts/ci/tests"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CI = HERE.parent
EVENTS = HERE / "events"
REPO = "example-org/app"
ALLOWED = {"alice", "bob"}


def load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, CI / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = load("check_event", "check-event.py")
proxy = load("connect_proxy", "connect-proxy.py")


class JobGate(unittest.TestCase):
    def run_gate(self, event_name: str, fixture: str, actor: str = "alice", triggering: str | None = None,
                 repository: str = REPO, actor_id: str = "1001", ids: bool = True) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as etc:
            Path(etc, "repository").write_text(REPO + "\n", encoding="utf-8")
            Path(etc, "allowed-actors").write_text("# developers\nalice\nbob\n", encoding="utf-8")
            if ids:
                Path(etc, "allowed-actor-ids").write_text("1001\n1002\n", encoding="utf-8")
            env = {
                "PATH": os.environ.get("PATH", ""), "GITHUB_EVENT_NAME": event_name, "GITHUB_REPOSITORY": repository,
                "GITHUB_ACTOR": actor, "GITHUB_TRIGGERING_ACTOR": triggering or actor, "GITHUB_ACTOR_ID": actor_id,
                "GITHUB_EVENT_PATH": str(EVENTS / fixture),
            }
            done = subprocess.run([sys.executable, "-I", str(CI / "check-event.py"), etc], env=env,
                                  capture_output=True, text=True, encoding="utf-8")
            return done.returncode, done.stdout

    def test_same_repository_pull_request_by_a_developer_runs(self):
        self.assertEqual(self.run_gate("pull_request", "pr-same-repo.json")[0], 0)

    def test_fork_pull_request_is_refused(self):
        code, out = self.run_gate("pull_request", "pr-fork.json")
        self.assertEqual(code, 1)
        self.assertIn("another repository", out)

    def test_pull_request_from_a_deleted_fork_is_refused(self):
        self.assertEqual(self.run_gate("pull_request", "pr-deleted-fork.json")[0], 1)

    def test_push_and_manual_run_by_a_developer_run(self):
        self.assertEqual(self.run_gate("push", "push-main.json", actor="bob", actor_id="1002")[0], 0)
        self.assertEqual(self.run_gate("workflow_dispatch", "dispatch.json")[0], 0)

    def test_push_by_someone_else_is_refused(self):
        code, out = self.run_gate("push", "push-main.json", actor="mallory")
        self.assertEqual(code, 1)
        self.assertIn("mallory", out)

    def test_rerun_triggered_by_someone_else_is_refused(self):
        self.assertEqual(self.run_gate("pull_request", "pr-same-repo.json", triggering="mallory")[0], 1)

    def test_other_events_are_refused_outright(self):
        for event_name, fixture in (("pull_request_target", "pr-target.json"), ("workflow_run", "workflow-run.json"),
                                    ("issue_comment", "issue-comment.json"), ("schedule", "schedule.json"),
                                    ("merge_group", "merge-group.json")):
            code, out = self.run_gate(event_name, fixture)
            self.assertEqual(code, 1, event_name)
            self.assertIn("not allowed on this runner", out)

    def test_logins_compare_case_insensitively(self):
        self.assertEqual(self.run_gate("push", "push-main.json", actor="Alice", triggering="ALICE")[0], 0)

    def test_a_renamed_login_taken_over_by_someone_else_is_refused(self):
        code, out = self.run_gate("push", "push-main.json", actor_id="6666")
        self.assertEqual(code, 1)
        self.assertIn("actor id", out)
        code, out = self.run_gate("push", "push-renamed-login.json")
        self.assertEqual(code, 1)
        self.assertIn("sender id", out)

    def test_without_ids_in_the_job_the_logins_decide(self):
        self.assertEqual(self.run_gate("workflow_dispatch", "dispatch.json", actor_id="")[0], 0)
        self.assertEqual(self.run_gate("push", "push-renamed-login.json", ids=False)[0], 0)

    def test_other_repository_is_refused(self):
        self.assertEqual(self.run_gate("push", "push-main.json", repository="stranger/app")[0], 1)
        self.assertEqual(self.run_gate("push", "other-repo.json")[0], 1)

    def test_garbage_and_missing_event_are_refused(self):
        self.assertEqual(self.run_gate("push", "garbage.json")[0], 1)
        self.assertEqual(self.run_gate("push", "list.json")[0], 1)
        self.assertEqual(self.run_gate("push", "no-such-file.json")[0], 1)

    def test_empty_allow_list_or_repository_refuses_everyone(self):
        self.assertFalse(gate.decide("push", {"repository": {"full_name": REPO}}, REPO, "alice", "alice", REPO, set())[0])
        self.assertFalse(gate.decide("push", {"repository": {"full_name": REPO}}, REPO, "alice", "alice", "", ALLOWED)[0])


@unittest.skipIf(os.name == "nt", "the root installer is a Linux script")
class RootInstallerFstab(unittest.TestCase):
    def test_lines_never_block_the_boot_and_skip_fsck(self):
        done = subprocess.run(["bash", str(CI / "install-ci-root.sh"), "--fstab-lines", "--root", "/srv/ci",
                               "--image", "/var/lib/x/work.img", "--tmp-size", "2G"],
                              capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.splitlines(), [
            "/var/lib/x/work.img /srv/ci/w ext4 loop,nodev,nosuid,nofail,x-systemd.device-timeout=15s 0 0",
            "tmpfs /srv/ci/tmp tmpfs size=2G,mode=0755,nodev,nosuid,nofail,x-systemd.before=systemd-tmpfiles-setup.service 0 0",
        ])


@unittest.skipIf(os.name == "nt", "the root installer is a Linux script")
class RootInstallerUninstallGuard(unittest.TestCase):
    def uninstall(self, root: str, image: str = "/var/lib/x/work.img") -> int:
        import getpass
        return subprocess.run(["bash", str(CI / "install-ci-root.sh"), "--uninstall", "--user", getpass.getuser(),
                               "--root", root, "--image", image], capture_output=True, text=True).returncode

    def test_system_directories_are_refused(self):
        for root in ("/", "/home", "/etc", "/var", "/usr", "/opt", "/root", "/boot", "/srv", "/tmp", "relative",
                     "/ci/../etc", "/ci/"):
            self.assertEqual(self.uninstall(root), 2, root)

    def test_a_directory_that_is_not_an_erp_ci_tree_is_refused(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(self.uninstall(root), 2)

    def test_an_image_that_is_not_a_plain_img_file_is_refused(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "hooks").mkdir()
            Path(root, "etc").mkdir()
            Path(root, "hooks", "job-started.sh").write_text("", encoding="utf-8")
            Path(root, "etc", "repository").write_text("x", encoding="utf-8")
            self.assertEqual(self.uninstall(root, "/etc"), 2)
            self.assertEqual(self.uninstall(root, "/etc/passwd"), 2)
            os.mkdir(Path(root, "dir.img"))
            self.assertEqual(self.uninstall(root, str(Path(root, "dir.img"))), 2)
            # a real-looking tree and image pass the guard and stop at «run as root» (exit 1) in this test
            self.assertEqual(self.uninstall(root, str(Path(root, "work.img"))), 1)


class ProxyRules(unittest.TestCase):
    def test_public_addresses_only(self):
        for address in ("140.82.121.4", "20.85.130.105", "185.199.108.133", "2606:4700::6810:84e5"):
            self.assertTrue(proxy.public_address(address), address)
        for address in ("127.0.0.1", "10.0.0.1", "172.17.0.1", "192.168.1.10", "100.64.0.1", "100.127.255.254",
                        "169.254.169.254", "0.0.0.0", "224.0.0.1", "240.0.0.1", "255.255.255.255", "::1", "::",
                        "fe80::1", "fd7a:115c:a1e0::1", "::ffff:127.0.0.1", "::ffff:10.1.2.3", "not-an-ip"):
            self.assertFalse(proxy.public_address(address), address)

    def test_ports_80_and_443_only(self):
        self.assertEqual(proxy.vet(443, ["140.82.121.4"]), ["140.82.121.4"])
        self.assertEqual(proxy.vet(80, ["140.82.121.4"]), ["140.82.121.4"])
        for port in (22, 5432, 3128, 8080, 9999):
            with self.assertRaises(proxy.Refused):
                proxy.vet(port, ["140.82.121.4"])

    def test_one_private_answer_refuses_the_whole_name(self):
        with self.assertRaises(proxy.Refused):
            proxy.vet(443, ["140.82.121.4", "127.0.0.1"])
        with self.assertRaises(proxy.Refused):
            proxy.vet(443, [])

    def test_request_targets(self):
        self.assertEqual(proxy.parse_target("CONNECT", "api.github.com:443"), ("api.github.com", 443, True))
        self.assertEqual(proxy.parse_target("CONNECT", "[::1]:443"), ("::1", 443, True))
        self.assertEqual(proxy.parse_target("GET", "http://example.com/a/b"), ("example.com", 80, False))
        self.assertEqual(proxy.parse_target("GET", "http://example.com:8080/"), ("example.com", 8080, False))
        for method, uri in (("CONNECT", "api.github.com"), ("CONNECT", "host:abc"), ("GET", "/relative"),
                            ("GET", "https://example.com/")):
            with self.assertRaises(ValueError):
                proxy.parse_target(method, uri)


if __name__ == "__main__":
    unittest.main()
