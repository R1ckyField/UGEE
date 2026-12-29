use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::borrow::Cow;
use ugee_renderer::{FrameImage, LiveSpriteRuntime, VisualProfile};

fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
const ROM: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

fn fixture() -> (Value, Value, Vec<u8>, FrameImage) {
    let mut png = Vec::new();
    {
        let mut encoder = png::Encoder::new(&mut png, 4, 2);
        encoder.set_color(png::ColorType::Rgba);
        encoder.set_depth(png::BitDepth::Eight);
        let mut writer = encoder.write_header().unwrap();
        writer
            .write_image_data(&[
                100, 0, 0, 128, 9, 9, 9, 0, 0, 200, 0, 255, 0, 200, 0, 255, 100, 0, 0, 128, 9, 9,
                9, 0, 0, 200, 0, 255, 0, 200, 0, 255,
            ])
            .unwrap();
    }
    let frame = FrameImage::new(2, 1, vec![10, 20, 30, 255, 50, 60, 70, 255]).unwrap();
    let metadata = json!({"formatVersion":1, "game":{"romSha256":ROM}, "visualPlan":{"scale":2},
        "assets":[{"id":"first","rect":[0,0,1,1],"liveMatch":{
            "rgbaSha256":sha(&frame.pixels()[..4]),"frameSize":[2,1],"backgroundRgb":[10,20,30]}}]});
    let atlas = json!({"format":"ugee-sprite-atlas","formatVersion":1,"texture":"assets/atlas.png",
    "textureSha256":sha(&png),"width":4,"height":2,"sprites":[
        {"id":"first","x":0,"y":0,"width":2,"height":2,"pivotX":0.5,"pivotY":0.5},
        {"id":"second","x":2,"y":0,"width":2,"height":2,"pivotX":0.5,"pivotY":0.5}
    ]});
    (metadata, atlas, png, frame)
}
fn runtime(m: &Value, a: &Value, png: &[u8]) -> LiveSpriteRuntime {
    LiveSpriteRuntime::from_assets(ROM, &serde_json::to_vec(m).unwrap(), &a.to_string(), png)
        .unwrap()
}
#[test]
fn exact_match_blends_and_preserves_unmatched_pixels() {
    let (m, a, png, frame) = fixture();
    let runtime = runtime(&m, &a, &png);
    assert_eq!(runtime.rule_count(), 1);
    for profile in VisualProfile::ALL {
        let result = runtime.process(&frame, profile).unwrap();
        if profile != VisualProfile::Evolution {
            assert!(matches!(result.frame, Cow::Borrowed(_)));
            assert_eq!(result.applied, 0);
        } else {
            assert_eq!(result.applied, 1);
            assert_eq!((result.frame.width(), result.frame.height()), (4, 2));
            let expected = [
                55, 10, 15, 255, 10, 20, 30, 255, 50, 60, 70, 255, 50, 60, 70, 255,
            ];
            assert_eq!(result.frame.pixels(), expected.repeat(2));
        }
    }
    assert_eq!(frame.pixels(), &[10, 20, 30, 255, 50, 60, 70, 255]);
}
#[test]
fn changed_pixels_or_resolution_never_replace() {
    let (m, a, png, _) = fixture();
    let runtime = runtime(&m, &a, &png);
    for frame in [
        FrameImage::new(2, 1, vec![11, 20, 30, 255, 50, 60, 70, 255]).unwrap(),
        FrameImage::new(1, 2, vec![10, 20, 30, 255, 50, 60, 70, 255]).unwrap(),
    ] {
        assert!(matches!(
            runtime
                .process(&frame, VisualProfile::Evolution)
                .unwrap()
                .frame,
            Cow::Borrowed(_)
        ));
    }
}
#[test]
fn conflicting_matches_are_not_guessed() {
    let (mut m, a, png, frame) = fixture();
    let mut second = m["assets"][0].clone();
    second["id"] = json!("second");
    m["assets"].as_array_mut().unwrap().push(second);
    let runtime = runtime(&m, &a, &png);
    let result = runtime.process(&frame, VisualProfile::Evolution).unwrap();
    assert_eq!((result.applied, result.ambiguous), (0, 2));
    assert!(matches!(result.frame, Cow::Borrowed(_)));
}
#[test]
fn rejects_wrong_rom_corrupt_atlas_and_invalid_geometry() {
    let (mut m, a, png, _) = fixture();
    assert!(
        LiveSpriteRuntime::from_assets(
            &"b".repeat(64),
            &serde_json::to_vec(&m).unwrap(),
            &a.to_string(),
            &png
        )
        .is_err()
    );
    let mut corrupt = png.clone();
    corrupt[0] ^= 1;
    assert!(
        LiveSpriteRuntime::from_assets(
            ROM,
            &serde_json::to_vec(&m).unwrap(),
            &a.to_string(),
            &corrupt
        )
        .is_err()
    );
    m["assets"][0]["rect"] = json!([4294967295u32, 0, 1, 1]);
    assert!(
        LiveSpriteRuntime::from_assets(ROM, &serde_json::to_vec(&m).unwrap(), &a.to_string(), &png)
            .is_err()
    );
}
#[test]
fn legacy_package_has_no_live_rules() {
    let (mut m, a, png, frame) = fixture();
    m["assets"][0].as_object_mut().unwrap().remove("liveMatch");
    let runtime = runtime(&m, &a, &png);
    assert_eq!(runtime.rule_count(), 0);
    assert!(matches!(
        runtime
            .process(&frame, VisualProfile::Evolution)
            .unwrap()
            .frame,
        Cow::Borrowed(_)
    ));
}
#[test]
fn animation_frames_follow_native_pixels_not_a_clock() {
    let (mut m, a, png, frame) = fixture();
    let alternative = FrameImage::new(2, 1, vec![1, 2, 3, 255, 50, 60, 70, 255]).unwrap();
    m["assets"]
        .as_array_mut()
        .unwrap()
        .push(json!({"id":"second","rect":[0,0,1,1],"liveMatch":{
        "rgbaSha256":sha(&alternative.pixels()[..4]),"frameSize":[2,1],"backgroundRgb":null}}));
    let runtime = runtime(&m, &a, &png);
    assert_eq!(
        runtime
            .process(&frame, VisualProfile::Evolution)
            .unwrap()
            .applied,
        1
    );
    let next = runtime
        .process(&alternative, VisualProfile::Evolution)
        .unwrap();
    assert_eq!(next.applied, 1);
    assert_eq!(&next.frame.pixels()[..4], &[0, 200, 0, 255]);
}

