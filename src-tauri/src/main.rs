#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod keychain;
mod sidecar;

use sidecar::EngineSidecar;
use std::sync::Mutex;
use tauri::Manager;

#[tauri::command]
fn get_engine_url() -> String {
    "http://127.0.0.1:18765".to_string()
}

#[tauri::command]
fn get_host_platform() -> String {
    std::env::consts::OS.to_string()
}

#[tauri::command]
fn store_secret(service: String, account: String, secret: String) -> Result<(), String> {
    keychain::store_secret(&service, &account, &secret)
}

#[tauri::command]
fn get_secret(service: String, account: String) -> Result<String, String> {
    keychain::get_secret(&service, &account)
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let data_dir = app.path().app_data_dir().ok();
            let sidecar = EngineSidecar::spawn(data_dir).ok();
            app.manage(Mutex::new(sidecar));
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_engine_url,
            get_host_platform,
            store_secret,
            get_secret
        ])
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                if let Some(state) = window.app_handle().try_state::<Mutex<Option<EngineSidecar>>>() {
                    if let Ok(mut guard) = state.lock() {
                        if let Some(mut s) = guard.take() {
                            s.stop();
                        }
                    }
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running sql-tools Tauri host");
}
