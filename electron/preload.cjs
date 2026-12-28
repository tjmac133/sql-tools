const { contextBridge } = require('electron');

contextBridge.exposeInMainWorld('desktopAPI', {
  platform: process.platform,
  engineUrl: 'http://127.0.0.1:18765',
});
