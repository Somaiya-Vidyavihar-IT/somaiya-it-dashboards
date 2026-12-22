"""collector/deploy/setup-ubuntu.sh: only --render and the refusals run here, never an install."""
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy", "setup-ubuntu.sh")
TIMERS = {
    "run": ["*-*-* 08:00:00 Asia/Kolkata", "*-*-* 16:30:00 Asia/Kolkata"],
    "reach": ["*:00/15"],
    "uplinks": ["*:00/10"],
    "wlc": ["*:20"],
    "apsaver": ["*:00/10"],
    "publish": ["*:03/5"],
}
TIME_LIMITS = {"run": "2h", "reach": "10min", "uplinks": "9min", "wlc": "20min", "apsaver": "5min", "publish": "3min"}
PYTHON = "/opt/netmon/venv/bin/python -m netmon --config /opt/netmon/config.toml"


def script(*args, env=None):
    return subprocess.run(["bash", SCRIPT, *args], capture_output=True, text=True, timeout=30, env=env)


@unittest.skipIf(sys.platform == "win32", "the Ubuntu install script needs bash")
class Render(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dir = os.path.join(tmp.name, "out")
        cls.result = script("--render", cls.dir)
        cls.files = {}
        if os.path.isdir(cls.dir):
            for name in os.listdir(cls.dir):
                with open(os.path.join(cls.dir, name), encoding="utf-8") as fh:
                    cls.files[name] = fh.read()

    def setUp(self):
        self.assertEqual(self.result.returncode, 0, self.result.stderr)

    def values(self, name, key):
        return re.findall(rf"^{key}=(.*)$", self.files[name], re.M)

    def test_writes_exactly_the_wrapper_seven_services_and_six_timers(self):
        want = {"netmon", "netmon-api.service"}
        for verb in TIMERS:
            want |= {f"netmon-{verb}.service", f"netmon-{verb}.timer"}
        self.assertEqual(set(self.files), want)

    def test_timers_hold_the_agreed_times(self):
        for verb, times in TIMERS.items():
            self.assertEqual(self.values(f"netmon-{verb}.timer", "OnCalendar"), times, verb)
            self.assertEqual(self.values(f"netmon-{verb}.timer", "Persistent"), ["true"], verb)

    def test_every_service_runs_as_netmon_with_the_password_file(self):
        for verb in ["api", *TIMERS]:
            name = f"netmon-{verb}.service"
            self.assertEqual(self.values(name, "User"), ["netmon"], name)
            self.assertEqual(self.values(name, "EnvironmentFile"), ["/etc/netmon/passwords.env"], name)
            command = "serve" if verb == "api" else verb
            self.assertEqual(self.values(name, "ExecStart"), [f"{PYTHON} {command}"], name)

    def test_timed_jobs_have_their_time_limits(self):
        for verb, limit in TIME_LIMITS.items():
            self.assertEqual(self.values(f"netmon-{verb}.service", "TimeoutStartSec"), [limit], verb)

    def test_wrapper_is_valid_shell_and_passes_its_arguments_on(self):
        wrapper = os.path.join(self.dir, "netmon")
        self.assertEqual(stat.S_IMODE(os.stat(wrapper).st_mode), 0o750)
        self.assertEqual(subprocess.run(["sh", "-n", wrapper]).returncode, 0)
        self.assertTrue(self.files["netmon"].endswith(f'{PYTHON} "$@"\n'))


@unittest.skipIf(sys.platform == "win32", "the Ubuntu install script needs bash")
class Refusals(unittest.TestCase):
    def assert_refused(self, result, reason):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertRegex(result.stderr, reason)

    def test_anything_but_a_commit_number_is_refused(self):
        for bad in ("main; rm x", "main", "abc123", "a" * 41, "ABCDEF1", "abcdef1\nx", ""):
            with self.subTest(commit=bad):
                self.assert_refused(script(bad), "not a commit")

    def test_wrong_number_of_arguments_shows_the_usage(self):
        for args in ((), ("abcdef1", "x"), ("--render",)):
            with self.subTest(args=args):
                self.assert_refused(script(*args), "Usage")

    def test_old_python_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "python3")
            with open(fake, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\nexit 1\n")
            os.chmod(fake, 0o755)
            env = {**os.environ, "PATH": d + os.pathsep + os.environ["PATH"]}
            self.assert_refused(script("abcdef1", env=env), r"Python 3\.11")

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "as root this would really install")
    @unittest.skipUnless(shutil.which("python3"), "needs python3 on PATH")
    def test_install_without_root_is_refused(self):
        self.assert_refused(script("abcdef1"), "root")


@unittest.skipIf(sys.platform == "win32", "the Ubuntu install script needs bash")
class ScriptText(unittest.TestCase):
    def test_bash_accepts_the_syntax(self):
        done = subprocess.run(["bash", "-n", SCRIPT], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_never_starts_restarts_or_enables_a_service(self):
        with open(SCRIPT, encoding="utf-8") as fh:
            code = [line.strip() for line in fh if not line.strip().startswith(("echo ", "#"))]
        calls = [line for line in code if re.search(r"(?<![\w.-])(systemctl|service|invoke-rc\.d)\s", line)]
        self.assertEqual(calls, ["systemctl daemon-reload"])

    def test_release_is_always_seven_characters(self):
        """The page compares the releases of the servers: the same commit must read the same however it was typed."""
        with open(SCRIPT, encoding="utf-8") as fh:
            line = next(line.strip() for line in fh if line.strip().endswith('/RELEASE"') and ">" in line)
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "app.new", "collector"))
            for typed in ("abcdef1", "abcdef1" + "0" * 33):
                subprocess.run(["bash", "-c", f'BASE="$2"; f() {{ {line}; }}; f "$1"', "x", typed, d], check=True)
                with open(os.path.join(d, "app.new", "collector", "RELEASE"), encoding="utf-8") as fh:
                    self.assertEqual(fh.read(), "abcdef1\n")


if __name__ == "__main__":
    unittest.main()
