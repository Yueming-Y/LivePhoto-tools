# LivePhoto-tools

在 Windows 上运行的局域网工具。用 iPhone 的 Safari 扫码打开网页，选一张静态图，预览三秒短片，再通过快捷指令和 Actions 保存为系统相册里的 Live Photo。

## 在 Windows 上启动

1. 安装 Python 3.11 或 3.12 和 FFmpeg。把 FFmpeg 加到 PATH，或将 `ffmpeg.exe` 放到项目根目录。
2. 在项目根目录安装依赖。

   ```powershell
   py -m pip install --target web/.deps -r web/requirements.txt
   ```

3. 双击 `Start-LivePhoto.cmd`。保持电脑上的服务窗口打开，让手机和电脑连接同一个局域网。

## 在 iPhone 上使用

1. 安装并打开一次 [Actions](https://sindresorhus.com/actions)。用 iPhone 相机扫描电脑上的二维码，在 Safari 中打开。
2. 依照网页的「首次设置快捷指令」下载并导入随项目提供的快捷指令。
3. 选图和动效，预览后点「保存为实况照片」。在「照片」里打开成品，确认有 LIVE 标记并长按播放。

短片由 Windows 本地生成，实况照片由 iPhone 上的快捷指令写入相册。
