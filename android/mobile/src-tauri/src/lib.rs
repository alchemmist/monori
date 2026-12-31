#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Only the packaged workspace may own the privileged main window.
    let local = tauri::plugin::Builder::<tauri::Wry>::new("local-only")
        .on_navigation(|_, url| {
            url.scheme() == "https"
                && url.host_str() == Some("tauri.localhost")
                && url.port().is_none()
        })
        .build();
    tauri::Builder::default()
        .plugin(local)
        .run(tauri::generate_context!())
        .expect("Unable to start Monori");
}
