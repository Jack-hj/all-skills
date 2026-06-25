# Video Auto Composer 可交付版

这是一个本地 9:16 口播视频合成 skill。交付版不包含个人固定素材、不包含声音克隆功能，只使用用户上传的口播音频。

## 运行环境

需要提前安装：

- Python 3.10 或更新版本
- FFmpeg，并确保命令行里可以直接运行 `ffmpeg` 和 `ffprobe`
- Python 依赖：`PyMuPDF`

## FFmpeg 下载地址

FFmpeg 是视频合成必需依赖。本 skill 不内置 FFmpeg，需要先在电脑系统里安装好。

### 选择 1：无 VPN 环境

优先尝试 Windows 自带的 winget：

```powershell
winget install -e --id Gyan.FFmpeg
```

如果这条命令不可用，或下载失败，可以打开这个中文安装器页面：

```text
https://getffmpeg.org/zh/
```

下载 `ffmpeg-setup.exe` 安装器，安装完成后重新打开命令行，执行：

```powershell
ffmpeg -version
ffprobe -version
```

能显示版本号就说明安装成功。

### 选择 2：有 VPN 环境

官方入口：

```text
https://ffmpeg.org/download.html
```

Windows 常用构建下载页：

```text
https://www.gyan.dev/ffmpeg/builds/
```

进入后下载 `release essentials` 或 `release full` 压缩包，解压后把里面的 `bin` 目录加入系统 PATH。加入 PATH 后重新打开命令行，执行：

```powershell
ffmpeg -version
ffprobe -version
```

能显示版本号就说明安装成功。

安装 Python 依赖：

```powershell
python -m pip install -r requirements.txt
```

检查 FFmpeg：

```powershell
ffmpeg -version
ffprobe -version
```

如果提示找不到命令，请先安装 FFmpeg，并把 `bin` 目录加入系统 PATH。

## 启动

在本目录运行：

```powershell
python scripts\server.py
```

也可以双击：

```text
start.bat
```

启动后浏览器会打开：

```text
http://127.0.0.1:3847/
```

## 使用流程

1. 在“固定素材”里上传背景视频、背景音乐、开头视频、结尾视频。
2. 上传 PPT/PDF 或相关素材视频（二选一即可），再上传口播音频、封面图。
3. 填写视频标题、视频标题关键词、口播文案、口播文案关键词。
4. 输出位置可以留空使用默认 `outputs/`，也可以点击“选择文件夹”指定保存目录。
5. 点击“开始渲染”。

## 注意

- 本交付版不包含声音克隆功能。
- 口播音频需要提前准备好并上传。
- 默认输出目录为本 skill 下的 `outputs/`，也可以在页面里点击“选择文件夹”自定义输出位置。
- `ffmpeg/ffprobe` 是视频合成依赖，通常安装在电脑系统里，不随 skill 一起打包。
