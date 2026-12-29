"""Bridge JSON local para o desktop e captura isolada RetroArch/Stella.

A captura usa exclusivamente ROM e executáveis locais autorizados, sem baixar
arte ou acessar a partida/saves normais. Capturas de inicialização não são
prova de cobertura de todas as cenas ou de resolução nativa.
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from . import remaster_workflow as workflow
from .remaster import validate_ugeehd_package

MAX_FRAMES = 3600
MAX_CAPTURES = 6
CAPTURE_TIMEOUT = 90
MAX_ROM = 4 * 1024 * 1024


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _regular(path):
    p = Path(path)
    _require(p.is_file() and not p.is_symlink(), f"Arquivo local inválido: {p}")
    return p.resolve()


def _config_quote(path):
    value = str(path).replace("\\", "/")
    _require(not any(ch in value for ch in ('"', "\r", "\n")), "Caminho incompatível com configuração RetroArch")
    return f'"{value}"'


def _capture_config(folder):
    # Sem configuração global, shaders, filtros, screenshots GPU ou gravação
    # de estado. Cada execução recebe seus diretórios privados.
    quoted = _config_quote(folder)
    return "\n".join([
        'config_save_on_exit = "false"',
        'video_fullscreen = "false"',
        'video_shader_enable = "false"',
        'video_filter = ""',
        'video_gpu_screenshot = "false"',
        'video_smooth = "false"',
        'video_scale_integer = "true"',
        'video_vsync = "false"',
        'audio_enable = "false"',
        'savestate_auto_load = "false"',
        'savestate_auto_save = "false"',
        'savestate_auto_index = "false"',
        'network_cmd_enable = "false"',
        'stdin_cmd_enable = "false"',
        'cheevos_enable = "false"',
        'rewind_enable = "false"',
        'savefiles_in_content_dir = "false"',
        'savestates_in_content_dir = "false"',
        f'savefile_directory = {quoted}',
        f'savestate_directory = {quoted}',
        f'system_directory = {quoted}',
        f'screenshot_directory = {quoted}',
        f'core_options_path = {_config_quote(folder / "core-options.cfg")}',
        '',
    ])


def capture_retroarch(recipe_path, rom_path, executable, core, frames, *, authorized):
    """Gera PNGs reais e uma nova receita; rodadas independentes desde o boot."""
    _require(authorized is True, "Confirme a autorização para capturar esta ROM")
    _require(isinstance(frames, list) and 1 <= len(frames) <= MAX_CAPTURES
             and all(type(n) is int and 1 <= n <= MAX_FRAMES for n in frames)
             and len(set(frames)) == len(frames), "Escolha de 1 a 6 frames distintos entre 1 e 3600")
    recipe_path, rom, exe, core = map(_regular, (recipe_path, rom_path, executable, core))
    _require(exe.stem.casefold() == "retroarch", "Captura automática disponível somente para RetroArch")
    _require(core.stem.casefold() in {"stella_libretro", "stella2014_libretro", "libstella_libretro", "libstella2014_libretro"},
             "Captura automática disponível somente para core Stella/Stella2014 original")
    _require(0 < rom.stat().st_size <= MAX_ROM, "ROM Atari fora do limite permitido de 4 MiB")
    recipe = workflow._json(recipe_path)
    _require(recipe.get("formatVersion") == 1 and recipe.get("authorizedAssets") is True,
             "Receita v1 e autorização dos recursos são obrigatórias")
    game = recipe["game"]
    _require(game.get("platform", "").replace("-", "").casefold() == "atari2600",
             "A receita deve identificar a plataforma Atari 2600")
    _require("retroarch" in game.get("emulator", "").casefold(), "A receita deve identificar RetroArch")
    declared_core = game.get("core", "").casefold().replace(" ", "").replace("-", "")
    _require("stella" in declared_core and ("stella2014" in declared_core) == ("stella2014" in core.stem.casefold()),
             "O core Stella/Stella2014 deve coincidir com a receita")
    recipe_rom = workflow._local(recipe_path.parent, game["rom"], max_bytes=MAX_ROM)
    digest = workflow._sha(rom)
    _require(workflow._sha(recipe_rom) == digest == game.get("sha256"), "ROM selecionada diverge do SHA-256 da receita")
    existing = recipe.get("captures", [])
    _require(isinstance(existing, list) and len(existing) + len(frames) <= workflow.MAX_ITEMS,
             "Limite de capturas da receita excedido")
    run_id = uuid.uuid4().hex[:12]
    folder = recipe_path.parent / f"capture-{run_id}"
    next_recipe = recipe_path.parent / f"recipe-captured-{run_id}.json"
    records = []
    folder.mkdir()
    created_recipe = False
    try:
        with tempfile.TemporaryDirectory(prefix="ugee-retroarch-") as temporary:
            private = Path(temporary).resolve()
            # Cópia descartável: mesmo que o core tente gravar próximo à ROM,
            # o conteúdo original e saves do jogador permanecem separados.
            copied_rom = private / ("game" + rom.suffix.lower())
            shutil.copyfile(rom, copied_rom)
            _require(workflow._sha(copied_rom) == digest, "ROM alterada durante a cópia")
            for n in sorted(frames):
                session = private / f"frame-{n}"
                session.mkdir()
                config = session / "capture.cfg"
                config.write_text(_capture_config(session), encoding="utf-8")
                capture = folder / f"frame-{n:04d}.png"
                log = session / "retroarch.log"
                args = [str(exe), "--config", str(config), "-L", str(core),
                        f"--max-frames={n}", "--max-frames-ss", f"--max-frames-ss-path={capture}", str(copied_rom)]
                try:
                    with log.open("wb") as output:
                        result = subprocess.run(args, cwd=private, stdout=output, stderr=subprocess.STDOUT,
                                                timeout=CAPTURE_TIMEOUT, check=False)
                except subprocess.TimeoutExpired as error:
                    raise ValueError(f"RetroArch excedeu o limite no frame {n}") from error
                if result.returncode != 0 or not capture.is_file() or capture.is_symlink():
                    with log.open("rb") as info:
                        info.seek(max(0, log.stat().st_size - 3000))
                        detail = info.read().decode("utf-8", errors="replace")
                    raise ValueError(f"RetroArch não produziu PNG no frame {n} (código {result.returncode}). {detail}")
                _require(capture.stat().st_size <= workflow.MAX_FILE, "Captura excede limite de arquivo")
                image = workflow._image(capture)
                records.append({"id": f"boot-{run_id}-{n}", "path": capture.relative_to(recipe_path.parent).as_posix(),
                                "resolution": list(image.size), "sha256": workflow._sha(capture),
                                "scene": f"Inicialização independente, frame solicitado {n}",
                                "origin": f"RetroArch/{core.stem}; --max-frames-ss; shader e captura GPU desativados; ROM {digest}"})
        _require(workflow._sha(rom) == digest, "ROM original alterada durante a captura")
        recipe["captures"] = [*existing, *records]
        # Não alterar a receita original nem os IDs de assets existentes.
        with next_recipe.open("x", encoding="utf-8") as output:
            created_recipe = True
            json.dump(recipe, output, ensure_ascii=False, indent=2)
        return {"state": "captured", "recipe": str(next_recipe), "captureDirectory": str(folder), "captures": records,
                "romSha256": digest, "note": "Confira resolução e cenas. IDs novos precisam ser vinculados aos recortes da receita."}
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        if created_recipe:
            next_recipe.unlink(missing_ok=True)
        raise


def dispatch(request):
    """Ações estritamente enumeradas; não existe execução de comandos arbitrários."""
    action = request.get("action")
    if action == "prepare":
        return workflow.prepare(request["recipe"], Path(request["parent"]) / f"remaster-{uuid.uuid4().hex[:12]}")
    if action in {"inspect", "comparison"}:
        work = Path(request["work"])
        _require(work.is_dir() and not work.is_symlink(), "Trabalho inválido")
        report = workflow._json(work / "report.json")
        _require(workflow._inventory(work) == report["files"], "Arquivos alterados após preparação")
        if action == "inspect":
            review_path = work / "review.json"
            decision = workflow._json(review_path).get("decision") if review_path.exists() else None
            return {"state": decision or "awaiting_review", "assets": [a["id"] for a in report["assets"]],
                    "reportSha256": workflow._sha(work / "report.json"), "game": report["game"]["title"]}
        asset = workflow._id(request["id"], "asset.id")
        _require(asset in {a["id"] for a in report["assets"]}, "Asset não pertence ao trabalho")
        file = workflow._local(work, f"comparisons/{asset}.png", max_bytes=8 * 1024 * 1024)
        return {"id": asset, "image": "data:image/png;base64," + base64.b64encode(file.read_bytes()).decode("ascii")}
    if action == "review":
        decision = request["decision"]
        checks = request.get("checks", [])
        return workflow.review(request["work"], reviewer=request["reviewer"], decision=decision,
                               checks=checks, notes=request["notes"], runtime_report=request.get("runtimeReport"))
    if action == "package":
        output = Path(request["parent"]) / f"remaster-{uuid.uuid4().hex[:12]}.ugeehd"
        return workflow.package(request["work"], output)
    if action == "validate":
        return validate_ugeehd_package(request["package"])
    if action == "capture":
        return capture_retroarch(request["recipe"], request["rom"], request["executable"], request["core"],
                                 request["frames"], authorized=request.get("authorized"))
    raise ValueError("Ação de remasterização desconhecida")


def main():
    try:
        request = json.load(sys.stdin)
        result = dispatch(request)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
