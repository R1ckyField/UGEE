//! Resolve a coherent set of active replacement assets via PackageManager.
use std::{fs::File, io::Read};
use ugee_packages::{PackageManager, ResolvedHdAsset};
use ugee_renderer::{LiveSpriteRuntime, VisualProfile};

fn read(asset: &ResolvedHdAsset, max: u64) -> Result<Vec<u8>, String> {
    let file = File::open(&asset.resolved_path).map_err(|e| e.to_string())?;
    let mut bytes = Vec::new();
    file.take(max + 1)
        .read_to_end(&mut bytes)
        .map_err(|e| e.to_string())?;
    if bytes.len() as u64 > max {
        return Err("asset excede limite de leitura".into());
    }
    Ok(bytes)
}

/// Load a snapshot of the active Evolution package. Pass the SHA-256 calculated
/// from the ROM actually loaded by the emulator. Other profiles do not resolve
/// replacement files. Missing packages fall back; inconsistent ones error.
pub fn load_active_live_sprites(
    manager: &PackageManager,
    game_id: &str,
    platform_id: &str,
    actual_rom_sha256: &str,
    profile: VisualProfile,
) -> Result<Option<LiveSpriteRuntime>, String> {
    if profile != VisualProfile::Evolution {
        return Ok(None);
    }
    let resolve = |id| {
        manager
            .resolve_asset(game_id, platform_id, id, "")
            .map_err(|e| e.to_string())
    };
    let metadata = resolve("metadata/remaster.json")?;
    if metadata.used_original_fallback {
        return Ok(None);
    }
    let atlas = resolve("metadata/sprite-atlas.json")?;
    let texture = resolve("assets/atlas.png")?;
    for asset in [&atlas, &texture] {
        if asset.used_original_fallback
            || asset.package_id != metadata.package_id
            || asset.package_version != metadata.package_version
        {
            return Err("assets de remaster ausentes ou provenientes de pacotes diferentes".into());
        }
    }
    let atlas_json =
        String::from_utf8(read(&atlas, 4 * 1024 * 1024)?).map_err(|e| e.to_string())?;
    let manifest = ugee_renderer::SpriteAtlasManifest::from_json_str(&atlas_json)
        .map_err(|e| e.to_string())?;
    if manifest.texture != "assets/atlas.png" {
        return Err("caminho da atlas incompatível".into());
    }
    let runtime = LiveSpriteRuntime::from_assets(
        actual_rom_sha256,
        &read(&metadata, 4 * 1024 * 1024)?,
        &atlas_json,
        &read(&texture, 64 * 1024 * 1024)?,
    )
    .map_err(|e| e.to_string())?;
    Ok(Some(runtime))
}
