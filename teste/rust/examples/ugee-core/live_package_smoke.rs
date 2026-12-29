//! Integration smoke test of an authorized package with a native RGBA frame.
use std::{env, fs};
use ugee_core::{
    graphics::{FrameImage, VisualProfile},
    hd_packages::{PackageManager, load_active_live_sprites},
};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = env::args().skip(1).collect();
    if args.len() != 9 {
        return Err("usage: live_package_smoke archive store game platform rom_sha width height rgba expected_matches".into());
    }
    let manager = PackageManager::new(&args[1]);
    let installed = manager.install_archive(&args[0])?;
    manager.activate(
        &args[2],
        &args[3],
        &installed.package_id,
        &installed.package_version,
    )?;
    let frame = FrameImage::new(args[5].parse()?, args[6].parse()?, fs::read(&args[7])?)?;
    for profile in VisualProfile::ALL {
        let runtime = load_active_live_sprites(&manager, &args[2], &args[3], &args[4], profile)?;
        if profile == VisualProfile::Evolution {
            let runtime = runtime.ok_or("Evolution package missing")?;
            let result = runtime.process(&frame, profile)?;
            assert_eq!(result.applied, args[8].parse::<usize>()?);
            assert_eq!(result.ambiguous, 0);
            println!(
                "{}: {} replacements; {}x{}",
                profile.id(),
                result.applied,
                result.frame.width(),
                result.frame.height()
            );
        } else {
            assert!(runtime.is_none());
        }
    }
    assert!(
        load_active_live_sprites(
            &manager,
            &args[2],
            &args[3],
            &"f".repeat(64),
            VisualProfile::Evolution
        )
        .is_err()
    );
    Ok(())
}
