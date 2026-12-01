import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from homelab_desk import service


def done(code=0, err=""):
    return subprocess.CompletedProcess([], code, "", err)


class FakeLaunchd:
    """bootout 之后要再被 print 问两次才真正卸载完；这期间 bootstrap 报错 5。"""

    def __init__(self, fail_bootstrap=0):
        self.loaded = True
        self.unloading = 0
        self.fail_bootstrap = fail_bootstrap
        self.calls = []

    def __call__(self, *cmd, check=False):
        verb = cmd[1]
        self.calls.append(verb)
        if verb == "bootout":
            self.loaded, self.unloading = False, 2
            return done()
        if verb == "print":
            if self.unloading:
                self.unloading -= 1
                return done()
            return done(0 if self.loaded else 113)
        if verb == "bootstrap":
            if self.unloading or self.fail_bootstrap:
                if not self.unloading:
                    self.fail_bootstrap -= 1
                return done(5, "Bootstrap failed: 5: Input/output error")
            self.loaded = True
            return done()
        raise AssertionError(cmd)


class ReloadTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(service.time, "sleep")
        patch.start()
        self.addCleanup(patch.stop)

    def test_waits_until_unloaded_before_bootstrap(self):
        fake = FakeLaunchd()
        with mock.patch.object(service, "_run", fake):
            self.assertEqual(service._launchd_reload("x", Path("/tmp/x.plist")), "")
        first = fake.calls.index("bootstrap")
        self.assertGreaterEqual(fake.calls[:first].count("print"), 3)

    def test_retries_transient_bootstrap_errors(self):
        fake = FakeLaunchd(fail_bootstrap=2)
        with mock.patch.object(service, "_run", fake):
            self.assertEqual(service._launchd_reload("x", Path("/tmp/x.plist")), "")
        self.assertEqual(fake.calls.count("bootstrap"), 3)

    def test_gives_up_with_reason(self):
        fake = FakeLaunchd(fail_bootstrap=99)
        with mock.patch.object(service, "_run", fake):
            self.assertIn("Input/output error", service._launchd_reload("x", Path("/tmp/x.plist")))


@unittest.skipUnless(service.DARWIN, "launchd")
class InstalledPythonTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "Library" / "LaunchAgents").mkdir(parents=True)
        patch = mock.patch.object(service.Path, "home", return_value=self.home)
        patch.start()
        self.addCleanup(patch.stop)
        self.cfg = SimpleNamespace(label=lambda part: f"test.{part}", check_time="08:30")

    def write_agent(self, python):
        path = self.home / "Library" / "LaunchAgents" / "test.agent.plist"
        path.write_bytes(plistlib.dumps({"ProgramArguments": [python, "homelab-desk", "agent"]}))

    def test_keeps_the_python_already_installed(self):
        self.write_agent("/bin/sh")  # 一定存在、可执行
        with mock.patch.object(service.sys, "executable", "/other/python3"):
            self.assertTrue(all(u.args[0] == "/bin/sh" for u in service.units(self.cfg)))

    def test_falls_back_when_installed_python_is_gone(self):
        self.write_agent("/nonexistent/python3")
        with mock.patch.object(service.sys, "executable", "/other/python3"):
            self.assertEqual(service.units(self.cfg)[0].args[0], "/other/python3")

    def test_fresh_install_uses_current_python(self):
        with mock.patch.object(service.sys, "executable", "/other/python3"):
            self.assertEqual(service.units(self.cfg)[0].args[0], "/other/python3")


if __name__ == "__main__":
    unittest.main()
