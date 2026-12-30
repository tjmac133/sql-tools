/** Seamless bridge across Electron, Tauri v2 Desktop IPC, and browser Vite dev mode (macOS & Windows). */

declare global {
  interface Window {
    __TAURI_INTERNALS__?: {
      invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;
    };
    desktopAPI?: {
      platform: string;
      engineUrl: string;
      pickDirectory?: (defaultPath?: string) => Promise<string | null>;
    };
  }
}

export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && Boolean(window.__TAURI_INTERNALS__);
}

export function isElectronRuntime(): boolean {
  return typeof window !== 'undefined' && Boolean(window.desktopAPI);
}

export function isMacOS(): boolean {
  if (typeof window !== 'undefined' && window.desktopAPI?.platform) {
    return window.desktopAPI.platform === 'darwin';
  }
  if (typeof navigator === 'undefined') return false;
  return /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent);
}

export function modKeyLabel(): string {
  return isMacOS() ? '⌘' : 'Ctrl';
}

export function devLaunchCommand(): string {
  return isMacOS() ? './scripts/dev.sh' : 'scripts\\dev.bat';
}

export async function pickSyncDirectory(defaultPath?: string): Promise<string | null> {
  if (isElectronRuntime() && typeof window.desktopAPI?.pickDirectory === 'function') {
    return window.desktopAPI.pickDirectory(defaultPath);
  }
  return null;
}

export async function getEngineBaseUrl(): Promise<string> {
  if (isElectronRuntime() && window.desktopAPI?.engineUrl) {
    return window.desktopAPI.engineUrl.replace(/\/$/, '');
  }
  if (isTauriRuntime()) {
    try {
      const url = (await window.__TAURI_INTERNALS__!.invoke('get_engine_url')) as string;
      if (url) return url.replace(/\/$/, '');
    } catch {
      return 'http://127.0.0.1:18765';
    }
  }
  if (typeof window !== 'undefined' && window.location.protocol === 'file:') {
    return 'http://127.0.0.1:18765';
  }
  return '';
}
