"""Exercise preparation and installation safety at subprocess/network boundaries."""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import bili


LOCAL_SIGNER = "a" * 64
ORIGINAL_SIGNER = "b" * 64


def apk(path, *, patched=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("AndroidManifest.xml", b"test fixture")
        if patched:
            archive.writestr("assets/lspatch/config.json", "{}")
    return path


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.args = bili.parser().parse_args(["install", "--adb-port", "5038"])
        self.workflow = bili.Workflow(self.args, root=self.root)
        self.workflow.aapt = Path("aapt")
        self.workflow.apksigner = Path("apksigner")
        self.workflow.adb = "adb"
        self.workflow.keytool = "keytool"
        self.workflow.java = "java"
        self.workflow.toolchain = lambda: None
        self.original = apk(self.workflow.local / "originals/original.apk")
        self.patched = apk(self.workflow.local / "build-1/output/patched.apk", patched=True)
        self.installed = apk(self.root / "device.apk")
        self.state = {
            "version": 1, "original": self.workflow.record(self.original),
            "patched": self.workflow.record(self.patched), "signer": LOCAL_SIGNER,
        }
        bili.write_json(self.workflow.local / "prepared.json", self.state)
        self.calls = []
        self.devices = "List of devices attached\nphone1\tdevice product:test\n"
        self.pages = "4096\n"
        self.paths = "package:/data/app/tv.danmaku.bili/base.apk\n"
        self.package = bili.PACKAGE
        self.bad_signature = False
        self.installed_signer = ORIGINAL_SIGNER
        self.install_fails = False
        self.has_installed = True
        self.addCleanup(patch.stopall)
        patch("bili.run", side_effect=self.fake_run).start()
        patch.object(self.workflow, "signing", return_value=(Path("private.p12"), "secret", LOCAL_SIGNER)).start()
        self.output = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.output)
        self.redirect.__enter__()
        self.addCleanup(self.redirect.__exit__, None, None, None)

    def fake_run(self, command, **kwargs):
        command = [str(part) for part in command]
        self.calls.append(command)
        tool = Path(command[0]).name
        if tool == "aapt":
            package = bili.MODULE_PACKAGE if Path(command[-1]).name == "module.apk" else self.package
            return f"package: name='{package}' versionCode='100' versionName='1.0'\n"
        if tool == "apksigner":
            path = Path(command[-1])
            if self.bad_signature and path == self.patched:
                raise bili.WorkflowError("APK signature verification failed")
            signer = LOCAL_SIGNER if bili.is_patched(path) else ORIGINAL_SIGNER
            if path.name == "base.apk":
                signer = self.installed_signer
            return f"Verifies\nSigner #1 certificate SHA-256 digest: {signer}\n"
        if tool == "gradlew":
            apk(self.root / "app/build/outputs/apk/debug/app-debug.apk")
            return "BUILD SUCCESSFUL"
        if tool == "java":
            self.assertEqual(command[1], "-jar")
            self.assertEqual(command[command.index("--sigbypasslv") + 1], "2")
            self.assertEqual(command[command.index("--keystore") + 1:], ["private.p12", "secret", bili.KEY_ALIAS, "secret"])
            self.assertIn("--embed", command)
            self.assertNotIn("--manager", command)
            self.assertFalse(bili.is_patched(command[3]))
            apk(Path(command[command.index("--output") + 1]) / "patched.apk", patched=True)
            return "Done"
        if tool != "adb":
            self.fail(f"unexpected subprocess: {command}")
        self.assertEqual(command[1:3], ["-P", "5038"])
        if command[3:5] == ["devices", "-l"]:
            return self.devices
        self.assertEqual(command[3:5], ["-s", "phone1"])
        arguments = command[5:]
        if arguments == ["shell", "getconf", "PAGESIZE"]:
            return self.pages
        if arguments == ["shell", "pm", "list", "packages", bili.PACKAGE]:
            return f"package:{bili.PACKAGE}\n" if self.has_installed else ""
        if arguments == ["shell", "pm", "path", bili.PACKAGE]:
            return self.paths
        if arguments[0] == "pull":
            shutil.copy2(self.installed, arguments[-1])
            return "1 file pulled"
        if arguments == ["uninstall", bili.PACKAGE]:
            state = self.workflow.prepared()
            self.assertTrue(self.workflow.resolve_record(state.get("recovery_original", state["original"])).exists())
            return "Success\n"
        if arguments[:2] == ["install", "-r"]:
            if self.install_fails:
                raise bili.WorkflowError("INSTALL_FAILED_TEST")
            return "Success\n"
        self.fail(f"unexpected adb arguments: {arguments}")

    def mutations(self):
        return [call for call in self.calls if len(call) > 5 and call[5] in ("uninstall", "install")]

    def test_no_device_does_not_choose_a_target(self):
        self.devices = "List of devices attached\n"
        with self.assertRaisesRegex(bili.WorkflowError, "恰好一台"):
            self.workflow.connect()

    def test_multiple_devices_require_explicit_serial(self):
        self.devices += "phone2\tdevice\n"
        with self.assertRaisesRegex(bili.WorkflowError, "--serial"):
            self.workflow.connect()
        self.args.serial = "phone1"
        self.assertEqual(self.workflow.connect(), "phone1")

    def test_unauthorized_device_stops(self):
        self.devices = "List of devices attached\nphone1\tunauthorized\n"
        with self.assertRaisesRegex(bili.WorkflowError, "允许 USB 调试"):
            self.workflow.connect()

    def test_16k_device_stops_before_any_mutation(self):
        self.pages = "16384\n"
        self.args.replace_original = True
        with self.assertRaisesRegex(bili.WorkflowError, "/issues/140"):
            self.workflow.install()
        self.assertEqual(self.mutations(), [])

    def test_split_installation_rejected(self):
        self.paths += "package:/data/app/tv.danmaku.bili/split_config.arm64_v8a.apk\n"
        self.workflow.connect()
        with self.assertRaisesRegex(bili.WorkflowError, "split APK"):
            self.workflow.installed_paths()

    def test_wrong_package_rejected(self):
        self.package = "com.example.unrelated"
        self.args.replace_original = True
        with self.assertRaisesRegex(bili.WorkflowError, bili.PACKAGE):
            self.workflow.install()
        self.assertEqual(self.mutations(), [])

    def test_patched_original_rejected(self):
        with self.assertRaisesRegex(bili.WorkflowError, "嵌套"):
            self.workflow.backup(self.patched)

    def test_split_local_apk_rejected(self):
        with patch("bili.run", return_value=f"package: name='{bili.PACKAGE}' split='config.arm64_v8a'\n"):
            with self.assertRaisesRegex(bili.WorkflowError, "split APK"):
                self.workflow.inspect(self.original)

    def test_signature_failure_precedes_uninstall(self):
        self.bad_signature = True
        self.args.replace_original = True
        with self.assertRaisesRegex(bili.WorkflowError, "signature verification failed"):
            self.workflow.install()
        self.assertEqual(self.mutations(), [])

    def test_modified_saved_artifact_rejected(self):
        self.patched.write_bytes(self.patched.read_bytes() + b"tampered")
        self.args.replace_original = True
        with self.assertRaisesRegex(bili.WorkflowError, "已改变"):
            self.workflow.install()
        self.assertEqual(self.mutations(), [])

    def test_first_install_cannot_uninstall_without_opt_in(self):
        with self.assertRaisesRegex(bili.WorkflowError, "--replace-original"):
            self.workflow.install()
        self.assertEqual(self.mutations(), [])

    def test_opt_in_backs_up_before_replacing_only_bilibili(self):
        self.args.replace_original = True
        self.workflow.install()
        calls = self.mutations()
        self.assertEqual(calls[0][5:], ["uninstall", bili.PACKAGE])
        self.assertEqual(calls[1][5:7], ["install", "-r"])
        state = self.workflow.prepared()
        backup = self.workflow.resolve_record(state["recovery_original"])
        self.assertEqual(backup.read_bytes(), self.installed.read_bytes())

    def test_same_signer_update_never_uninstalls(self):
        apk(self.installed, patched=True)
        self.installed_signer = LOCAL_SIGNER
        self.workflow.install()
        self.assertEqual(len(self.mutations()), 1)
        self.assertEqual(self.mutations()[0][5:7], ["install", "-r"])

    def test_different_patched_signer_never_uninstalls(self):
        apk(self.installed, patched=True)
        self.installed_signer = "c" * 64
        self.args.replace_original = True
        with self.assertRaisesRegex(bili.WorkflowError, "不同签名"):
            self.workflow.install()
        self.assertEqual(self.mutations(), [])

    def test_install_failure_retains_recovery_apk(self):
        self.args.replace_original = True
        self.install_fails = True
        with self.assertRaisesRegex(bili.WorkflowError, "tools/bili.py restore"):
            self.workflow.install()
        self.assertTrue(self.original.is_file())
        self.assertTrue(self.workflow.resolve_record(self.workflow.prepared()["recovery_original"]).is_file())

    def test_fresh_install_does_not_uninstall(self):
        self.has_installed = False
        self.workflow.install()
        self.assertEqual(len(self.mutations()), 1)
        self.assertEqual(self.mutations()[0][5:7], ["install", "-r"])

    def test_restore_requires_its_own_opt_in(self):
        apk(self.installed, patched=True)
        self.installed_signer = LOCAL_SIGNER
        self.args.replace_patched = False
        with self.assertRaisesRegex(bili.WorkflowError, "--replace-patched"):
            self.workflow.install(restore=True)
        self.assertEqual(self.mutations(), [])

    def test_restore_can_recover_without_private_key(self):
        self.has_installed = False
        self.workflow.signing.side_effect = bili.WorkflowError("missing key")
        self.workflow.install(restore=True)
        self.assertEqual(self.mutations()[0][-1], str(self.original))

    def test_prepare_preserves_actual_removed_original_for_restore(self):
        removed_original = apk(self.workflow.local / "originals/actually-removed.apk")
        with zipfile.ZipFile(removed_original, "a") as archive:
            archive.writestr("different-original-version", "B")
        self.state["recovery_original"] = self.workflow.record(removed_original)
        bili.write_json(self.workflow.local / "prepared.json", self.state)
        self.args.original_apk = str(self.original)
        with patch("bili.fetch_lspatch", return_value=Path("pinned-lspatch.jar")):
            self.workflow.prepare()
        self.assertEqual(self.workflow.prepared()["recovery_original"], self.state["recovery_original"])
        apk(self.installed, patched=True)
        self.installed_signer = LOCAL_SIGNER
        self.args.replace_patched = True
        self.workflow.install(restore=True)
        self.assertEqual(self.mutations()[-1][-1], str(removed_original))

    def test_prepare_reuses_pristine_backup_for_own_installed_patch(self):
        apk(self.installed, patched=True)
        self.installed_signer = LOCAL_SIGNER
        self.args.original_apk = None
        with patch("bili.fetch_lspatch", return_value=Path("pinned-lspatch.jar")):
            self.workflow.prepare()
        self.assertEqual(self.workflow.prepared()["original"]["sha256"], bili.sha256(self.original))
        self.assertEqual(self.mutations(), [])

    def test_state_cannot_reference_outside_private_directory(self):
        record = {"path": "../device.apk", "sha256": bili.sha256(self.installed)}
        with self.assertRaisesRegex(bili.WorkflowError, "无效路径"):
            self.workflow.resolve_record(record)


