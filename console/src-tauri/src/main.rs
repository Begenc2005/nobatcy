// The console is a thin desktop shell around the web interface; all logic lives in the engine.
// The few things a web page cannot do are here: find and start the engine of this computer, see
// whether anything answers at an address, have this computer trust a certificate, and close.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::{TcpStream, ToSocketAddrs};
use std::path::PathBuf;
use std::process::Command;
use std::time::Duration;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const NO_WINDOW: u32 = 0x0800_0000; // CREATE_NO_WINDOW
#[cfg(windows)]
const DETACHED: u32 = 0x0000_0008; // DETACHED_PROCESS: lives on when the console closes

/// The installation folder: the console lives in <app>\console.
fn app_dir() -> Option<PathBuf> {
    std::env::current_exe().ok()?.parent()?.parent().map(|p| p.to_path_buf())
}

fn engine_exe() -> Option<PathBuf> {
    let exe = app_dir()?.join("engine").join(if cfg!(windows) { "fr-engine.exe" } else { "fr-engine" });
    exe.exists().then_some(exe)
}

fn quiet(cmd: &mut Command) -> &mut Command {
    #[cfg(windows)]
    cmd.creation_flags(NO_WINDOW);
    cmd
}

/// Is the engine installed on this computer (Single PC, or the server itself)?
#[tauri::command]
fn local_engine() -> bool {
    engine_exe().is_some()
}

/// Starting with Windows was turned off in Settings (the engine then leaves when Windows starts it).
fn autostart_off() -> bool {
    let base = std::env::var("PROGRAMDATA").unwrap_or_else(|_| String::from("C:\\ProgramData"));
    PathBuf::from(base).join("FaceRecognition").join("autostart-off").exists()
}

/// Start the engine of this computer: the server's scheduled task if there is one, otherwise the engine itself.
/// With starting-with-Windows turned off the task would leave at once, so the engine is started directly.
#[tauri::command]
fn start_engine() -> Result<String, String> {
    let mut host = "127.0.0.1";
    if cfg!(windows) {
        let task = quiet(Command::new("schtasks").args(["/Query", "/TN", "FaceRecognitionEngine"]))
            .status()
            .map(|st| st.success())
            .unwrap_or(false);
        if task && !autostart_off() {
            if let Ok(st) = quiet(Command::new("schtasks").args(["/Run", "/TN", "FaceRecognitionEngine"])).status() {
                if st.success() {
                    return Ok("task".into());
                }
            }
        }
        if task {
            host = "0.0.0.0"; // the server: stations on the network must still reach it
        }
    }
    let exe = engine_exe().ok_or("engine_missing")?;
    let mut cmd = Command::new(exe);
    cmd.args(["serve", "--host", host, "--port", "8750"]);
    #[cfg(windows)]
    cmd.creation_flags(NO_WINDOW | DETACHED);
    cmd.spawn().map_err(|e| e.to_string())?;
    Ok("process".into())
}

/// Does anything accept a connection at this address? (Tells "nothing there" from "there, but not trusted".)
#[tauri::command]
fn port_open(host: String, port: u16) -> bool {
    let host = host.trim_start_matches('[').trim_end_matches(']').to_string();
    match (host.as_str(), port).to_socket_addrs() {
        Ok(addrs) => addrs.into_iter().any(|a| TcpStream::connect_timeout(&a, Duration::from_millis(1500)).is_ok()),
        Err(_) => false,
    }
}

/// Let this computer trust its own engine's certificate again (Windows asks for permission).
#[tauri::command]
fn trust_local_engine() -> Result<(), String> {
    let exe = engine_exe().ok_or("engine_missing")?;
    let script = format!(
        "Start-Process -FilePath '{}' -ArgumentList 'tls-init','--trust' -Verb RunAs -WindowStyle Hidden -Wait",
        exe.display().to_string().replace('\'', "''")
    );
    let st = quiet(Command::new("powershell").args(["-NoProfile", "-WindowStyle", "Hidden", "-Command", &script]))
        .status()
        .map_err(|e| e.to_string())?;
    if st.success() { Ok(()) } else { Err("declined".into()) }
}

/// A station: open the window that fetches a server's certificate, shows its fingerprint and trusts it.
#[tauri::command]
fn trust_server(host: String, port: u16) -> Result<(), String> {
    let script = app_dir().ok_or("missing")?.join("trust-server.ps1");
    if !script.exists() {
        return Err("trust_script_missing".into());
    }
    Command::new("powershell")
        .args(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"])
        .arg(script)
        .args(["-Server", &host, "-Port", &port.to_string()])
        .spawn()
        .map_err(|e| e.to_string())?;
    Ok(())
}

#[tauri::command]
fn quit(app: tauri::AppHandle) {
    app.exit(0);
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![local_engine, start_engine, port_open, trust_local_engine, trust_server, quit])
        .run(tauri::generate_context!())
        .expect("error while running the console");
}
