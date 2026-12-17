"""Exercise both project selectors with an isolated fake Docker executable."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class TestRuntimeProject(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        runtime = Path(__file__).resolve().parents[1] / "runtime"
        for script in ("compose", "init"):
            shutil.copy2(runtime / script, self.root / script)
        for command, body in {
            "git": "echo synthetic-revision",
            "docker": 'echo "$@" >> calls; if [ "$1" = volume ]; then echo exists; else exit 0; fi',
        }.items():
            binary = self.root / command
            binary.write_text("#!/bin/sh\n" + body + "\n")
            binary.chmod(0o700)

    def invoke(self, command, project):
        env = {"PATH": f"{self.root}:{os.environ['PATH']}"}
        if project is not None:
            env["SMARTSTOCK_RUNTIME_PROJECT"] = project
        return subprocess.run([self.root / command], check=False, env=env, capture_output=True, text=True, timeout=10)

    def test_existing_database_guard_and_wrapper_use_identical_project(self):
        for value in (None, "smartstock-qa-run_42"):
            with self.subTest(value=value):
                project = value or "smartstock-erp002a"
                result = self.invoke("init", value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("already exists", result.stderr)
                self.assertFalse((self.root / ".env").exists())
                self.assertEqual(self.invoke("compose", value).returncode, 0)
                calls = (self.root / "calls").read_text()
                self.assertIn(f"label=com.docker.compose.project={project} ", calls)
                self.assertIn(f"--project-name {project} ", calls)

    def test_invalid_override_never_falls_back_to_development(self):
        for value in ("", "-qa", "_qa", "Qa", "qa 1", "../qa"):
            for command in ("init", "compose"):
                with self.subTest(value=value, command=command):
                    result = self.invoke(command, value)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Invalid SMARTSTOCK_RUNTIME_PROJECT", result.stderr)
        self.assertFalse((self.root / "calls").exists())

    def test_lost_override_cannot_route_to_the_default_project(self):
        local = self.root / ".local"
        local.mkdir()
        (local / "runtime-project").write_text("smartstock-qa-1\n")
        for command in ("init", "compose"):
            with self.subTest(command=command):
                result = self.invoke(command, None)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("initialized project", result.stderr)
        self.assertFalse((self.root / "calls").exists())
        self.assertEqual(self.invoke("compose", "smartstock-qa-1").returncode, 0)
