# 相机端工具

Windows 采集机默认使用 TUCam SDK，树莓派默认使用系统 OpenCV。两者通过同一个客户端接收拍照指令并上传图片。模拟器将测试图片作为拍摄结果上传，控制台标记 `SIMULATOR`。

## Windows 采集机通信客户端

`client.py` 只用 asyncio、`websockets==11.0.3` 和标准库 `urllib`，不依赖 OpenCV。在 Windows 采集机上用**64 位** Python 3.10+ 运行，并在相机程序目录执行：

```powershell
py -3.11 -m pip install -r requirements-pi.txt
$env:INCUBATOR_CAMERA_TOKEN = '<相机 Token>'
$env:INCUBATOR_CAMERA_SERVER = 'https://175.24.182.190'
$env:INCUBATOR_CAMERA_CA = 'C:\incubator-camera\incubator-ca.pem'
$env:INCUBATOR_CAMERA_TEMP_DIR = 'C:\incubator-camera\tmp'
$env:TUCAM_DLL = 'C:\TUCam\runtime\x64\TUCam.dll'
py -3.11 client.py
```

运行需同时存在 `client.py`、`usb_capture.py` 和厂商绑定副本 `tucam_sdk.py`。Token 应对应服务器 `camera-001`；服务器相机模块、相机设备配置和 Nginx 通道准备完毕后才能进行真实接入。2026-10-19 用户已确认服务器尚未部署相机功能，当前不能据此命令认定公网拍照可用。前台可用 Ctrl+C 停止。

客户端收到 `connected` 后发送 `hello` 并等待确认，每 10 秒发送真实忙状态。收到拍照指令后分别等待 `capturing` 和 `uploading` 确认，再执行采集和单次上传；成功由服务器保存后决定，客户端不发送 `completed`。忙时拒绝新指令，不排队。

上传在后台线程中执行，不阻塞控制消息；普通断线每隔 5 秒重连。旧任务不借新连接继续发送状态或开始上传；已经发出的 HTTP 请求等待实际结束，本地仍保持忙状态，不重新上传。停止程序时同样等待已发出的上传结束，再清理文件。上传网络超时为 60 秒，并非整个任务的严格总时限。

临时目录应只用于本程序。启动只清理其中 `capture-*.jpg` 遗留文件；每次任务使用随机临时文件名，成功或失败后均删除。不要同时运行两个客户端或厂商预览程序占用相机。

配置也可通过环境变量传入，命令行参数优先：

| 环境变量 | 用途 / 默认值 |
|---|---|
| `INCUBATOR_CAMERA_SERVER` | 服务器 HTTP(S) 根地址，必填 |
| `INCUBATOR_CAMERA_TOKEN` | 相机设备 Token，必填 |
| `INCUBATOR_CAMERA_CA` | HTTPS/WSS CA 文件，未设置时使用系统信任库 |
| `INCUBATOR_CAMERA_DEVICE` | TUCam 相机索引，默认 `0` |
| `INCUBATOR_CAMERA_TEMP_DIR` | 专用临时目录，默认 `%LOCALAPPDATA%\incubator-camera\tmp`（无该变量时用用户主目录下 `incubator-camera\tmp`），不存在会自动创建 |
| `INCUBATOR_CAMERA_BACKEND` | 可选采集方式，`tucam` 或 `opencv`。Windows 默认 `tucam`，树莓派默认 `opencv` |
| `TUCAM_DLL` | 厂商 `TUCam.dll` 的路径，未设置时按系统 DLL 搜索路径查找 |

客户端本机测试需启动现有服务器代码，应使用独立的 Python 3.10+ 环境。安装 `fastapi`、`uvicorn` 和锁定的相机通信依赖，避免影响使用现代 websockets 的模拟器测试。在仓库根目录运行：

```powershell
python -m pip install fastapi uvicorn -r camera/requirements-pi.txt
python -m unittest discover -s camera/tests -p 'test_*.py' -v
```

测试启动临时 FastAPI 后端与本机 HTTP/WebSocket 对端，验证拍照上传和原图下载、失败原因、忙时拒绝、心跳、状态确认、超时、重连与停止清理；TUCam SDK 使用替身，无需真实设备。Windows 采集机与 MIChrome-20 的正式客户端闭环仍待验证。

## Windows 采集机部署

采集机需要：64 位 Python 3.10+、一个只装 `websockets` 的独立虚拟环境、`client.py`、`usb_capture.py`、`tucam_sdk.py`，以及厂商 SDK 的 `runtime/x64` 目录（`TUCam.dll` 及其依赖 DLL；缺少 `msvcp120.dll`/`msvcr120.dll` 时先装 SDK 自带的 `redist/vcredist_2013_x64.exe`）。SDK 包内不含相机驱动（无 `.inf`/`.sys`），驱动需另行安装；插上相机后设备管理器能列出鑫图设备是前提。

采集机若不是专用机器，必须用虚拟环境，不要往全局 Python 装包：

```powershell
# 以管理员 PowerShell 打开采集机，把 SDK 运行时放到固定位置
Copy-Item -Recurse 'TUCam_SDK\runtime\x64' 'C:\TUCam\' -Force
# 程序文件与虚拟环境
New-Item -ItemType Directory -Force 'C:\incubator-camera' | Out-Null
Copy-Item camera\client.py, camera\usb_capture.py, camera\tucam_sdk.py 'C:\incubator-camera\'
py -3.11 -m venv C:\incubator-camera\.venv
C:\incubator-camera\.venv\Scripts\python.exe -c "import struct, sys; print(sys.version, struct.calcsize('P') * 8)"
C:\incubator-camera\.venv\Scripts\python.exe -m pip install -r camera\requirements-pi.txt
```

