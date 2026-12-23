//! CrateMate desktop shell.
//!
//! The music engine is the tested Python core, shipped as a sidecar program
//! (`cratemate-engine --serve`). This shell starts it, relays its JSON lines
//! to the UI as `engine` events, and writes the UI's requests to its stdin.

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, State, WebviewWindow, WindowEvent};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;
use tauri_plugin_window_state::{AppHandleExt, StateFlags};

static LAST_CLOSE_CLICK: AtomicU64 = AtomicU64::new(0);

#[derive(Default)]
struct Engine {
    child: Mutex<Option<CommandChild>>,
    /// Bumped on every (re)start so output from a replaced engine is ignored.
    generation: AtomicU64,
}

fn spawn_engine(app: &AppHandle) -> Result<(), String> {
    let engine = app.state::<Engine>();
    let generation = engine.generation.fetch_add(1, Ordering::SeqCst) + 1;
    if let Some(old) = engine.child.lock().unwrap().take() {
        let _ = old.kill();
    }

    let (mut rx, child) = app
        .shell()
        .sidecar("cratemate-engine")
        .map_err(|e| format!("engine missing: {e}"))?
        .args(["--serve"])
        .env("PYTHONIOENCODING", "utf-8")
        .spawn()
        .map_err(|e| format!("couldn't start the engine: {e}"))?;
    *engine.child.lock().unwrap() = Some(child);

    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let current = || app.state::<Engine>().generation.load(Ordering::SeqCst) == generation;
        let mut pending = String::new();
        while let Some(event) = rx.recv().await {
            if !current() {
                break;
            }
            match event {
                CommandEvent::Stdout(bytes) => {
                    pending.push_str(&String::from_utf8_lossy(&bytes));
                    while let Some(pos) = pending.find('\n') {
                        let line: String = pending.drain(..=pos).collect();
                        let line = line.trim_end_matches(['\r', '\n']);
                        if !line.is_empty() {
                            let _ = app.emit("engine", line.to_string());
                        }
                    }
                    // The shell plugin delivers whole lines without the
                    // newline: flush anything that looks complete.
                    if pending.starts_with('{') && pending.ends_with('}') {
                        let _ = app.emit("engine", std::mem::take(&mut pending));
                    }
                }
                CommandEvent::Stderr(bytes) => {
                    let _ = app.emit("engine-stderr", String::from_utf8_lossy(&bytes).to_string());
                }
                CommandEvent::Error(err) => {
                    let _ = app.emit("engine-stderr", err);
                }
                CommandEvent::Terminated(status) => {
                    app.state::<Engine>().child.lock().unwrap().take();
                    let _ = app.emit("engine-exit", format!("exit code {:?}", status.code));
                    break;
                }
                _ => {}
            }
        }
    });
    Ok(())
}

/// (Re)start the engine. The UI calls this once its listeners are ready.
#[tauri::command]
fn engine_start(app: AppHandle) -> Result<(), String> {
    spawn_engine(&app)
}

/// Write one JSON request line to the engine.
#[tauri::command]
fn engine_send(line: String, engine: State<'_, Engine>) -> Result<(), String> {
    let mut guard = engine.child.lock().unwrap();
    let child = guard.as_mut().ok_or("The engine isn't running.")?;
    let mut data = line.replace('\n', " ").into_bytes();
    data.push(b'\n');
    child.write(&data).map_err(|e| e.to_string())
}

/// Stop the engine before an update replaces its files (a running
/// cratemate-engine.exe would be locked by Windows). Its stdin closes first so
/// it can save state; it is killed if it hasn't exited after a few seconds.
#[tauri::command]
async fn engine_stop(app: AppHandle) {
    let child = app.state::<Engine>().child.lock().unwrap().take();
    if let Some(child) = child {
        let pid = child.pid();
        drop(child); // closes stdin → the engine exits at a safe point
        for _ in 0..50 {
            std::thread::sleep(std::time::Duration::from_millis(100));
            if !process_alive(pid) {
                return;
            }
        }
        kill_pid(pid);
    }
}

