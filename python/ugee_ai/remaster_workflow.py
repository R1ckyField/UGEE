"""Fluxo local, auditável e independente de plataforma para remaster de arte autorizada.

A captura e o mapeamento de elementos dependem da plataforma/emulador. A receita
registra evidências reais fornecidas pelo operador; este módulo não inventa
identidades de ROM, não executa ROMs nem afirma que um adaptador existe.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import tempfile
import time
from pathlib import Path

from PIL import Image

from . import sprite_pipeline as sprites
from .remaster import _write_ugeehd, validate_ugeehd_package

PROFILES = {
    "original": {"renderer": "original", "replacement": None},
    "aprimorado_hd": {"renderer": "aprimorado_hd", "replacement": None, "scale": [2, 4]},
    "crt_classic": {"renderer": "crt_classic", "replacement": None},
    "evolution": {"renderer": "evolution", "replacement": "metadata/sprite-atlas.json"},
}
CATEGORIES = {"character", "scenario", "object", "hud", "sprite", "animation", "palette", "screen"}
ID = re.compile(r"^[a-z][a-z0-9-]{0,79}$")
VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
HASH = re.compile(r"^[0-9a-f]{64}$")
REVIEW_CHECKS = ("captures_authentic", "visual_fidelity", "animation", "controls", "renderer", "shaders", "performance")
MAX_FILE = 64 * 1024 * 1024
MAX_WORK_BYTES = 512 * 1024 * 1024
MAX_ITEMS = 256
MAX_PIXELS = 16_000_000


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _id(value, field):
    _require(isinstance(value, str) and bool(ID.fullmatch(value)), f"{field}: identificador inválido")
    return value


def _text(value, field):
    _require(isinstance(value, str) and bool(value.strip()), f"{field}: informação obrigatória")
    return value.strip()


def _json(path):
    _require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 4 * 1024 * 1024,
             f"JSON ausente ou inválido: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _sha(path):
    return sprites._sha256(path)


def _local(root, relative, *, max_bytes=MAX_FILE):
    _require(isinstance(relative, str) and relative and "\\" not in relative and ":" not in relative,
             "caminho de entrada deve ser relativo e portátil")
    parts = relative.split("/")
    _require(all(p not in {"", ".", ".."} for p in parts), f"caminho inseguro: {relative}")
    current = root
    for part in parts:
        current = current / part
        _require(not current.is_symlink(), f"link simbólico não aceito: {relative}")
    _require(current.is_file() and current.stat().st_size <= max_bytes, f"arquivo ausente ou grande demais: {relative}")
    return current


def _image(path):
    with Image.open(path) as source:
        _require(source.format == "PNG" and source.width * source.height <= MAX_PIXELS,
                 f"esperado PNG estático de até {MAX_PIXELS} pixels: {path.name}")
        _require(getattr(source, "n_frames", 1) == 1, "use frames PNG separados para animação")
        source.load()
        return source.convert("RGBA")


def _int(value):
    return type(value) is int


def _inventory(root):
    files = {}
    total = 0
    for path in sorted(root.rglob("*")):
        _require(not path.is_symlink(), f"link simbólico em {path.name}")
        if path.is_file() and path.relative_to(root).as_posix() not in {"report.json", "review.json"}:
            size = path.stat().st_size
            total += size
            _require(size <= MAX_FILE and total <= MAX_WORK_BYTES, "limite de dados do trabalho excedido")
            files[path.relative_to(root).as_posix()] = {"bytes": size, "sha256": _sha(path)}
    return files


def _prepare(recipe_path, staging):
    start = time.perf_counter()
    recipe = _json(recipe_path)
    _require(recipe.get("formatVersion") == 1 and recipe.get("authorizedAssets") is True,
             "receita v1 e declaração de autorização dos recursos são obrigatórias")
    root = recipe_path.parent.resolve()
    game = recipe["game"]
    game_id = _id(game["id"], "game.id")
    platform = _id(game["platform"], "game.platform")
    title, region, emulator, core = (_text(game.get(k), f"game.{k}") for k in ("title", "region", "emulator", "core"))
    rom = _local(root, game["rom"], max_bytes=4 * 1024 * 1024 * 1024)
    expected = game.get("sha256")
    _require(isinstance(expected, str) and HASH.fullmatch(expected), "SHA-256 esperado da ROM obrigatório")
    digest = _sha(rom)
    _require(digest == expected, "SHA-256 da ROM diverge da receita")
    identity = {"id": game_id, "title": title, "platform": platform, "region": region,
                "emulator": emulator, "core": core, "romSha256": digest, "romBytes": rom.stat().st_size,
                "metadataOrigin": "operator_declared", "characteristics": _text(game.get("characteristics"), "game.characteristics")}
    plan = recipe["visualPlan"]
    scale = plan.get("scale")
    _require(_int(scale) and scale in (2, 4), "visualPlan.scale deve ser 2 ou 4")
    for field in ("style", "sharpness", "proportions", "colors", "direction"):
        _text(plan.get(field), f"visualPlan.{field}")
    resolution = plan.get("targetResolution")
    _require(isinstance(resolution, list) and len(resolution) == 2 and
             all(_int(n) and 1 <= n <= 8192 for n in resolution), "resolução alvo inválida")
    minimum_fps, minimum_frames = plan.get("minimumFps"), plan.get("minimumFrames")
    _require(type(minimum_fps) in (int, float) and math.isfinite(minimum_fps) and 0 < minimum_fps <= 1000,
             "visualPlan.minimumFps inválido")
    _require(_int(minimum_frames) and 1 <= minimum_frames <= 1_000_000, "visualPlan.minimumFrames inválido")
    version = recipe.get("packageVersion")
    _require(isinstance(version, str) and VERSION.fullmatch(version), "packageVersion deve ser MAJOR.MINOR.PATCH")

    # Preserve referências intactas e documente a procedência; não as inclua no pacote.
    captures = {}
    capture_records = []
    captures_dir = staging / "references"
    captures_dir.mkdir()
    _require(0 < len(recipe["captures"]) <= MAX_ITEMS, "cadastre de 1 a 256 capturas")
    for item in recipe["captures"]:
        name = _id(item["id"], "capture.id")
        _require(name not in captures, f"captura duplicada: {name}")
        path = _local(root, item["path"])
        image = _image(path)
        size = item.get("resolution")
        _require(size == list(image.size), f"resolução divergente em {name}")
        origin = _text(item.get("origin"), f"capture.{name}.origin")
        scene = _text(item.get("scene"), f"capture.{name}.scene")
        destination = captures_dir / f"{name}.png"
        shutil.copyfile(path, destination)
        captures[name] = destination
        metadata = sprites.inspect_sprite_image(destination)
        if "sha256" in item:
            _require(item["sha256"] == metadata["sha256"], f"SHA-256 da captura diverge: {name}")
        metadata.pop("path", None)
        capture_records.append({"id": name, "origin": origin, "scene": scene, **metadata})

    # Inventário sem alegar deteção semântica automática: o operador mapeia as regiões.
    entries = recipe["assets"]
    _require(isinstance(entries, list) and 0 < len(entries) <= MAX_ITEMS, "cadastre de 1 a 256 assets")
    coverage = recipe.get("notApplicable", {})
    _require(isinstance(coverage, dict) and set(coverage) <= CATEGORIES, "notApplicable inválido")
    for category, reason in coverage.items():
        _text(reason, f"notApplicable.{category}")
    originals, hd, evolution, comparisons = (staging / x for x in ("originals", "hd", "evolution", "comparisons"))
    for folder in (originals, hd, evolution, comparisons):
        folder.mkdir()
    ids, categories, frames, records = set(), set(), {}, []
    aggregate_pixels = 0
    for item in entries:
        name = _id(item["id"], "asset.id")
        _require(name not in ids, f"asset duplicado: {name}")
        ids.add(name)
        category = item.get("category")
        _require(category in CATEGORIES, f"categoria inválida: {category}")
        categories.add(category)
        source_id = item.get("capture")
        _require(source_id in captures, f"captura desconhecida: {source_id}")
        image = _image(captures[source_id])
        rect = item.get("rect")
        _require(isinstance(rect, list) and len(rect) == 4 and all(_int(n) for n in rect), f"rect inválido: {name}")
        x, y, w, h = rect
        _require(x >= 0 and y >= 0 and w > 0 and h > 0 and x+w <= image.width and y+h <= image.height,
                 f"recorte fora da referência: {name}")
        aggregate_pixels += w*h*scale*scale
        _require(aggregate_pixels <= MAX_PIXELS, "limite agregado de pixels HD excedido")
        crop = image.crop((x, y, x+w, y+h))
        # Hash the untouched native RGBA bytes, not the PNG or masked crop.
        native_sha = hashlib.sha256(crop.tobytes()).hexdigest()
        native_opaque = crop.getchannel("A").getextrema() == (255, 255)
        if item.get("backgroundColor") is not None:
            tolerance = item.get("backgroundTolerance", 0)
            _require(_int(tolerance) and 0 <= tolerance <= 255, "tolerância de fundo inválida")
            crop, _ = sprites.remove_background_color(crop, item["backgroundColor"], tolerance)
        _require(crop.getchannel("A").getbbox() is not None, f"asset original vazio: {name}")
        pivot = item.get("pivot")
        _require(isinstance(pivot, list) and len(pivot) == 2 and
                 all(type(p) in (int, float) and math.isfinite(p) and 0 <= p <= 1 for p in pivot), f"pivô inválido: {name}")
        layer = item.get("layer")
        _require(_int(layer) and -32768 <= layer <= 32767, f"camada inválida: {name}")
        animation = item.get("animation")
        if animation is not None:
            group = _id(animation["id"], "animation.id")
            index, duration = animation.get("frame"), animation.get("durationMs")
            _require(_int(index) and 0 <= index < MAX_ITEMS and _int(duration) and 1 <= duration <= 60000,
                     f"frame/duração inválidos: {name}")
            group_frames = frames.setdefault(group, {})
            _require(index not in group_frames, f"frame duplicado: {group}/{index}")
            group_frames[index] = name
        crop_path = originals / f"{name}.png"
        crop.save(crop_path)
        size_hd = (w*scale, h*scale)
        baseline = crop.resize(size_hd, Image.Resampling.NEAREST)
        baseline.save(hd / f"{name}.png")
        # Evolução é arte independente, fornecida pelo operador, não um filtro.
        candidate = _image(_local(root, item["evolutionImage"]))
        _require(candidate.size == size_hd, f"dimensões da arte Evolução divergentes: {name}; esperado {size_hd}")
        _require(candidate.getchannel("A").getbbox() is not None, f"asset Evolução vazio: {name}")
        if crop.getchannel("A").getextrema()[0] == 0:
            _require(candidate.getchannel("A").getextrema()[0] == 0, f"transparência perdida: {name}")
        candidate_path = evolution / f"{name}.png"
        candidate.save(candidate_path)
        comparison = Image.new("RGBA", (size_hd[0]*2, size_hd[1]), (40, 45, 53, 255))
        comparison.alpha_composite(baseline, (0, 0))
        comparison.alpha_composite(candidate, (size_hd[0], 0))
        comparison.save(comparisons / f"{name}.png")
        info = sprites.inspect_sprite_image(crop_path)
        info.pop("path", None)
        # A color-key is an explicit operator assertion of a flat background.
        # If no key was supplied, transparent candidates cannot erase opaque pixels safely.
        live = None
        key = item.get("backgroundColor")
        if key is not None and item.get("backgroundTolerance", 0) == 0 and native_opaque:
            rgb = sprites.parse_color(key) if isinstance(key, str) else list(key)
            _require(len(rgb) == 3 and all(_int(v) and 0 <= v <= 255 for v in rgb), "cor-chave inválida")
            live = {"rgbaSha256": native_sha, "frameSize": list(image.size), "backgroundRgb": list(rgb)}
        elif key is None and (not native_opaque or candidate.getchannel("A").getextrema() == (255, 255)):
            live = {"rgbaSha256": native_sha, "frameSize": list(image.size), "backgroundRgb": None}
        records.append({"liveMatch": live, "id": name, "category": category, "capture": source_id, "rect": rect,
                        "pivot": pivot, "layer": layer, "animation": animation, "original": info,
                        "evolutionSha256": _sha(candidate_path), "hdSize": list(size_hd)})
    _require(categories.isdisjoint(coverage) and categories | set(coverage) == CATEGORIES,
             f"documente categorias restantes em notApplicable: {sorted(CATEGORIES-categories-set(coverage))}")
    for name, group_frames in frames.items():
        _require(sorted(group_frames) == list(range(len(group_frames))), f"animação com frames ausentes: {name}")

    runtime = staging / "runtime"
    sprites.build_sprite_atlas(evolution, runtime, infer_animation=False)
    atlas_path = runtime / "metadata" / "sprite-atlas.json"
    atlas = _json(atlas_path)
    by_id = {record["id"]: record for record in records}
    for frame in atlas["sprites"]:
        record = by_id[frame["id"]]
        frame["pivotX"], frame["pivotY"] = record["pivot"]
        # Não inferir animações pelo nome de arquivo: a receita é a fonte.
        frame.pop("animation", None)
        frame.pop("frameIndex", None)
        if record["animation"]:
            frame["animation"] = record["animation"]["id"]
            frame["frameIndex"] = record["animation"]["frame"]
    _write(atlas_path, atlas)
    validation = sprites.validate_sprite_atlas(atlas_path, runtime)
    validation["texture"] = atlas["texture"]
    _write(runtime / "metadata" / "remaster.json", {
        "formatVersion": 1, "game": identity, "visualPlan": plan, "profiles": PROFILES,
        "assets": records, "notApplicable": coverage, "packageVersion": version,
        "runtimeNote": "Correspondência exata de recortes RGBA na posição cadastrada; a apresentação ao vivo depende de um backend de frames.",
    })
    files = _inventory(staging)
    _require(_sha(rom) == digest, "ROM alterada durante a preparação")
    report = {
        "formatVersion": 1, "state": "awaiting_review", "game": identity, "packageVersion": version,
        "captures": capture_records, "assets": records, "profiles": PROFILES, "visualPlan": plan,
        "files": files, "validation": {"atlas": validation, "cpuPreparationMs": round((time.perf_counter()-start)*1000, 1),
                                        "gpu": "requires_runtime_review", "shaders": "requires_runtime_review"},
        "stages": {str(i): "prepared" for i in range(1, 8)} | {"8": "cpu_validated_runtime_pending", "9": "awaiting_review", "10": "blocked"},
        "reviewInstructions": "Comparações: esquerda original ampliado; direita arte Evolução. Teste emulador, controles, shaders e FPS.",
    }
    _write(staging / "report.json", report)
    return report


def prepare(recipe, output):
    recipe, output = Path(recipe).absolute(), Path(output).absolute()
    _require(not output.exists() and not output.is_symlink(), "saída deve ser nova; não sobrescrevemos trabalhos")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ugee-remaster-", dir=output.parent) as tmp:
        staging = Path(tmp) / "work"
        staging.mkdir()
        report = _prepare(recipe, staging)
        _require(not output.exists(), "saída criada durante a preparação")
        staging.rename(output)
    return {"work": str(output), "reportSha256": _sha(output / "report.json"), "state": report["state"],
            "assets": len(report["assets"]), "reviewChecks": list(REVIEW_CHECKS)}


def _validate_runtime_data(data, report):
    _require(isinstance(data, dict), "aprovação exige relatório de teste dos quatro perfis")
    _require(data.get("romSha256") == report["game"]["romSha256"], "teste de runtime vinculado a outra ROM")
    _require(data.get("reportSha256") is not None, "relatório de runtime sem vínculo à preparação")
    _text(data.get("hardware"), "runtime.hardware")
    _text(data.get("emulator"), "runtime.emulator")
    _text(data.get("core"), "runtime.core")
    _require(data["emulator"] == report["game"]["emulator"] and data["core"] == report["game"]["core"],
             "emulador/core do teste divergem da identificação")
    profiles = data.get("profiles")
    _require(isinstance(profiles, dict) and set(profiles) == set(PROFILES), "teste deve cobrir os quatro perfis")
    for profile, entry in profiles.items():
        fps, count = entry.get("fps"), entry.get("frames")
        _require(type(fps) in (int, float) and math.isfinite(fps) and fps >= report["visualPlan"]["minimumFps"],
                 f"FPS abaixo da meta: {profile}")
        _require(_int(count) and count >= report["visualPlan"]["minimumFrames"], f"amostra insuficiente: {profile}")
        for check in ("shaderValid", "controlsPassed", "visualPassed", "animationPassed"):
            _require(entry.get(check) is True, f"falha de {check}: {profile}")
        _require(entry.get("replacementsActive") is (profile == "evolution"), f"isolamento de perfil falhou: {profile}")
    return data


def review(work, *, reviewer, decision, checks, notes, runtime_report=None):
    work = Path(work)
    _require(work.is_dir() and not work.is_symlink(), "trabalho inválido")
    report = _json(work / "report.json")
    _require(report["state"] == "awaiting_review" and _inventory(work) == report["files"], "trabalho alterado desde a preparação")
    _require(decision in {"approved", "rejected"}, "decisão inválida")
    _require(set(checks) <= set(REVIEW_CHECKS), "check desconhecido")
    evidence = None
    if decision == "approved":
        _require(set(checks) == set(REVIEW_CHECKS), "aprovação exige todos os testes visuais e de runtime")
        _require(runtime_report is not None, "aprovação exige relatório de teste dos quatro perfis")
        evidence = _validate_runtime_data(_json(Path(runtime_report)), report)
        _require(evidence["reportSha256"] == _sha(work / "report.json"), "teste vinculado a outro trabalho")
    record = {"reviewer": _text(reviewer, "reviewer"), "decision": decision,
              "checks": sorted(set(checks)), "notes": _text(notes, "notes"),
              "reportSha256": _sha(work / "report.json"), "runtimeEvidence": evidence}
    # Rejeição ou alteração obriga a criar um novo trabalho; não sobrescreva a decisão.
    with (work / "review.json").open("x", encoding="utf-8") as out:
        json.dump(record, out, ensure_ascii=False, indent=2)
    return record


def package(work, output):
    work, output = Path(work), Path(output)
    _require(work.is_dir() and not work.is_symlink(), "trabalho inválido")
    _require(not output.resolve().is_relative_to(work.resolve()), "pacote deve ficar fora do trabalho")
    _require(output.suffix == ".ugeehd", "saída deve ter extensão .ugeehd")
    report, approval = _json(work / "report.json"), _json(work / "review.json")
    _require(approval.get("decision") == "approved" and set(approval.get("checks", [])) == set(REVIEW_CHECKS)
             and approval.get("reportSha256") == _sha(work / "report.json"), "aprovação ausente ou desatualizada")
    evidence = _validate_runtime_data(approval.get("runtimeEvidence"), report)
    _require(evidence["reportSha256"] == _sha(work / "report.json"), "teste vinculado a outro trabalho")
    _require(_inventory(work) == report["files"], "arquivos modificados após preparação")
    runtime = work / "runtime"
    sprites.validate_sprite_atlas(runtime / "metadata" / "sprite-atlas.json", runtime)
    # Somente recursos de execução e metadados, jamais ROM nem captura original.
    files = [(p, p.relative_to(runtime).as_posix(), "texture" if p.suffix == ".png" else "other")
             for p in sorted(runtime.rglob("*")) if p.is_file()]
    identity = report["game"]
    result = _write_ugeehd(output, identity["id"], identity["platform"], f'{identity["id"]}-evolution',
                           f'{identity["title"]} — Evolução', report["packageVersion"], files,
                           f"ROM SHA-256: {identity['romSha256']}; report SHA-256: {approval['reportSha256']}; revisão: {approval['reviewer']}")
    validated = validate_ugeehd_package(output)
    return {"state": "packaged", "path": str(output), "sha256": result["sha256"],
            "assets": validated["assetsChecked"], "manifest": validated["manifest"],
            "stages": {str(i): "completed" for i in range(1, 11)}, "review": approval}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare", help="etapas 1–8: prepara referências, catálogo, HD, atlas e relatório")
    p.add_argument("recipe")
    p.add_argument("output")
    p = sub.add_parser("review", help="etapa 9: aprovação ou rejeição, com evidências")
    p.add_argument("work")
    p.add_argument("--reviewer", required=True)
    p.add_argument("--decision", required=True, choices=("approved", "rejected"))
    p.add_argument("--check", action="append", default=[], choices=REVIEW_CHECKS)
    p.add_argument("--notes", required=True)
    p.add_argument("--runtime-report", help="JSON com resultado dos quatro perfis; obrigatório para aprovar")
    p = sub.add_parser("package", help="etapa 10: empacota após revisão vinculada por hash")
    p.add_argument("work")
    p.add_argument("output")
    p = sub.add_parser("validate", help="verifica estrutura e integridade do pacote")
    p.add_argument("package")
    p.add_argument("--rom", help="confere o hash da ROM com a identificação do pacote deste workflow")
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            result = prepare(args.recipe, args.output)
        elif args.command == "review":
            result = review(args.work, reviewer=args.reviewer, decision=args.decision, checks=args.check, notes=args.notes, runtime_report=args.runtime_report)
        elif args.command == "package":
            result = package(args.work, args.output)
        else:
            result = validate_ugeehd_package(args.package)
            if args.rom:
                description = result["manifest"].get("description") or ""
                match = re.match(r"^ROM SHA-256: ([0-9a-f]{64});", description)
                _require(match is not None, "pacote não declara hash de ROM do workflow")
                actual = _sha(Path(args.rom))
                _require(actual == match.group(1), "pacote incompatível com a ROM informada")
                result["romSha256"] = actual
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Erro: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
