use tauri::{Manager, State, Wry, plugin::PluginHandle};

tauri::ios_plugin_binding!(init_plugin_monori);

struct Gateway(PluginHandle<Wry>);

#[tauri::command]
async fn ios_call(payload: String, gateway: State<'_, Gateway>) -> Result<String, &'static str> {
    gateway
        .0
        .run_mobile_plugin_async("call", payload)
        .await
        .map_err(|_| "iOS session unavailable")
}

pub fn register(builder: tauri::Builder<Wry>) -> tauri::Builder<Wry> {
    let plugin = tauri::plugin::Builder::<Wry>::new("monori")
        .setup(|app, api| {
            app.manage(Gateway(api.register_ios_plugin(init_plugin_monori)?));
            Ok(())
        })
        .build();
    builder
        .plugin(plugin)
        .invoke_handler(tauri::generate_handler![ios_call])
}
