// Licence Studio for Windows: a window around the same interface as the Android app.
// "windows" subsystem: no console window opens, ever.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::PathBuf;
use tauri::Manager;

/// Write a licence or a list of licences into Documents\Face Recognition Licences and return where it went.
#[tauri::command]
fn save_text(app: tauri::AppHandle, name: String, text: String) -> Result<String, String> {
    let base: PathBuf = app.path().document_dir().map_err(|e| e.to_string())?;
    let dir = base.join("Face Recognition Licences");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let safe: String = name
        .chars()
        .map(|c| if c.is_alphanumeric() || "-_.".contains(c) { c } else { '_' })
        .collect();
    let safe = if safe.trim_matches('.').is_empty() { "licence.frlic".to_string() } else { safe };
    let mut path = dir.join(&safe);
    // Never overwrite an earlier file of the same name.
    let mut n = 2;
    while path.exists() {
        let (stem, ext) = match safe.rsplit_once('.') {
            Some((s, e)) => (s.to_string(), format!(".{e}")),
            None => (safe.clone(), String::new()),
        };
        path = dir.join(format!("{stem} ({n}){ext}"));
        n += 1;
    }
    std::fs::write(&path, text).map_err(|e| e.to_string())?;
    Ok(path.display().to_string())
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![save_text])
        .run(tauri::generate_context!())
        .expect("error while running Licence Studio");
}