/// Explicit opt-in: a machine with a compatible wgpu adapter must pass this.
#[test]
#[ignore = "requires a working GPU adapter; run explicitly"]
fn live_frame_reaches_gpu_for_all_four_profiles() {
    use ugee_renderer::{
        CompositorConfig, GpuCompositor, GpuRenderTarget, GraphicsContext, RenderTargetConfig,
        RendererConfig,
    };
    let (m, a, png, frame) = fixture();
    let runtime = runtime(&m, &a, &png);
    let graphics =
        pollster::block_on(GraphicsContext::initialize(RendererConfig::default())).unwrap();
    let compositor = GpuCompositor::new(graphics.device(), CompositorConfig::default()).unwrap();
    let target = GpuRenderTarget::new(
        graphics.device(),
        RenderTargetConfig {
            width: 8,
            height: 4,
            ..RenderTargetConfig::default()
        },
    )
    .unwrap();
    for profile in VisualProfile::ALL {
        let (_, count) = compositor
            .render_live_frame_to_target_with_profile(
                graphics.device(),
                graphics.queue(),
                &target,
                &frame,
                profile,
                Some(&runtime),
            )
            .unwrap();
        assert_eq!(count, usize::from(profile == VisualProfile::Evolution));
    }
    graphics
        .device()
        .poll(ugee_renderer::wgpu::PollType::wait_indefinitely())
        .unwrap();
}
