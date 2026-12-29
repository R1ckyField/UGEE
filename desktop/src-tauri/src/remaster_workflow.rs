//! Ponte explícita entre a interface Desktop e o workflow Python.
//! Nenhum comando shell é aceito. Captura deriva executável e core do plano
//! selecionado, sem reutilizar argumentos arbitrários do emulador.
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    io::Write,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct CaptureSelection {
    systems_path: String,
    settings_path: String,
    platform_key: String,
    gamelist_path: String,
    entry_index: usize,
    emulator_id: String,
    core_id: Option<String>,
    runtime_bindings: BTreeMap<String, String>,
}

fn local_path(root: &Path, value: &str) -> Result<PathBuf, String> {
    let path = Path::new(value);
    let path = if path.is_absolute() {
        path.to_owned()
    } else {
        root.join(path)
    };
    let canonical = path
        .canonicalize()
        .map_err(|error| format!("Arquivo não encontrado: {}: {error}", path.display()))?;
    if !canonical.is_file() {
        return Err(format!("Não é um arquivo: {}", canonical.display()));
    }
    // Não passar prefixos verbatim de canonicalize (\\?\) ao RetroArch no
    // Windows: valide o arquivo canônico e preserve o caminho absoluto original.
    Ok(path)
}

fn retroarch_path(root: &Path, program: &str) -> Result<PathBuf, String> {
    if let Ok(local) = local_path(root, program) {
        return Ok(local);
    }
    let path = Path::new(program);
    if path.components().count() != 1
        || !matches!(
            program.to_ascii_lowercase().as_str(),
            "retroarch" | "retroarch.exe"
        )
    {
        return Err("Executável RetroArch configurado não encontrado.".to_owned());
    }
    for directory in std::env::split_paths(&std::env::var_os("PATH").unwrap_or_default()) {
        for name in ["retroarch", "retroarch.exe"] {
            if let Ok(local) = local_path(root, &directory.join(name).to_string_lossy()) {
                return Ok(local);
            }
        }
    }
    Err("RetroArch não localizado no PATH.".to_owned())
}

fn core_argument(args: &[String]) -> Result<&str, String> {
    let mut found = None;
    let mut iter = args.iter();
    while let Some(arg) = iter.next() {
        let value = if arg == "-L" || arg == "--libretro" {
            Some(
                iter.next()
                    .ok_or_else(|| "Argumento do core incompleto.".to_owned())?
                    .as_str(),
            )
        } else {
            arg.strip_prefix("--libretro=")
        };
        if let Some(value) = value {
            if value.is_empty() || found.replace(value).is_some() {
                return Err("Plano de execução possui core ausente ou ambíguo.".to_owned());
            }
        }
    }
    found.ok_or_else(|| "Plano não contém o caminho do core libretro.".to_owned())
}

async fn run_worker(root: PathBuf, request: Value) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let python_root = root.join("python");
        if !python_root.join("ugee_ai/desktop_workflow.py").is_file() {
            return Err("Instale a versão atualizada do módulo Python do UGEE.".to_owned());
        }
        let executable = super::remaster::python_executable(&root);
        let mut child = Command::new(executable)
            .args(["-u", "-m", "ugee_ai.desktop_workflow"])
            .current_dir(&python_root)
            .env("PYTHONPATH", &python_root)
            .env("PYTHONIOENCODING", "utf-8")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|error| format!("Não foi possível iniciar Python: {error}"))?;
        let bytes = serde_json::to_vec(&request).map_err(|error| error.to_string())?;
        if let Some(mut stdin) = child.stdin.take() {
            if let Err(error) = stdin.write_all(&bytes) {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("Falha ao enviar solicitação Python: {error}"));
            }
        }
        let result = child
            .wait_with_output()
            .map_err(|error| error.to_string())?;
        if !result.status.success() {
            let detail = String::from_utf8_lossy(&result.stderr);
            return Err(format!("Fluxo de remasterização: {}", detail.trim()));
        }
        serde_json::from_slice(&result.stdout)
            .map_err(|error| format!("Resposta inválida do worker: {error}"))
    })
    .await
    .map_err(|error| format!("Worker interrompido: {error}"))?
}

#[tauri::command]
pub(super) async fn run_remaster_workflow(
    systems_path: String,
    request: Value,
) -> Result<Value, String> {
    if !matches!(
        request.get("action").and_then(Value::as_str),
        Some("prepare" | "inspect" | "comparison" | "review" | "package" | "validate")
    ) {
        return Err("Ação de remasterização não permitida.".to_owned());
    }
    let root = super::remaster::installation_root(&systems_path)?;
    run_worker(root, request).await
}

#[tauri::command]
pub(super) async fn capture_remaster_reference(
    app: tauri::AppHandle,
    desktop_runtime: tauri::State<'_, std::sync::Mutex<super::DesktopRuntime>>,
    selection: CaptureSelection,
    recipe: String,
    frames: Vec<u32>,
    authorized: bool,
) -> Result<Value, String> {
    if !authorized
        || frames.is_empty()
        || frames.len() > 6
        || frames.iter().any(|&n| n == 0 || n > 3600)
    {
        return Err(
            "Confirme a autorização e selecione de 1 a 6 frames entre 1 e 3600.".to_owned(),
        );
    }
    {
        let runtime = desktop_runtime
            .lock()
            .map_err(|_| "Gerenciador de sessões indisponível.".to_owned())?;
        if runtime
            .session_core
            .as_ref()
            .is_some_and(ugee_core::UgeeCore::has_active_sessions)
        {
            return Err("Encerre os jogos em execução antes de capturar referências.".to_owned());
        }
    }
    let root = super::remaster::installation_root(&selection.systems_path)?;
    let prepared = super::prepare_game_execution(
        app,
        selection.systems_path,
        selection.settings_path,
        selection.platform_key,
        selection.gamelist_path,
        selection.entry_index,
        selection.emulator_id,
        selection.core_id,
        selection.runtime_bindings,
        "original".to_owned(),
    )?;
    let platform: String = prepared
        .platform_id
        .chars()
        .filter(|c| c.is_ascii_alphanumeric())
        .flat_map(char::to_lowercase)
        .collect();
    if platform != "atari2600" || !prepared.emulator_id.eq_ignore_ascii_case("libretro") {
        return Err("Captura automática nesta versão: Atari 2600 / RetroArch / Stella.".to_owned());
    }
    let executable = retroarch_path(&root, &prepared.program)?;
    let core = local_path(&root, core_argument(&prepared.args)?)?;
    let rom = local_path(&root, &prepared.game_path)?;
    run_worker(
        root,
        json!({
            "action": "capture", "recipe": recipe, "frames": frames, "authorized": authorized,
            "rom": rom, "executable": executable, "core": core,
        }),
    )
    .await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_only_unambiguous_core_argument() {
        assert_eq!(
            core_argument(&["-L".into(), "core.dll".into()]).unwrap(),
            "core.dll"
        );
        assert_eq!(
            core_argument(&["--libretro=core.dll".into()]).unwrap(),
            "core.dll"
        );
        assert!(core_argument(&["-L".into()]).is_err());
        assert!(core_argument(&["-L".into(), "a.dll".into(), "--libretro=b.dll".into()]).is_err());
        assert!(core_argument(&["game.a26".into()]).is_err());
    }
}