#[cfg(windows)]
fn process_alive(pid: u32) -> bool {
    std::process::Command::new("tasklist")
        .args(["/FI", &format!("PID eq {pid}"), "/NH"])
        .creation_flags(0x08000000)
        .output()
        .map(|o| String::from_utf8_lossy(&o.stdout).contains(&pid.to_string()))
        .unwrap_or(false)
}
#[cfg(windows)]
fn kill_pid(pid: u32) {
    let _ = std::process::Command::new("taskkill")
        .args(["/PID", &pid.to_string(), "/T", "/F"])
        .creation_flags(0x08000000)
        .status();
}
#[cfg(not(windows))]
fn process_alive(pid: u32) -> bool {
    std::path::Path::new(&format!("/proc/{pid}")).exists()
}
#[cfg(not(windows))]
fn kill_pid(pid: u32) {
    let _ = std::process::Command::new("kill").args(["-9", &pid.to_string()]).status();
}

/// Close the app. Dropping the engine's stdin lets it stop at a safe point
/// and save its undo log before it exits.
#[tauri::command]
fn quit(app: AppHandle) {
    let _ = app.save_window_state(StateFlags::SIZE | StateFlags::POSITION | StateFlags::MAXIMIZED);
    let child = app.state::<Engine>().child.lock().unwrap().take();
    drop(child);
    std::thread::sleep(std::time::Duration::from_millis(400));
    app.exit(0);
}

/// Keep the window inside the part of the screen the taskbar leaves free: small and
/// scaled-up screens, or a screen that was unplugged since the last time.
fn fit_window(window: &WebviewWindow) -> tauri::Result<()> {
    if window.is_maximized()? {
        return Ok(()); // Windows sizes a maximised window around the taskbar itself
    }
    let Some(monitor) = window.current_monitor()?.or(window.primary_monitor()?) else {
        return Ok(());
    };
    let free = monitor.work_area();
    let (outer, inner, at) = (window.outer_size()?, window.inner_size()?, window.outer_position()?);
    let size = PhysicalSize::new(outer.width.min(free.size.width), outer.height.min(free.size.height));
    if size != outer {
        window.set_size(PhysicalSize::new(
            size.width.saturating_sub(outer.width.saturating_sub(inner.width)),
            size.height.saturating_sub(outer.height.saturating_sub(inner.height)),
        ))?;
    }
    let inside = |pos: i32, start: i32, room: u32, len: u32| pos.clamp(start, start + (room - len) as i32);
    let to = PhysicalPosition::new(
        inside(at.x, free.position.x, free.size.width, size.width),
        inside(at.y, free.position.y, free.size.height, size.height),
    );
    if to != at {
        window.set_position(to)?;
    }
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        // Size, place and maximised are remembered; full screen is not.
        .plugin(
            tauri_plugin_window_state::Builder::new()
                .with_state_flags(StateFlags::SIZE | StateFlags::POSITION | StateFlags::MAXIMIZED)
                .build(),
        )
        .manage(Engine::default())
        .setup(|app| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = fit_window(&window);
                // Hidden until here, so it never jumps about on the screen.
                window.show()?;
                let _ = window.set_focus();
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![engine_start, engine_send, engine_stop, quit])
        .on_window_event(|window, event| {
            // Let the UI decide: it asks first if an operation is running.
            // A second click on × within 3 seconds always closes, so a
            // broken page can never trap the window open.
            if let WindowEvent::CloseRequested { api, .. } = event {
                let now = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_millis() as u64)
                    .unwrap_or(0);
                let last = LAST_CLOSE_CLICK.swap(now, Ordering::SeqCst);
                if now.saturating_sub(last) > 3000 {
                    api.prevent_close();
                    let _ = window.emit("close-requested", ());
                } else {
                    let child = window.app_handle().state::<Engine>().child.lock().unwrap().take();
                    drop(child);
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running CrateMate");
}
