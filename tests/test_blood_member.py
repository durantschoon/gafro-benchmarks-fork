"""The Blood member: discovery, the export build, the dirty refusal, and argument assembly.

Every subprocess is faked, so these tests need neither ``blood`` nor a
gafro-blood checkout.
"""

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from benchmark_harness import cli
from benchmark_harness.core import IMPLEMENTATIONS, validate_manifest
from tests.test_inertia_oracle import identity, supported_row

ROOT = Path(__file__).resolve().parents[1]
BLOOD_VERSION = "blood 0.0.26 (#26b18274, store vintage #33f2e756)"


def make_args(**overrides):
    values = {"blood_path": None, "blood": "blood", "profile": "smoke"}
    values.update(overrides)
    return argparse.Namespace(**values)


class FakeBloodToolchain:
    """Stands in for subprocess.run: records each command and answers like the real tools.

    ``tar -x -C <dir>`` writes the runner source into the export, as
    extracting a real ``git archive`` of gafro-blood would; the runner call
    returns ``stdout``.
    """

    def __init__(self, stdout, with_runner_source=True):
        self.stdout = stdout
        self.with_runner_source = with_runner_source
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((list(command), kwargs))
        if command[1:] == ["--version"]:
            return subprocess.CompletedProcess(command, 0, stdout=BLOOD_VERSION + "\n", stderr="")
        if command[:2] == ["git", "archive"]:
            return subprocess.CompletedProcess(command, 0, stdout=b"tar bytes", stderr=b"")
        if command[0] == "tar":
            if self.with_runner_source:
                export = Path(command[command.index("-C") + 1])
                (export / "bench").mkdir(parents=True)
                (export / "bench/contract_main.blood").write_text("// fixture\n")
            return subprocess.CompletedProcess(command, 0)
        if command[0] == "make":
            return subprocess.CompletedProcess(command, 0)
        if command[0].endswith("bench/contract_main"):
            return subprocess.CompletedProcess(command, 0, stdout=self.stdout, stderr="contract_main: fixture\n")
        raise AssertionError(f"unexpected command: {command}")

    def command(self, predicate):
        return next(call for call in self.calls if predicate(call[0]))


class BloodRegistrationTests(unittest.TestCase):
    def test_blood_is_the_last_member(self):
        self.assertEqual(IMPLEMENTATIONS, ("cpp", "idris2", "rust", "julia", "blood"))
        self.assertEqual(cli.MARKERS["blood"], "package.blood")

    def test_parser_declares_blood_options(self):
        args = cli.parser().parse_args(["benchmark", "--blood-path", "/fixture/gafro-blood"])
        self.assertEqual(args.blood_path, "/fixture/gafro-blood")
        self.assertEqual(args.blood, "blood")

    def test_makefile_defaults_and_options_include_blood(self):
        makefile = (ROOT / "Makefile").read_text()
        self.assertEqual(makefile.count("cpp,idris2,rust,julia,blood)"), 2)
        self.assertIn('--blood-path "$(BLOOD_PATH)"', makefile)
        self.assertIn('--blood "$(BLOOD)"', makefile)

    def test_inventory_lists_the_blood_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory) / "gafro-blood"
            checkout.mkdir()
            (checkout / "package.blood").write_text("fixture\n")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                cli.main(["inventory", "--blood-path", str(checkout)])
        rows = {row["family"]: row for row in json.loads(output.getvalue())["implementations"]}
        self.assertEqual(rows["blood"]["status"], "available")
        self.assertEqual(rows["blood"]["marker"], "package.blood")
        self.assertEqual(rows["blood"]["path"], str(checkout.resolve()))


class BloodAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = validate_manifest(json.loads((ROOT / "contracts/workloads-v1.json").read_text()))

    def bundle_stdout(self):
        rows = []
        for definition in self.manifest["workloads"]:
            row = supported_row(definition)
            row["implementation"] = {**identity("blood"), "compiler": BLOOD_VERSION}
            rows.append(row)
        return json.dumps({"results": rows})

    def run_adapter(self, fake, dirty=False):
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory) / "gafro-blood"
            checkout.mkdir()
            (checkout / "package.blood").write_text("fixture\n")
            run_dir = Path(directory) / "run"
            run_dir.mkdir()
            with mock.patch.object(cli.shutil, "which", return_value="/fixture/bin/blood"), \
                    mock.patch.object(cli, "repository_identity", return_value=("abc123", dirty)), \
                    mock.patch.object(cli.subprocess, "run", side_effect=fake):
                destination = cli.benchmark_blood(make_args(blood_path=str(checkout)), ROOT, self.manifest, {}, run_dir)
            return checkout.resolve(), json.loads(destination.read_text()), (run_dir / "raw/blood.stdout").read_text()

    def test_missing_executable_is_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory) / "gafro-blood"
            checkout.mkdir()
            (checkout / "package.blood").write_text("fixture\n")
            with mock.patch.object(cli.shutil, "which", return_value=None), \
                    mock.patch.object(cli.subprocess, "run") as run:
                with self.assertRaisesRegex(SystemExit, "Blood executable not found: missing-blood"):
                    cli.benchmark_blood(make_args(blood_path=str(checkout), blood="missing-blood"), ROOT, self.manifest, {}, Path(directory))
                run.assert_not_called()

    def test_dirty_checkout_is_refused_before_anything_runs(self):
        fake = FakeBloodToolchain(self.bundle_stdout())
        with self.assertRaises(SystemExit) as raised:
            self.run_adapter(fake, dirty=True)
        self.assertIn(cli.BLOOD_DIRTY_REASON, str(raised.exception))
        self.assertEqual(fake.calls, [])

    def test_export_without_contract_runner_is_clear(self):
        fake = FakeBloodToolchain(self.bundle_stdout(), with_runner_source=False)
        with self.assertRaisesRegex(SystemExit, "no contract runner"):
            self.run_adapter(fake)
        self.assertFalse(any(command[0] == "make" for command, _ in fake.calls))

    def test_builds_from_an_export_and_passes_provenance(self):
        fake = FakeBloodToolchain(self.bundle_stdout())
        checkout, bundle, raw = self.run_adapter(fake)
        archive, archive_options = fake.command(lambda command: command[:2] == ["git", "archive"])
        self.assertEqual(archive, ["git", "archive", "--format=tar", "HEAD"])
        self.assertEqual(Path(archive_options["cwd"]), checkout)
        tar, tar_options = fake.command(lambda command: command[0] == "tar")
        self.assertEqual(tar_options["input"], b"tar bytes")
        export = tar[tar.index("-C") + 1]
        self.assertNotEqual(Path(export), checkout)
        make, _ = fake.command(lambda command: command[0] == "make")
        self.assertEqual(make, ["make", "-C", export, "bench-build", "BLOOD=/fixture/bin/blood"])
        version, version_options = fake.command(lambda command: command[1:] == ["--version"])
        self.assertEqual(version, ["/fixture/bin/blood", "--version"])
        # Read from within the export, so the shim resolves the member's toolchain pin.
        self.assertEqual(Path(version_options["cwd"]), Path(export))
        commands = [command for command, _ in fake.calls]
        self.assertLess(commands.index(tar), commands.index(version))
        runner, runner_options = fake.command(lambda command: command[0].endswith("bench/contract_main"))
        self.assertEqual(runner, [
            str(Path(export) / "bench/contract_main"), "--profile", "smoke",
            "--revision", "abc123", "--dirty", "false", "--compiler", BLOOD_VERSION,
        ])
        self.assertEqual(Path(runner_options["cwd"]), Path(export))
        self.assertEqual(len(bundle["results"]), 19)
        self.assertTrue(all(row["status"] == "supported" for row in bundle["results"]))
        self.assertTrue(all(row["implementation"]["family"] == "blood" for row in bundle["results"]))
        self.assertEqual(raw, fake.stdout)


if __name__ == "__main__":
    unittest.main()