class DependencyAndPrivacyTests(unittest.TestCase):
    def test_hash_failure_rejects_download_before_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("urllib.request.urlopen", return_value=io.BytesIO(b"untrusted jar")):
                with patch("bili.run") as run:
                    with self.assertRaisesRegex(bili.WorkflowError, "SHA-256"):
                        bili.fetch_lspatch(Path(directory))
                    run.assert_not_called()
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_cached_dependency_is_verified_again(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / bili.LSPATCH_NAME
            path.write_bytes(b"tampered jar")
            with patch("urllib.request.urlopen") as download:
                with self.assertRaisesRegex(bili.WorkflowError, "SHA-256"):
                    bili.fetch_lspatch(Path(directory))
                download.assert_not_called()

    def test_signing_key_is_private_stable_and_not_debug_key(self):
        with tempfile.TemporaryDirectory() as directory:
            workflow = bili.Workflow(bili.parser().parse_args(["prepare"]), root=Path(directory))
            workflow.keytool = "keytool"
            calls = []

            def keytool(command, **kwargs):
                calls.append(command)
                if "-genkeypair" in command:
                    Path(command[command.index("-keystore") + 1]).write_bytes(b"private key")
                    self.assertNotIn("123456", command)
                    self.assertNotIn("android", command)
                    self.assertGreater(len(kwargs["env"]["BILI_KEY_PASSWORD"]), 32)
                    return ""
                return b"unique local certificate"

            with patch("bili.run", side_effect=keytool):
                first = workflow.signing(create=True)
                second = workflow.signing(create=True)
            self.assertEqual(first, second)
            self.assertEqual(sum("-genkeypair" in call for call in calls), 1)
            self.assertEqual(first[2], hashlib.sha256(b"unique local certificate").hexdigest())
            for path in (first[0], first[0].with_name("credentials.json")):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(workflow.local.stat().st_mode), 0o700)

    def test_partial_key_loss_is_not_silently_regenerated(self):
        with tempfile.TemporaryDirectory() as directory:
            workflow = bili.Workflow(bili.parser().parse_args(["prepare"]), root=Path(directory))
            signing = workflow.local / "signing"
            signing.mkdir()
            (signing / "bili.p12").write_bytes(b"only surviving private key")
            with patch("bili.run") as run:
                with self.assertRaisesRegex(bili.WorkflowError, "不能重新生成"):
                    workflow.signing(create=True)
                run.assert_not_called()

    def test_machine_settings_are_local_and_cli_port_overrides(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".local").mkdir()
            bili.write_json(root / ".local/config.json", {"adb_port": 5038})
            with patch.dict(os.environ, {}, clear=True):
                saved = bili.Workflow(bili.parser().parse_args(["doctor"]), root=root)
                explicit = bili.Workflow(bili.parser().parse_args(["doctor", "--adb-port", "5039"]), root=root)
            self.assertEqual(saved.args.adb_port, 5038)
            self.assertEqual(explicit.args.adb_port, 5039)
            self.assertIsNone(saved.args.serial)

    def test_private_artifacts_and_android_build_outputs_are_gitignored(self):
        private = [
            ".local/config.json", ".local/signing/bili.p12", ".local/signing/credentials.json",
            ".local/originals/base.apk", ".local/build-1/output/patched.apk",
            "app/build/outputs/apk/debug/app-debug.apk", "tools/__pycache__/bili.cpython-39.pyc",
        ]
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", "--stdin"], cwd=bili.ROOT,
            input="\n".join(private) + "\n", text=True, capture_output=True, check=False,
        )
        self.assertEqual(set(result.stdout.splitlines()), set(private), result.stderr)
        tracked = subprocess.run(
            ["git", "ls-files", "-z", "--", ".local", "app/build", "tools/__pycache__", "*.apk", "*.p12", "*.jks"],
            cwd=bili.ROOT, text=True, capture_output=True, check=True,
        )
        self.assertEqual(tracked.stdout, "", "Private artifacts must not already be tracked by Git")


if __name__ == "__main__":
    unittest.main()
