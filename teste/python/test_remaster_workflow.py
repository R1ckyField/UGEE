"""Regressões com arte e ROM de teste exclusivamente sintéticas."""
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw
from ugee_ai.remaster_workflow import CATEGORIES, PROFILES, REVIEW_CHECKS, prepare, review, package
from ugee_ai.remaster import validate_ugeehd_package


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        rom = b"UGEE synthetic test fixture"
        (self.root / "test.rom").write_bytes(rom)
        source = Image.new("RGBA", (16, 8), (0, 0, 0, 0))
        draw = ImageDraw.Draw(source)
        draw.rectangle((1, 1, 6, 6), fill=(240, 120, 40, 255))
        draw.ellipse((9, 1, 14, 6), fill=(40, 150, 240, 255))
        source.save(self.root / "reference.png")
        for i, shape in enumerate(((1, 1, 13, 13), (2, 1, 14, 13))):
            candidate = Image.new("RGBA", (16, 16))
            ImageDraw.Draw(candidate).rounded_rectangle(shape, radius=3, fill=(70+i*20, 160, 210, 255))
            candidate.save(self.root / f"candidate-{i}.png")
        self.recipe = {
            "formatVersion": 1, "authorizedAssets": True,
            "game": {"id": "synthetic", "title": "Synthetic Test", "platform": "fixture",
                     "region": "not applicable", "emulator": "test fixture", "core": "none",
                     "rom": "test.rom", "sha256": hashlib.sha256(rom).hexdigest(),
                     "characteristics": "fixture, not a playable ROM"},
            "packageVersion": "1.0.0",
            "visualPlan": {"scale": 2, "targetResolution": [640, 480], "style": "original geometry",
                           "sharpness": "crisp", "proportions": "preserve", "colors": "blue",
                           "direction": "synthetic demonstration", "minimumFps": 30, "minimumFrames": 120},
            "captures": [{"id": "sheet", "path": "reference.png", "resolution": [16, 8],
                          "scene": "test sheet", "origin": "generated test fixture"}],
            "assets": [{"id": f"shape-{i}", "category": "animation", "capture": "sheet",
                        "rect": [i*8, 0, 8, 8], "pivot": [0.5, 0.75], "layer": 2,
                        "animation": {"id": "move", "frame": i, "durationMs": 100},
                        "evolutionImage": f"candidate-{i}.png"} for i in range(2)],
            "notApplicable": {c: "synthetic fixture" for c in CATEGORIES-{"animation"}},
        }
        self.recipe_path = self.root / "recipe.json"
        self.work = self.root / "work"
        self.output = self.root / "result.ugeehd"

    def run_prepare(self):
        self.recipe_path.write_text(json.dumps(self.recipe))
        return prepare(self.recipe_path, self.work)

    def runtime_fixture(self):
        return {"romSha256": self.recipe["game"]["sha256"],
                "reportSha256": hashlib.sha256((self.work / "report.json").read_bytes()).hexdigest(),
                "hardware": "synthetic fixture", "emulator": "test fixture", "core": "none",
                "profiles": {p: {"fps": 60, "frames": 180, "shaderValid": True,
                                 "controlsPassed": True, "visualPassed": True, "animationPassed": True,
                                 "replacementsActive": p == "evolution"} for p in PROFILES}}

    def approve(self, data=None):
        runtime = self.root / "runtime-report.json"
        runtime.write_text(json.dumps(data or self.runtime_fixture()))
        return review(self.work, reviewer="synthetic test", decision="approved", checks=REVIEW_CHECKS,
                      notes="Synthetic fixture only, no actual emulator/GPU validation.", runtime_report=runtime)

    def test_end_to_end(self):
        self.assertEqual(self.run_prepare()["state"], "awaiting_review")
        with self.assertRaises(ValueError):
            package(self.work, self.output)
        atlas = json.loads((self.work / "runtime/metadata/sprite-atlas.json").read_text())
        self.assertEqual(atlas["sprites"][0]["pivotY"], 0.75)
        self.assertEqual([x["animation"] for x in atlas["sprites"]], ["move", "move"])
        self.approve()
        result = package(self.work, self.output)
        self.assertEqual(result["state"], "packaged")
        self.assertTrue(validate_ugeehd_package(self.output)["valid"])
        # CI compila o validador Rust para confirmar interoperabilidade binária.
        if validator := os.environ.get("UGEE_HD_VALIDATOR"):
            subprocess.run([validator, "validate", str(self.output)], check=True)
        if smoke := os.environ.get("UGEE_LIVE_PACKAGE_SMOKE"):
            raw = self.root / "native.rgba"
            with Image.open(self.root / "reference.png") as image:
                raw.write_bytes(image.convert("RGBA").tobytes())
            subprocess.run([smoke, str(self.output), str(self.root / "installed"), "synthetic", "fixture",
                            self.recipe["game"]["sha256"], "16", "8", str(raw), "2"], check=True)
        logical = {a["logicalId"] for a in result["manifest"]["assets"]}
        self.assertEqual(logical, {"assets/atlas.png", "metadata/sprite-atlas.json", "metadata/remaster.json"})
        self.assertEqual(hashlib.sha256((self.root / "test.rom").read_bytes()).hexdigest(), self.recipe["game"]["sha256"])
        with self.assertRaises(FileExistsError):
            package(self.work, self.output)

    def test_live_fingerprint_uses_native_rgba_and_position(self):
        self.run_prepare()
        report = json.loads((self.work / "report.json").read_text())
        with Image.open(self.root / "reference.png") as image:
            native = image.convert("RGBA").crop((0, 0, 8, 8)).tobytes()
        live = report["assets"][0]["liveMatch"]
        self.assertEqual(live["rgbaSha256"], hashlib.sha256(native).hexdigest())
        self.assertEqual(live["frameSize"], [16, 8])
        self.assertIsNone(live["backgroundRgb"])
        metadata = json.loads((self.work / "runtime/metadata/remaster.json").read_text())
        self.assertEqual(metadata["assets"][0]["liveMatch"], live)

    def test_live_transparency_requires_safe_background(self):
        with Image.open(self.root / "reference.png") as image:
            opaque = Image.new("RGBA", image.size, (1, 2, 3, 255))
            opaque.alpha_composite(image)
            opaque.save(self.root / "reference.png")
        self.recipe["assets"][1]["backgroundColor"] = "#010203"
        self.run_prepare()
        report = json.loads((self.work / "report.json").read_text())
        self.assertIsNone(report["assets"][0]["liveMatch"])
        self.assertEqual(report["assets"][1]["liveMatch"]["backgroundRgb"], [1, 2, 3])

    def test_corrupted_package_rejected(self):
        self.run_prepare()
        self.approve()
        package(self.work, self.output)
        raw = bytearray(self.output.read_bytes())
        raw[-1] ^= 1
        corrupt = self.root / "corrupt.ugeehd"
        corrupt.write_bytes(raw)
        with self.assertRaises(ValueError):
            validate_ugeehd_package(corrupt)

    def test_reject_and_tamper(self):
        self.run_prepare()
        with self.assertRaises(ValueError):
            review(self.work, reviewer="tester", decision="approved", checks=[], notes="Incomplete")
        review(self.work, reviewer="tester", decision="rejected", checks=[], notes="Not acceptable")
        with self.assertRaises(ValueError):
            package(self.work, self.output)
        with self.assertRaises(FileExistsError):
            self.approve()

    def test_tamper_after_approval(self):
        self.run_prepare()
        self.approve()
        (self.work / "runtime" / "metadata" / "remaster.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "modificados"):
            package(self.work, self.output)

    def test_runtime_fps_and_profile_isolation(self):
        self.run_prepare()
        data = self.runtime_fixture()
        data["profiles"]["evolution"]["fps"] = 5
        with self.assertRaisesRegex(ValueError, "FPS"):
            self.approve(data)
        data = self.runtime_fixture()
        data["profiles"]["original"]["replacementsActive"] = True
        with self.assertRaisesRegex(ValueError, "isolamento"):
            self.approve(data)

    def test_wrong_rom_hash(self):
        self.recipe["game"]["sha256"] = "0"*64
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.run_prepare()
        self.assertFalse(self.work.exists())

    def test_path_traversal(self):
        self.recipe["captures"][0]["path"] = "../reference.png"
        with self.assertRaisesRegex(ValueError, "inseguro"):
            self.run_prepare()

    def test_animation_gap(self):
        self.recipe["assets"][1]["animation"]["frame"] = 3
        with self.assertRaisesRegex(ValueError, "frames ausentes"):
            self.run_prepare()

    def test_wrong_hd_dimensions(self):
        Image.new("RGBA", (15, 16), "red").save(self.root / "candidate-0.png")
        with self.assertRaisesRegex(ValueError, "dimensões"):
            self.run_prepare()

    def test_wrong_capture_resolution(self):
        self.recipe["captures"][0]["resolution"] = [1, 1]
        with self.assertRaisesRegex(ValueError, "resolução"):
            self.run_prepare()


if __name__ == "__main__":
    unittest.main()
