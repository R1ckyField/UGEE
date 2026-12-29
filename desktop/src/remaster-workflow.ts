import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";

type Selection = {
  systemsPath: string;
  settingsPath: string;
  platformKey: string;
  gamelistPath: string;
  entryIndex: number;
  emulatorId: string;
  coreId: string | null;
  runtimeBindings: Record<string, string>;
  visualProfile: string;
};
type Result = Record<string, unknown>;
function node<T extends HTMLElement>(id: string): T {
  const element = document.getElementById(id);
  if (!element) throw new Error(`Elemento ausente: ${id}`);
  return element as T;
}
export function initializeRemasterWorkflow(
  systemsPath: () => string | null,
  selectedGame: () => Selection | null,
): void {
  const panel = node<HTMLDetailsElement>("remaster-workflow");
  const recipe = node<HTMLInputElement>("rw-recipe");
  const work = node<HTMLInputElement>("rw-work");
  const runtime = node<HTMLInputElement>("rw-runtime");
  const asset = node<HTMLSelectElement>("rw-asset");
  const preview = node<HTMLElement>("rw-preview");
  const image = node<HTMLImageElement>("rw-image");
  const result = node<HTMLPreElement>("rw-result");
  let busy = false;
  const status = (text: string, error = false) => {
    result.textContent = text;
    result.dataset.error = String(error);
  };
  async function pickFile(extension: string): Promise<string | null> {
    const picked = await open({ multiple: false, directory: false, filters: [{ name: extension.toUpperCase(), extensions: [extension] }] });
    return typeof picked === "string" ? picked : null;
  }
  async function pickDirectory(): Promise<string | null> {
    const picked = await open({ multiple: false, directory: true });
    return typeof picked === "string" ? picked : null;
  }
  function required(value: string, message: string): string {
    if (!value.trim()) throw new Error(message);
    return value;
  }
  async function run(request: Result): Promise<Result> {
    const config = systemsPath();
    if (!config) throw new Error("Configure a instalação UGEE primeiro.");
    return invoke<Result>("run_remaster_workflow", { systemsPath: config, request });
  }
  function execute(label: string, action: () => Promise<void>): void {
    if (busy) return;
    busy = true;
    const controls = Array.from(panel.querySelectorAll<HTMLInputElement | HTMLButtonElement | HTMLSelectElement | HTMLTextAreaElement>("button, input, select, textarea"));
    const previous = controls.map(control => control.disabled);
    controls.forEach(control => control.disabled = true);
    status(label);
    void action().catch(error => status(String(error), true)).finally(() => {
      controls.forEach((control, i) => control.disabled = previous[i]);
      busy = false;
    });
  }
  function click(id: string, label: string, action: () => Promise<void>) {
    node<HTMLButtonElement>(id).addEventListener("click", () => execute(label, action));
  }
  function resetComparison() {
    asset.replaceChildren(new Option("Selecione um asset", ""));
    preview.hidden = true;
    image.removeAttribute("src");
    node<HTMLFieldSetElement>("rw-checks").querySelectorAll<HTMLInputElement>("input").forEach(c => c.checked = false);
  }
  async function inspect() {
    resetComparison();
    const data = await run({ action: "inspect", work: required(work.value, "Selecione um trabalho.") });
    const ids = Array.isArray(data.assets) ? data.assets.filter((id): id is string => typeof id === "string") : [];
    ids.forEach(id => asset.add(new Option(id, id)));
    status(`Jogo: ${data.game}\nEstado: ${data.state}\nAssets: ${ids.length}\nRelatório SHA-256: ${data.reportSha256}\nPasta: ${work.value}`);
  }
  click("rw-pick-recipe", "Selecionando receita...", async () => {
    const path = await pickFile("json");
    if (path) recipe.value = path;
    status(path ? "Receita selecionada." : "Seleção cancelada.");
  });
  click("rw-capture", "Capturando referências; cada sessão será encerrada ao atingir o frame...", async () => {
    const selection = selectedGame();
    if (!selection) throw new Error("Selecione um jogo Atari 2600 e o emulador/core Stella.");
    const authorized = node<HTMLInputElement>("rw-authorized").checked;
    if (!authorized) throw new Error("Confirme a autorização para capturar a ROM.");
    const frames = node<HTMLInputElement>("rw-frames").value.split(",").map(value => {
      const item = value.trim();
      if (!/^\d+$/.test(item)) throw new Error("Informe frames separados por vírgulas.");
      return Number(item);
    });
    if (frames.length < 1 || frames.length > 6 || new Set(frames).size !== frames.length || frames.some(n => n < 1 || n > 3600)) {
      throw new Error("Informe de 1 a 6 frames distintos entre 1 e 3600.");
    }
    const data = await invoke<Result>("capture_remaster_reference", {
      selection, recipe: required(recipe.value, "Selecione a receita JSON."), frames, authorized
    });
    recipe.value = String(data.recipe);
    status(`Capturas produzidas: ${Array.isArray(data.captures) ? data.captures.length : 0}\nNova receita: ${data.recipe}\nPasta: ${data.captureDirectory}\n${data.note}`);
  });
  click("rw-prepare", "Preparando referências, atlas e validação CPU...", async () => {
    const source = required(recipe.value, "Selecione a receita JSON.");
    const parent = await pickDirectory();
    if (!parent) { status("Preparação cancelada."); return; }
    const data = await run({ action: "prepare", recipe: source, parent });
    work.value = String(data.work);
    runtime.value = "";
    await inspect();
  });
  click("rw-pick-work", "Abrindo relatório...", async () => {
    const path = await pickDirectory();
    if (!path) { status("Seleção cancelada."); return; }
    work.value = path;
    runtime.value = "";
    await inspect();
  });
  asset.addEventListener("change", () => execute("Carregando comparação...", async () => {
    preview.hidden = true;
    image.removeAttribute("src");
    if (!asset.value) { status("Selecione um asset."); return; }
    const data = await run({ action: "comparison", work: work.value, id: asset.value });
    if (typeof data.image !== "string" || !data.image.startsWith("data:image/png;base64,")) throw new Error("Imagem inválida.");
    image.src = data.image;
    preview.hidden = false;
    status(`Comparação: ${asset.value}. Confira também a execução real dos quatro perfis.`);
  }));
  click("rw-pick-runtime", "Selecionando arquivo...", async () => {
    const path = await pickFile("json");
    if (path) runtime.value = path;
    status(path ? "Relatório de execução selecionado." : "Seleção cancelada.");
  });
  async function review(decision: "approved" | "rejected") {
    const checks = Array.from(node<HTMLFieldSetElement>("rw-checks").querySelectorAll<HTMLInputElement>("input:checked")).map(c => c.value);
    const reviewer = required(node<HTMLInputElement>("rw-reviewer").value, "Informe o revisor.");
    const notes = required(node<HTMLTextAreaElement>("rw-notes").value, "Informe observações.");
    if (decision === "approved" && checks.length !== 7) throw new Error("Confirme todas as verificações reais antes de aprovar.");
    if (decision === "approved") required(runtime.value, "Selecione o relatório de execução.");
    if (!window.confirm("Registrar decisão permanente para este trabalho?")) { status("Revisão cancelada."); return; }
    await run({ action: "review", work: required(work.value, "Selecione o trabalho."),
      reviewer, decision, checks, notes, runtimeReport: runtime.value || null });
    await inspect();
  }
  click("rw-approve", "Validando revisão...", () => review("approved"));
  click("rw-reject", "Registrando rejeição...", () => review("rejected"));
  click("rw-package", "Empacotando recursos aprovados...", async () => {
    const source = required(work.value, "Selecione o trabalho.");
    const parent = await pickDirectory();
    if (!parent) { status("Empacotamento cancelado."); return; }
    const data = await run({ action: "package", work: source, parent });
    status(`Pacote: ${data.path}\nSHA-256: ${data.sha256}\nNenhum pacote foi ativado automaticamente.`);
  });
  click("rw-validate", "Validando pacote...", async () => {
    const path = await pickFile("ugeehd");
    if (!path) { status("Validação cancelada."); return; }
    const data = await run({ action: "validate", package: path });
    status(`Pacote válido: ${path}\nArquivos verificados: ${data.assetsChecked}`);
  });
}
