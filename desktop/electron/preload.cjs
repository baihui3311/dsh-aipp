/** 预加载（设置窗 + 主聊天窗共用） */
const { contextBridge, ipcRenderer, webUtils } = require('electron')

contextBridge.exposeInMainWorld('m10', {
  current: () => ipcRenderer.invoke('setup:getCurrent'),
  connect: (url) => ipcRenderer.invoke('setup:connect', url),
})

// Electron 32+ 移除 File.path：磁盘绝对路径唯一合法来源是 webUtils。
// 浏览器端无 m10Native → web 侧登记条目回落询问路径口径。
contextBridge.exposeInMainWorld('m10Native', {
  getPathForFile: (file) => {
    try {
      return webUtils.getPathForFile(file)
    } catch {
      return ''
    }
  },
})

// 2.1.67 自绘窗控：最小化/最大化切换/关闭（fire-and-forget；浏览器端无此对象不渲染按钮）
contextBridge.exposeInMainWorld('m10Window', {
  minimize: () => ipcRenderer.send('win:minimize'),
  maximizeToggle: () => ipcRenderer.send('win:maximizeToggle'),
  close: () => ipcRenderer.send('win:close'),
})
