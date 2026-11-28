'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('desktop3dBridge', {
  getInitialConfig: () => ipcRenderer.invoke('desktop3d:get-config'),
});
