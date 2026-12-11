"""Feature policy checks independent of compiler/network availability."""

import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import check
from check import FEATURES, feature_args


class FeatureTests(unittest.TestCase):
    def test_all_explicit_feature_combinations(self):
        self.assertEqual(set(FEATURES), {(), ("std",), ("wasm",), ("std", "wasm")})

    def test_core_does_not_accidentally_enable_default_std(self):
        self.assertEqual(feature_args(()), ["--no-default-features"])

    def test_wasm_does_not_require_std(self):
        self.assertEqual(feature_args(("wasm",)), ["--no-default-features", "--features", "wasm"])

    def test_combined_features_are_a_single_cargo_argument(self):
        self.assertEqual(feature_args(("std", "wasm")),
                         ["--no-default-features", "--features", "std,wasm"])


class AuditModeTests(unittest.TestCase):
    def test_development_default_and_explicit_registry_are_forwarded(self):
        for argv, mode in (([], "development"), (["--audit-mode", "registry"], "registry")):
            with self.subTest(mode=mode), \
                    patch.object(check.subprocess, "run", return_value=SimpleNamespace(stdout="{}")) as run, \
                    patch.object(check.platform, "platform", return_value="fixture-platform"), \
                    patch.object(check.Path, "mkdir"), patch.object(check.Path, "write_text") as write, \
                    patch("sys.stdout", new_callable=io.StringIO):
                check.main(argv)
            audits = [call.args[0] for call in run.call_args_list if "scripts/audit.py" in call.args[0]]
            self.assertEqual(audits, [(check.sys.executable, "scripts/audit.py", "--mode", mode)])
            self.assertEqual(json.loads(write.call_args.args[0])["dependency_audit_mode"], mode)
            self.assertEqual(json.loads(write.call_args.args[0])["platform"], "fixture-platform")

    def test_unknown_audit_mode_cannot_start_cargo(self):
        with patch.object(check.subprocess, "run") as run, \
                patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            check.main(["--audit-mode", "auto"])
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
