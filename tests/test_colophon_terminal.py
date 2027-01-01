"""Colophon's Mac app asks an interactive zsh for the person's PATH and aliases. The app may itself have been started from a Terminal."""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]

# A terminal of its own; in it a shell in a process group of its own, as Foundation's Process starts one. "T" is a process that the system has stopped.
HELPER = r'''
import os, pty, signal, subprocess, sys, time
pid, fd = pty.fork()
if pid:
    said = b""
    while True:
        try:
            more = os.read(fd, 1024)
        except OSError:
            break
        if not more:
            break
        said += more
    sys.stdout.write(said.decode("utf-8", "replace"))
    sys.exit(0)
shell = subprocess.Popen(["/bin/zsh", *sys.argv[1:], "print ran"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, preexec_fn=os.setpgrp)
for _ in range(200):
    if shell.poll() is not None:
        break
    if subprocess.run(["ps", "-o", "stat=", "-p", str(shell.pid)], capture_output=True, text=True).stdout.strip().startswith("T"):
        break
    time.sleep(0.1)
if shell.poll() is None:
    os.killpg(shell.pid, signal.SIGKILL)
    print("stopped")
else:
    print(shell.stdout.read().decode().strip())
sys.stdout.flush()
os._exit(0)
'''


class Terminal(unittest.TestCase):
    def test_every_interactive_shell_is_without_job_control(self):
        found = 0
        for source in sorted((ROOT / "gui" / "mac" / "Sources").rglob("*.swift")):
            text = source.read_text(encoding="utf-8")
            for match in re.finditer(r'"-[a-z]*i[a-z]*c"', text):
                found += 1
                self.assertTrue(text[:match.start()].endswith('"+m", '), f"{source.name}: {match.group()} without \"+m\" before it")
        self.assertGreaterEqual(found, 4)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("zsh"), "the Mac app's shell")
    def test_such_a_shell_is_not_stopped_by_the_terminal(self):
        with tempfile.TemporaryDirectory() as home:
            environment = {"HOME": home, "ZDOTDIR": home, "PATH": "/usr/bin:/bin", "TERM": "xterm"}
            done = subprocess.run([sys.executable, "-c", HELPER, "+m", "-lic"], env=environment, capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(done.stdout.split(), ["ran"], done.stderr)


if __name__ == "__main__":
    unittest.main()
