import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import { initializeRemasterWorkflow } from "../src/remaster-workflow.ts";

// Actual panel markup and real event handlers; Tauri IPC is mocked here.
// The Python suite exercises the actual backend, not this mock.
test("desktop workflow: capture, preview, review gate, export and validate", async () => {
  const dom = new JSDOM(readFileSync(new URL("../index.html", import.meta.url), "utf8"), { url: "https://ugee.test" });
  globalThis.window = dom.window;
  globalThis.document = dom.window.document;
  globalThis.Option = dom.window.Option;
  const el = id => document.getElementById(id);
  const paths = ["/test/recipe.json", "/test/output"];
  const calls = [];
  let decision = "awaiting_review";
  dom.window.confirm = () => true;
  dom.window.__TAURI_INTERNALS__ = {
    invoke: async (command, args) => {
      calls.push([command, args]);
      if (command === "plugin:dialog|open") return paths.shift() ?? null;
      if (command === "capture_remaster_reference") {
        assert.equal(args.authorized, true);
        assert.deepEqual(args.frames, [60, 180, 360]);
        assert.equal(args.selection.coreId, "stella");
        return { recipe: "/test/recipe-captured.json", captureDirectory: "/test/capture", captures: [{}], note: "fixture" };
      }
      assert.equal(command, "run_remaster_workflow");
      const req = args.request;
      switch (req.action) {
        case "prepare":
          assert.equal(req.recipe, "/test/recipe-captured.json");
          return { work: "/test/work" };
        case "inspect": return { game: "Fixture", state: decision, reportSha256: "abc", assets: ["shape"] };
        case "comparison": return { id: "shape", image: "data:image/png;base64,AA==" };
        case "review":
          assert.equal(req.checks.length, 7);
          assert.equal(req.runtimeReport, "/test/runtime.json");
          decision = req.decision;
          return { decision };
        case "package":
          assert.equal(decision, "approved");
          return { path: "/test/pkg.ugeehd", sha256: "def" };
        case "validate":
          assert.equal(req.package, "/test/pkg.ugeehd");
          return { valid: true, assetsChecked: 3 };
        default: throw new Error("Unexpected action");
      }
    }
  };
  const selection = { systemsPath: "/test/config", settingsPath: "/test/settings", platformKey: "atari",
    gamelistPath: "/test/gamelist", entryIndex: 0, emulatorId: "libretro", coreId: "stella",
    visualProfile: "original", runtimeBindings: {} };
  initializeRemasterWorkflow(() => selection.systemsPath, () => selection);
  async function waitFor(text) {
    for (let i = 0; i < 40; i++) {
      if (el("rw-result").textContent.includes(text) && !el("rw-capture").disabled) return;
      await new Promise(resolve => setTimeout(resolve, 5));
    }
    throw new Error("Expected " + text + "; actual " + el("rw-result").textContent);
  }
  async function click(id, text) {
    el(id).click();
    await waitFor(text);
  }
  try {
    await click("rw-pick-recipe", "Receita selecionada");
    await click("rw-capture", "Confirme a autorização");
    assert.equal(calls.filter(([name]) => name === "capture_remaster_reference").length, 0);
    el("rw-authorized").checked = true;
    el("rw-frames").value = "60,60";
    await click("rw-capture", "frames distintos");
    el("rw-frames").value = "60,180,360";
    await click("rw-capture", "Capturas produzidas: 1");
    assert.equal(el("rw-recipe").value, "/test/recipe-captured.json");
    await click("rw-prepare", "awaiting_review");
    el("rw-asset").value = "shape";
    el("rw-asset").dispatchEvent(new dom.window.Event("change"));
    await waitFor("Comparação: shape");
    assert.equal(el("rw-preview").hidden, false);
    assert.match(el("rw-image").src, /^data:image\/png;base64,/);
    el("rw-reviewer").value = "Tester";
    el("rw-notes").value = "Fixture";
    await click("rw-approve", "Confirme todas as verificações");
    document.querySelectorAll("#rw-checks input").forEach(c => { c.checked = true; });
    paths.push("/test/runtime.json");
    await click("rw-pick-runtime", "Relatório de execução selecionado");
    await click("rw-approve", "Estado: approved");
    paths.push("/test/output");
    await click("rw-package", "Pacote: /test/pkg.ugeehd");
    paths.push("/test/pkg.ugeehd");
    await click("rw-validate", "Pacote válido");
  } finally {
    dom.window.close();
    delete globalThis.window;
    delete globalThis.document;
    delete globalThis.Option;
  }
});
