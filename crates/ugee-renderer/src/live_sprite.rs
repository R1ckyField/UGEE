//! Conservative, platform-independent replacement of exact native frame regions.
//! The incoming frame is never modified. Only Evolution can enable replacements.
use crate::{FrameImage, RendererError, SpriteAtlasManifest, SpriteFrame, VisualProfile};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{borrow::Cow, collections::HashSet, io::Cursor};

const MAX_PIXELS: u64 = 16_000_000;
const MAX_JSON: usize = 4 * 1024 * 1024;
const MAX_PNG: usize = 64 * 1024 * 1024;

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Metadata {
    format_version: u32,
    game: Identity,
    visual_plan: Plan,
    assets: Vec<Asset>,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Identity {
    rom_sha256: String,
}
#[derive(Deserialize)]
struct Plan {
    scale: u32,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Asset {
    id: String,
    rect: [u32; 4],
    #[serde(default)]
    live_match: Option<LiveMatch>,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct LiveMatch {
    rgba_sha256: String,
    frame_size: [u32; 2],
    background_rgb: Option<[u8; 3]>,
}
struct Rule {
    rect: [u32; 4],
    fingerprint: [u8; 32],
    frame_size: [u32; 2],
    background: Option<[u8; 3]>,
    sprite: SpriteFrame,
}

/// Result includes diagnostics without modifying the emulator's original buffer.
pub struct LiveSpriteFrame<'a> {
    pub frame: Cow<'a, FrameImage>,
    pub applied: usize,
    pub ambiguous: usize,
}

pub struct LiveSpriteRuntime {
    atlas: FrameImage,
    scale: u32,
    rules: Vec<Rule>,
}
fn invalid(reason: impl Into<String>) -> RendererError {
    RendererError::InvalidConfiguration {
        reason: reason.into(),
    }
}
fn digest(value: &str) -> Result<[u8; 32], RendererError> {
    if value.len() != 64 || !value.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(invalid("SHA-256 inválido"));
    }
    let mut out = [0; 32];
    for (i, slot) in out.iter_mut().enumerate() {
        *slot = u8::from_str_radix(&value[i * 2..i * 2 + 2], 16)
            .map_err(|_| invalid("SHA-256 inválido"))?;
    }
    Ok(out)
}
fn within(rect: [u32; 4], size: [u32; 2]) -> bool {
    let [x, y, w, h] = rect;
    w > 0
        && h > 0
        && x.checked_add(w).is_some_and(|r| r <= size[0])
        && y.checked_add(h).is_some_and(|b| b <= size[1])
}
fn overlaps(a: [u32; 4], b: [u32; 4]) -> bool {
    a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3]
}
fn range(width: u32, x: u32, y: u32, length: u32) -> std::ops::Range<usize> {
    let start = (y as usize * width as usize + x as usize) * 4;
    start..start + length as usize * 4
}

impl LiveSpriteRuntime {
    /// Load assets from the same validated package. The caller supplies the SHA-256
    /// of the actual loaded ROM, not a value copied from the remaster metadata.
    pub fn from_assets(
        actual_rom_sha256: &str,
        metadata_json: &[u8],
        atlas_json: &str,
        atlas_png: &[u8],
    ) -> Result<Self, RendererError> {
        if metadata_json.len() > MAX_JSON || atlas_png.len() > MAX_PNG {
            return Err(invalid("asset excede o limite de leitura"));
        }
        let metadata: Metadata =
            serde_json::from_slice(metadata_json).map_err(|e| invalid(e.to_string()))?;
        if metadata.format_version != 1
            || digest(actual_rom_sha256)? != digest(&metadata.game.rom_sha256)?
        {
            return Err(invalid("versão ou SHA-256 da ROM incompatível"));
        }
        if !matches!(metadata.visual_plan.scale, 2 | 4) || metadata.assets.len() > 256 {
            return Err(invalid("escala ou quantidade de assets inválida"));
        }
        let atlas =
            SpriteAtlasManifest::from_json_str(atlas_json).map_err(|e| invalid(e.to_string()))?;
        let sha = atlas
            .texture_sha256
            .as_deref()
            .ok_or_else(|| invalid("atlas sem SHA-256"))?;
        if digest(sha)? != <[u8; 32]>::from(Sha256::digest(atlas_png)) {
            return Err(invalid("SHA-256 da textura diverge"));
        }
        if u64::from(atlas.width) * u64::from(atlas.height) > MAX_PIXELS {
            return Err(invalid("atlas excede limite de pixels ao vivo"));
        }
        let mut decoder = png::Decoder::new(Cursor::new(atlas_png));
        decoder.set_transformations(png::Transformations::normalize_to_color8());
        let mut reader = decoder.read_info().map_err(|e| invalid(e.to_string()))?;
        if reader.info().width != atlas.width
            || reader.info().height != atlas.height
            || reader.info().animation_control.is_some()
        {
            return Err(invalid("dimensões ou formato PNG incompatível"));
        }
        let mut bytes = vec![
            0;
            reader
                .output_buffer_size()
                .ok_or_else(|| invalid("PNG grande demais"))?
        ];
        let info = reader
            .next_frame(&mut bytes)
            .map_err(|e| invalid(e.to_string()))?;
        if info.color_type != png::ColorType::Rgba || info.bit_depth != png::BitDepth::Eight {
            return Err(invalid("atlas deve usar RGBA8"));
        }
        bytes.truncate(info.buffer_size());
        let atlas_image = FrameImage::new(atlas.width, atlas.height, bytes)?;
        let mut rules = Vec::new();
        let mut ids = HashSet::new();
        let scale = metadata.visual_plan.scale;
        let mut total = 0u64;
        for asset in metadata.assets {
            if !ids.insert(asset.id.clone()) {
                return Err(invalid("asset duplicado"));
            }
            let Some(matcher) = asset.live_match else {
                continue;
            };
            let sprite = atlas
                .sprites
                .iter()
                .find(|s| s.id == asset.id)
                .ok_or_else(|| invalid("asset ausente da atlas"))?;
            if !within(asset.rect, matcher.frame_size)
                || u64::from(matcher.frame_size[0]) * u64::from(matcher.frame_size[1])
                    > MAX_PIXELS / u64::from(scale * scale)
                || asset.rect[2].checked_mul(scale) != Some(sprite.width)
                || asset.rect[3].checked_mul(scale) != Some(sprite.height)
            {
                return Err(invalid("geometria incompatível"));
            }
            total += u64::from(sprite.width) * u64::from(sprite.height);
            if total > MAX_PIXELS {
                return Err(invalid("limite de pixels por frame excedido"));
            }
            rules.push(Rule {
                rect: asset.rect,
                fingerprint: digest(&matcher.rgba_sha256)?,
                frame_size: matcher.frame_size,
                background: matcher.background_rgb,
                sprite: sprite.clone(),
            });
        }
        Ok(Self {
            atlas: atlas_image,
            scale,
            rules,
        })
    }

