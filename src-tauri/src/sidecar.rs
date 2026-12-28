use std::path::PathBuf;
use std::process::{Child, Command};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub struct EngineSidecar {
    child: Child,
}

impl EngineSidecar {
    /// Spawn the Python core engine across macOS, Windows, and Linux.
    /// Priority:
    /// 1. Bundled standalone PyInstaller binary next to the desktop executable
    /// 2. Workspace virtual environment (`engine/.venv/Scripts/python.exe` on Windows, `engine/.venv/bin/python3` on macOS/Linux)
    /// 3. System Python (`python` on Windows, `python3` on macOS/Linux)
    pub fn spawn(data_dir: Option<PathBuf>) -> Result<Self, String> {
        let mut cmd = Self::build_command()?;

        cmd.env("SQL_TOOLS_HOST", "127.0.0.1")
            .env("SQL_TOOLS_PORT", "18765");

        if let Some(dir) = data_dir {
            let _ = std::fs::create_dir_all(&dir);
            cmd.env("SQL_TOOLS_DATA_DIR", dir);
        }

        #[cfg(target_os = "windows")]
        {
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let child = cmd
            .spawn()
            .map_err(|e| format!("Failed to start sql-tools Python engine sidecar: {}", e))?;

        Ok(Self { child })
    }

    fn build_command() -> Result<Command, String> {
        // 1. Check bundled standalone binary alongside current executable
        if let Ok(exe_path) = std::env::current_exe() {
            if let Some(exe_dir) = exe_path.parent() {
                let bin_name = if cfg!(target_os = "windows") {
                    "sql-tools-engine.exe"
                } else {
                    "sql-tools-engine"
                };
                let bundled = exe_dir.join(bin_name);
                if bundled.exists() {
                    return Ok(Command::new(bundled));
                }
                // macOS .app/Contents/Resources/sql-tools-engine
                let mac_res = exe_dir.join("../Resources").join(bin_name);
                if mac_res.exists() {
                    return Ok(Command::new(mac_res));
                }
            }
        }

        // 2. Check local workspace venv (dev mode)
        let venv_python = if cfg!(target_os = "windows") {
            PathBuf::from("engine\\.venv\\Scripts\\python.exe")
        } else {
            PathBuf::from("engine/.venv/bin/python3")
        };

        if venv_python.exists() {
            let mut c = Command::new(venv_python);
            c.args(["engine/run_server.py"]);
            return Ok(c);
        }

        // 3. Fallback to system Python
        let sys_python = if cfg!(target_os = "windows") {
            "python"
        } else {
            "python3"
        };
        let mut c = Command::new(sys_python);
        c.args(["engine/run_server.py"]);
        Ok(c)
    }

    pub fn stop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
