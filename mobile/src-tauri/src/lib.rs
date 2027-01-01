#[cfg(target_os = "ios")]
mod ios;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Only the packaged workspace may own the privileged main window.
    let local = tauri::plugin::Builder::<tauri::Wry>::new("local-only")
        .on_navigation(|_, url| {
            let (scheme, host) = if cfg!(target_os = "ios") {
                ("tauri", "localhost")
            } else {
                ("https", "tauri.localhost")
            };
            url.scheme() == scheme
                && url.host_str() == Some(host)
                && url.port().is_none()
                && url.username().is_empty()
                && url.password().is_none()
        })
        .build();
    let builder = tauri::Builder::default().plugin(local);
    #[cfg(target_os = "ios")]
    let builder = ios::register(builder);
    builder
        .run(tauri::generate_context!())
        .expect("Unable to start Monori");
}
