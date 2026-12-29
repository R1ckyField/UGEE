"""Testes do bridge desktop e protocolo RetroArch com fixtures sintéticas."""
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from ugee_ai import desktop_workflow as bridge
from teste.python import test_remaster_workflow as existing


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.rom = self.root / "original.a26"
        self.rom.write_bytes(b"synthetic test input, not a playable ROM")
        self.exe = self.root / "retroarch.exe"
        self.exe.touch()
        self.core = self.root / "stella_libretro.dll"
        self.core.touch()
        self.recipe = self.root / "recipe.json"
        self.recipe.write_text(json.dumps({
            "formatVersion": 1, "authorizedAssets": True,
            "game": {"platform": "atari2600", "emulator": "RetroArch test", "core": "Stella test",
                     "rom": self.rom.name, "sha256": hashlib.sha256(self.rom.read_bytes()).hexdigest()},
            "captures": [{"id": "old", "path": "old.png"}], "assets": []
        }))
        self.original_recipe = self.recipe.read_bytes()
        self.original_rom = self.rom.read_bytes()

    def capture(self, frames=(60, 180), authorized=True):
        return bridge.capture_retroarch(self.recipe, self.rom, self.exe, self.core, list(frames), authorized=authorized)

    def fake_run(self, args, **kwargs):
        self.assertEqual(args[0], str(self.exe))
        self.assertEqual(args[3:5], ["-L", str(self.core)])
        self.assertIn("--max-frames-ss", args)
        self.assertEqual(kwargs["timeout"], bridge.CAPTURE_TIMEOUT)
        self.assertFalse(kwargs.get("shell", False))
        config = Path(args[2]).read_text()
        for setting in ('video_shader_enable = "false"', 'video_gpu_screenshot = "false"',
                        'savestate_auto_load = "false"', 'network_cmd_enable = "false"'):
            self.assertIn(setting, config)
        self.assertNotEqual(Path(args[-1]), self.rom)
        self.assertEqual(Path(args[-1]).read_bytes(), self.original_rom)
        output = Path(next(a.split("=", 1)[1] for a in args if a.startswith("--max-frames-ss-path=")))
        Image.new("RGB", (16, 12), (15, 120, 80)).save(output)
        return subprocess.CompletedProcess(args, 0)

    def test_capture_records_and_isolates_original(self):
        with patch.object(bridge.subprocess, "run", side_effect=self.fake_run) as run:
            result = self.capture()
            self.assertEqual(run.call_count, 2)
        self.assertEqual(result["state"], "captured")
        new_recipe = json.loads(Path(result["recipe"]).read_text())
        self.assertEqual(len(new_recipe["captures"]), 3)
        for record in result["captures"]:
            self.assertEqual(record["resolution"], [16, 12])
            self.assertEqual(record["sha256"], hashlib.sha256((self.root / record["path"]).read_bytes()).hexdigest())
        self.assertEqual(self.recipe.read_bytes(), self.original_recipe)
        self.assertEqual(self.rom.read_bytes(), self.original_rom)

    def test_refuses_unauthorized_duplicate_out_of_range(self):
        with patch.object(bridge.subprocess, "run") as run:
            for frames, authorized in [([60], False), ([60, 60], True), ([0], True), ([3601], True), ([], True)]:
                with self.assertRaises(ValueError):
                    self.capture(frames, authorized)
            run.assert_not_called()

    def test_wrong_rom_hash_rejected_before_process(self):
        self.rom.write_bytes(b"different input")
        with patch.object(bridge.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.capture()
            run.assert_not_called()

    def test_wrong_core_rejected(self):
        self.core = self.root / "unknown.dll"
        self.core.touch()
        with self.assertRaisesRegex(ValueError, "Stella"):
            self.capture()

    def test_missing_capture_does_not_publish_recipe(self):
        with patch.object(bridge.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)):
            with self.assertRaisesRegex(ValueError, "não produziu PNG"):
                self.capture()
        self.assertEqual(list(self.root.glob("capture-*")), [])
        self.assertEqual(list(self.root.glob("recipe-captured-*")), [])

    def test_timeout_cleanup(self):
        with patch.object(bridge.subprocess, "run", side_effect=subprocess.TimeoutExpired("retroarch", 90)):
            with self.assertRaisesRegex(ValueError, "limite"):
                self.capture()
        self.assertEqual(list(self.root.glob("capture-*")), [])


class DesktopBridgeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = existing.WorkflowTests("test_end_to_end")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.recipe_path.write_text(json.dumps(self.fixture.recipe))
        self.root = self.fixture.root

    def test_prepare_inspect_compare_review_and_export(self):
        prepared = bridge.dispatch({"action": "prepare", "recipe": str(self.fixture.recipe_path), "parent": str(self.root)})
        work = Path(prepared["work"])
        info = bridge.dispatch({"action": "inspect", "work": str(work)})
        self.assertEqual(info["state"], "awaiting_review")
        self.assertEqual(len(info["assets"]), 2)
        comparison = bridge.dispatch({"action": "comparison", "work": str(work), "id": info["assets"][0]})
        self.assertTrue(comparison["image"].startswith("data:image/png;base64,"))
        with self.assertRaises(ValueError):
            bridge.dispatch({"action": "comparison", "work": str(work), "id": "../bad"})
        with self.assertRaises(ValueError):
            bridge.dispatch({"action": "package", "work": str(work), "parent": str(self.root)})
        # Explicit simulated evidence, not a real emulator or GPU test.
        self.fixture.work = work
        evidence = self.root / "runtime.json"
        evidence.write_text(json.dumps(self.fixture.runtime_fixture()))
        approval = bridge.dispatch({"action": "review", "work": str(work), "reviewer": "Fixture",
                                    "notes": "Synthetic evidence", "decision": "approved",
                                    "checks": list(existing.REVIEW_CHECKS), "runtimeReport": str(evidence)})
        self.assertEqual(approval["decision"], "approved")
        archive = bridge.dispatch({"action": "package", "work": str(work), "parent": str(self.root)})
        verified = bridge.dispatch({"action": "validate", "package": archive["path"]})
        self.assertTrue(verified["valid"])

    def test_tampered_reference_rejected(self):
        original = self.fixture.recipe
        original["captures"][0]["sha256"] = "0" * 64
        self.fixture.recipe_path.write_text(json.dumps(original))
        with self.assertRaisesRegex(ValueError, "SHA-256 da captura"):
            bridge.dispatch({"action": "prepare", "recipe": str(self.fixture.recipe_path), "parent": str(self.root)})

    def test_arbitrary_action_rejected(self):
        with self.assertRaises(ValueError):
            bridge.dispatch({"action": "shell", "command": "untrusted"})
