use std::process::Command;

#[cfg(target_os = "macos")]
pub fn store_secret(service: &str, account: &str, secret: &str) -> Result<(), String> {
    let status = Command::new("security")
        .args([
            "add-generic-password",
            "-U",
            "-s",
            service,
            "-a",
            account,
            "-w",
            secret,
        ])
        .status()
        .map_err(|e| e.to_string())?;
    if status.success() {
        Ok(())
    } else {
        Err("Failed to save credential to macOS Keychain".to_string())
    }
}

#[cfg(target_os = "macos")]
pub fn get_secret(service: &str, account: &str) -> Result<String, String> {
    let output = Command::new("security")
        .args(["find-generic-password", "-s", service, "-a", account, "-w"])
        .output()
        .map_err(|e| e.to_string())?;
    if output.status.success() {
        Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
    } else {
        Err("Credential not found in macOS Keychain".to_string())
    }
}

#[cfg(target_os = "windows")]
fn win_secret_path(service: &str, account: &str) -> Result<std::path::PathBuf, String> {
    let base = std::env::var("LOCALAPPDATA")
        .or_else(|_| std::env::var("APPDATA"))
        .map_err(|_| "Cannot resolve Windows LOCALAPPDATA directory".to_string())?;
    let sanitize = |s: &str| -> String {
        s.chars()
            .map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '_' })
            .collect()
    };
    let dir = std::path::PathBuf::from(base).join("sql-tools").join("keychain");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Ok(dir.join(format!("{}__{}.dpapi", sanitize(service), sanitize(account))))
}

/// Windows native CurrentUser DPAPI encrypted credential storage (zero external crate dependencies).
#[cfg(target_os = "windows")]
pub fn store_secret(service: &str, account: &str, secret: &str) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;

    let path = win_secret_path(service, account)?;
    let script = "$s = ConvertTo-SecureString $env:SQLTOOLS_SECRET_VAL -AsPlainText -Force; ConvertFrom-SecureString $s | Set-Content -Path $env:SQLTOOLS_SECRET_PATH -NoNewline -Encoding UTF8";
    let status = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", script])
        .env("SQLTOOLS_SECRET_VAL", secret)
        .env("SQLTOOLS_SECRET_PATH", path)
        .creation_flags(CREATE_NO_WINDOW)
        .status()
        .map_err(|e| e.to_string())?;
    if status.success() {
        Ok(())
    } else {
        Err("Failed to protect credential via Windows DPAPI".to_string())
    }
}

#[cfg(target_os = "windows")]
pub fn get_secret(service: &str, account: &str) -> Result<String, String> {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;

    let path = win_secret_path(service, account)?;
    if !path.exists() {
        return Err("Credential not found in Windows DPAPI vault".to_string());
    }
    let script = "$enc = Get-Content -Path $env:SQLTOOLS_SECRET_PATH -Raw; $sec = ConvertTo-SecureString $enc; $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec); try { [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr) } finally { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }";
    let output = Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", script])
        .env("SQLTOOLS_SECRET_PATH", path)
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .map_err(|e| e.to_string())?;
    if output.status.success() {
        Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
    } else {
        Err("Failed to decrypt credential via Windows DPAPI".to_string())
    }
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
pub fn store_secret(_service: &str, _account: &str, _secret: &str) -> Result<(), String> {
    Err("Keychain helper supports macOS Keychain and Windows DPAPI".to_string())
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
pub fn get_secret(_service: &str, _account: &str) -> Result<String, String> {
    Err("Keychain helper supports macOS Keychain and Windows DPAPI".to_string())
}