上面那句必须打印 `64`；32 位解释器加载 `TUCam.dll` 会失败。

先把 `camera.env.example` 里的值写成系统环境变量（或在上面的同一个 PowerShell 会话里 `$env:` 设置），CA 文件放在 `C:\incubator-camera\incubator-ca.pem`。然后前台验证一次：

```powershell
cd C:\incubator-camera
.\.venv\Scripts\python.exe -u client.py --server https://175.24.182.190
```

看到 `connected device=camera-001` 后，在网站点击手动拍照。确认任务完成、照片可查看和下载、`%LOCALAPPDATA%\incubator-camera\tmp\` 中照片已清理。仅显示重连日志或 TLS 可连接不算拍照闭环验证通过。通过后 Ctrl+C 退出。

开机自启动可用「任务计划程序」创建：触发器「登录时」（需要无人登录时运行则选「计算机启动时」并勾选「不管用户是否登录都要运行」），操作指向 `C:\incubator-camera\.venv\Scripts\python.exe`，参数 `-u C:\incubator-camera\client.py`，起始位置 `C:\incubator-camera`，并在任务的环境里保证上面几个变量已设置。旧树莓派方案用的 `deploy/incubator-camera.service` 已不适用于采集机。

## Windows 采集机单张采集

`usb_capture.py` 通过 `tucam_sdk.py`（厂商 `TUCam.py` 的副本，仅把 DLL 加载改成可配置）调用 TUCam SDK，需要**64 位** Python；32 位解释器加载 DLL 会失败。默认相机索引 `0`，关闭自动曝光并把曝光固定为 100 ms，采集前丢弃约 2 秒的预热帧，再存成 JPEG。在文件所在目录执行：

```powershell
.\.venv\Scripts\python.exe usb_capture.py --output C:\Temp\incubator-tucam-test.jpg
```

成功返回 `captured_at`（读取照片帧时的 Unix 时间），退出码为 `0`，图片保留供检查。输出文件必须是尚不存在的 `.jpg` 路径；重复测试前可改用新的文件名。SDK 会自己在保存路径后追加扩展名，所以传给它的只有基名，最终文件就是 `--output` 指定的那个 `.jpg`。该命令只拍照，不连接服务器。

父进程默认在 30 秒后终止卡住的采集子进程，等待其退出并删除残留文件；可用 `--timeout` 调整。正常路径在成功、读取失败、写盘失败时均按 `Buf_AbortWait`→`Cap_Stop`→`Buf_Release`→`Dev_Close`→`Api_Uninit` 顺序释放；强制终止时由操作系统关闭子进程的设备句柄。

后续客户端可调用 `await capture_photo(output, device=0, timeout=30)` 获得拍摄时间。成功照片由调用者在上传结束后删除；采集失败或取消时由模块删除残留文件。采集不阻塞客户端事件循环。

本机无相机测试（标准库即可运行）：

```powershell
python -m unittest discover -s camera/tests -p test_usb_capture.py -v
```

测试用替身 SDK 验证独立子进程、失败清理、超时、取消和事件循环响应性。TUCam SDK 采集需要 x86-64 Windows，树莓派使用下面的 OpenCV 方式。

## 树莓派 OpenCV 采集

客户端兼容 Python 3.7。把 `client.py`、`usb_capture.py` 和 `requirements-pi.txt` 放到 `/opt/incubator-camera/`，使用 `python3 -m venv --system-site-packages /opt/incubator-camera/venv` 让虚拟环境复用系统 OpenCV，再用该环境安装 `requirements-pi.txt`。

单张试拍使用 `/opt/incubator-camera/venv/bin/python /opt/incubator-camera/usb_capture.py --output /tmp/incubator-usb-test.jpg`。默认相机索引为 `0`，沿用相机曝光，预热约 2 秒后保存 `.jpg` 或 `.jpeg`。

将配置模板复制到 `/etc/incubator-camera/camera.env`，填写对应 Token，并放置 CA 公钥证书。程序目录和 `/var/lib/incubator-camera/tmp` 归运行服务的 `pi` 用户所有。前台拍照上传验证通过后，可安装 `deploy/incubator-camera.service` 到 `/etc/systemd/system/`，执行 `sudo systemctl daemon-reload` 和 `sudo systemctl enable --now incubator-camera`。

## 本地验证

在已安装 `fastapi`、`uvicorn`、`websockets >= 14` 的 Python 环境中，从仓库根目录运行：

```powershell
python server/tests/test_camera_capture.py
```

测试会创建临时数据库、测试 Token 和真实本机 HTTP/WebSocket 服务，运行模拟相机，验证成功上传、原图读取、忙和离线拒绝、错误上传、断线及临时文件清理。不会连接真实服务器或摄像头。

## 手动运行模拟器

先初始化本地 SQLite 数据库并配置 Token 文件，步骤见 `server/README.md` 的相机手动拍照章节。启动本地服务器后：

```powershell
$env:INCUBATOR_CAMERA_TOKEN = '<camera-001 对应的测试 Token>'
python camera/simulator.py --server http://127.0.0.1:8000 --image C:/path/to/test.png
```

可加 `--capture-delay 2` 模拟耗时拍摄。HTTPS 服务器使用自签 CA 时传入 `--ca C:/path/to/incubator-ca.pem`，不关闭证书校验。

模拟器先发送 `hello`，随后每 10 秒报告心跳及忙状态；接收 `capture` 后依次报告 `capturing` 和 `uploading`，复制测试图片到临时目录并上传。无论上传成功或失败，都删除该临时副本，不修改原测试图片，不重试上传。模拟器断线后退出，不自行重新执行旧任务。

服务器相机通道部署与采集机实机联调在后续开发项中完成。
