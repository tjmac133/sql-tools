const { execFileSync } = require('child_process');
const path = require('path');

/**
 * electron-builder afterPack hook:
 * On Apple Silicon macOS, an unsigned app bundle with modified Info.plist/resources has a
 * broken signature, which macOS Gatekeeper reports as "contains malware".
 * Applying an ad-hoc signature (`codesign --force --deep --sign -`) ensures a valid Mach-O
 * signature when no paid Apple Developer ID certificate is configured.
 */
exports.default = async function afterPack(context) {
  if (context.electronPlatformName !== 'darwin') return;
  if (process.env.CSC_LINK) return; // Real Developer ID signing will run instead

  const fs = require('fs');
  const appName = context.packager.appInfo.productFilename;
  const appPath = path.join(context.appOutDir, `${appName}.app`);
  const onedirBin = path.join(appPath, 'Contents', 'Resources', 'engine', 'sql-tools-engine', 'sql-tools-engine');
  const onefileBin = path.join(appPath, 'Contents', 'Resources', 'engine', 'sql-tools-engine');
  const engineBin = fs.existsSync(onedirBin) ? onedirBin : onefileBin;

  try {
    execFileSync('xattr', ['-cr', appPath], { stdio: 'inherit' });
  } catch {
    // ignore if no xattrs
  }

  try {
    execFileSync('codesign', ['--force', '--sign', '-', engineBin], { stdio: 'inherit' });
  } catch (e) {
    console.warn('[afterPack] engine binary codesign warning:', e.message);
  }

  console.log(`[afterPack] Ad-hoc signing ${appPath} for Apple Silicon macOS...`);
  execFileSync('codesign', ['--force', '--deep', '--sign', '-', appPath], { stdio: 'inherit' });
};