    pub fn rule_count(&self) -> usize {
        self.rules.len()
    }

    /// Match every rule against the unmodified source. Ambiguous/overlapping
    /// matches all fall back to original. Non-Evolution and misses borrow frame.
    pub fn process<'a>(
        &self,
        frame: &'a FrameImage,
        profile: VisualProfile,
    ) -> Result<LiveSpriteFrame<'a>, RendererError> {
        let fallback = |ambiguous| LiveSpriteFrame {
            frame: Cow::Borrowed(frame),
            applied: 0,
            ambiguous,
        };
        if profile != VisualProfile::Evolution {
            return Ok(fallback(0));
        }
        let mut matched = Vec::new();
        for rule in &self.rules {
            if rule.frame_size != [frame.width(), frame.height()] {
                continue;
            }
            let [x, y, w, h] = rule.rect;
            let mut hash = Sha256::new();
            for row in y..y + h {
                hash.update(&frame.pixels()[range(frame.width(), x, row, w)]);
            }
            if <[u8; 32]>::from(hash.finalize()) == rule.fingerprint {
                matched.push(rule);
            }
        }
        let mut safe = Vec::new();
        let mut ambiguous = 0;
        for (i, rule) in matched.iter().enumerate() {
            if matched
                .iter()
                .enumerate()
                .any(|(j, other)| i != j && overlaps(rule.rect, other.rect))
            {
                ambiguous += 1;
            } else {
                safe.push(*rule);
            }
        }
        if safe.is_empty() {
            return Ok(fallback(ambiguous));
        }
        let width = frame
            .width()
            .checked_mul(self.scale)
            .ok_or_else(|| invalid("largura excedida"))?;
        let height = frame
            .height()
            .checked_mul(self.scale)
            .ok_or_else(|| invalid("altura excedida"))?;
        if u64::from(width) * u64::from(height) > MAX_PIXELS {
            return Err(invalid("frame HD excede limite de pixels"));
        }
        let mut out = vec![0; width as usize * height as usize * 4];
        for y in 0..frame.height() {
            let source = &frame.pixels()[range(frame.width(), 0, y, frame.width())];
            let first = range(width, 0, y * self.scale, width);
            for (pixel, block) in source
                .chunks_exact(4)
                .zip(out[first.clone()].chunks_exact_mut(self.scale as usize * 4))
            {
                for dest in block.chunks_exact_mut(4) {
                    dest.copy_from_slice(pixel);
                }
            }
            for row in 1..self.scale {
                out.copy_within(
                    first.clone(),
                    range(width, 0, y * self.scale + row, width).start,
                );
            }
        }
        for rule in &safe {
            let sprite = &rule.sprite;
            for y in 0..sprite.height {
                let src = &self.atlas.pixels()
                    [range(self.atlas.width(), sprite.x, sprite.y + y, sprite.width)];
                let dst = &mut out[range(
                    width,
                    rule.rect[0] * self.scale,
                    rule.rect[1] * self.scale + y,
                    sprite.width,
                )];
                if let Some(bg) = rule.background {
                    for (source, target) in src.chunks_exact(4).zip(dst.chunks_exact_mut(4)) {
                        let a = u32::from(source[3]);
                        for c in 0..3 {
                            target[c] =
                                ((u32::from(source[c]) * a + u32::from(bg[c]) * (255 - a) + 127)
                                    / 255) as u8;
                        }
                        target[3] = 255;
                    }
                } else {
                    dst.copy_from_slice(src);
                }
            }
        }
        Ok(LiveSpriteFrame {
            frame: Cow::Owned(FrameImage::new(width, height, out)?),
            applied: safe.len(),
            ambiguous,
        })
    }
}
