"""Reject incomplete source evidence before building codec providers."""

import json
import os
import runpy
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class Sources(unittest.TestCase):
    def test_partial_coverage_cannot_weaken_the_default_gate(self):
        makefile = (ROOT / "Makefile").read_text()
        self.assertIn("COVERAGE_EXCLUDE ?= a^", makefile)
        self.assertIn("coverage-foundations:", makefile)
        self.assertIn(
            '"$(COVERAGE_EXCLUDE)|released_adpcm[.]inc|/build/external/"', makefile
        )

    def test_coverage_runs_external_tests_against_instrumented_providers(self):
        coverage = (
            (ROOT / "Makefile")
            .read_text()
            .split("\ncoverage:\n", 1)[1]
            .split("\npackage-check:", 1)[0]
        )
        for fragment in [
            "llvm-cov show-env",
            "--include-ffi",
            "$(CARGO) build",
            "RPTADV_CODEC_DIR",
            "target",
            "-m unittest discover",
            "llvm-cov report",
        ]:
            self.assertIn(fragment, coverage)
        self.assertNotIn("LLVM_COV=llvm-cov", coverage)
        self.assertNotIn("LLVM_PROFDATA=llvm-profdata", coverage)
        self.assertIn('format!("CFLAGS_', (ROOT / "rust/ffmpeg/build.rs").read_text())
        self.assertIn('env::var("CFLAGS")', (ROOT / "rust/ffmpeg/build.rs").read_text())
        for required in [
            'CFLAGS="$$CFLAGS_x86_64_unknown_linux_gnu"',
            "--prefix build/coverage/backends",
            "RPTADV_CODEC_NATIVE_TEST_DIR",
            "-object=$(CURDIR)/build/coverage/native/ffmpeg-fault-smoke",
            "-object=$(CURDIR)/build/coverage/backends/lib/librptadv_dialogic.so.1",
            "-object=$(CURDIR)/build/coverage/backends/lib/librptadv_spandsp_decode.so.1",
        ]:
            self.assertIn(required, coverage)

    def test_debian_cargo_path_mapping_preserves_the_active_flags(self):
        """Debian rules add one flag in Cargo's active input channel."""
        probe = """print-pkg-flags:
	@python3 -c 'import json, os; print(json.dumps([os.getenv(k) for k in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RPTADV_CODEC_SOURCE_PREFIX")]))'"""
        prefix = "/usr/src/rptadv-codec-adapters"
        mapping = f"--remap-path-prefix={ROOT}={prefix}"
        common = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
        for flags, expected in [
            ({}, [mapping, None, prefix]),
            ({"RUSTFLAGS": "-Dwarnings"}, [f"-Dwarnings {mapping}", None, prefix]),
            (
                {"RUSTFLAGS": "-Dwarnings", "CARGO_ENCODED_RUSTFLAGS": ""},
                ["-Dwarnings", mapping, prefix],
            ),
            (
                {
                    "RUSTFLAGS": "-Dwarnings",
                    "CARGO_ENCODED_RUSTFLAGS": "-C\x1flink-arg=-Wl,--as-needed",
                },
                ["-Dwarnings", f"-C\x1flink-arg=-Wl,--as-needed\x1f{mapping}", prefix],
            ),
        ]:
            with self.subTest(flags=flags):
                actual = subprocess.check_output(
                    [
                        "make",
                        "-f",
                        "debian/rules",
                        f"--eval={probe}",
                        "print-pkg-flags",
                    ],
                    cwd=ROOT,
                    env={**common, **flags},
                    text=True,
                )
                self.assertEqual(json.loads(actual.splitlines()[-1]), expected)

    def test_cmake_path_mapping_is_package_and_backend_specific(self):
        """Only the affected native backends receive package source maps."""
        environment = runpy.run_path(ROOT / "packaging/external/build.py")[
            "cmake_environment"
        ]
        prefix = "/usr/src/rptadv-codec-adapters"
        for backend in ("bcg729", "dialogic", "spandsp", "ilbc"):
            with self.subTest(backend=backend):
                temporary = ROOT / f"build/external/{backend}.changing"
                with patch.dict(os.environ, {"CFLAGS": "-O2"}, clear=True):
                    self.assertIsNone(environment(temporary, backend))
                    os.environ["RPTADV_CODEC_SOURCE_PREFIX"] = prefix
                    actual = environment(temporary, backend)
                    if backend == "ilbc":
                        self.assertIsNone(actual)
                    else:
                        self.assertEqual(
                            actual["CFLAGS"],
                            f"-O2 -ffile-prefix-map={ROOT}={prefix} "
                            f"-ffile-prefix-map={temporary}={prefix}/vendor/{backend}",
                        )
                    self.assertEqual(os.environ["CFLAGS"], "-O2")

    def test_sources_are_released_compatible_and_complete(self):
        """A missing pin or unaudited license must block provider builds."""
        source_path = ROOT / "dependencies" / "codecs.json"
        self.assertTrue(source_path.is_file(), "codec source evidence is missing")
        catalog = json.loads(source_path.read_text(encoding="utf-8"))
        active = {
            "g723",
            "gsm",
            "ulaw",
            "alaw",
            "g726aal2",
            "adpcm",
            "slin",
            "lpc10",
            "g729",
            "speex",
            "ilbc",
            "g726",
            "g722",
            "slin16",
            "speex16",
            "opus",
        }
        self.assertEqual(set(catalog["active_formats"]), active)
        self.assertEqual(
            set(catalog["deferred_formats"]), {"siren7", "siren14", "g719"}
        )
        self.assertEqual(set(catalog["trivial_formats"]), {"slin", "slin16"})
        provided = set(catalog["trivial_formats"])
        for source in catalog["sources"]:
            with self.subTest(backend=source["backend"]):
                self.assertTrue(source["release"])
                self.assertRegex(source["sha256"], r"^[0-9a-f]{64}$")
                self.assertTrue(source["url"].startswith("https://"))
                self.assertTrue(source["license_evidence"])
                self.assertTrue(source["gpl2_compatible_reviewed"])
                self.assertTrue(source["build_flags"])
                self.assertTrue(source["fixture_sources"])
                provided.update(source["formats"])
        self.assertEqual(provided, active)
        ffmpeg = next(
            source for source in catalog["sources"] if source["backend"] == "ffmpeg"
        )
        self.assertEqual(ffmpeg["encode_modes"]["g723"], [6300])
        self.assertEqual(ffmpeg["decode_modes"]["g723"], [5300, 6300])


if __name__ == "__main__":
    unittest.main()
