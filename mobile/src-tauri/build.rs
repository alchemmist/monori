fn main() {
    tauri_build::build();
    #[cfg(target_os = "macos")]
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("ios") {
        println!("cargo:rerun-if-changed=../ios/Package.swift");
        println!("cargo:rerun-if-changed=../ios/native");
        tauri_utils::build::link_apple_library("MonoriBridge", "ios-plugin");
    }
}
