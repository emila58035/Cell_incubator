# 单片机固件

本目录是完整的 PlatformIO 工程。VS Code / PlatformIO IDE 请直接打开本目录；服务端和相机端仍从仓库根目录下的 `server/`、`camera/` 开发。

## 构建入口

在仓库根目录使用 PowerShell：

```powershell
& 'C:\Users\Emila_58035\.platformio\penv\Scripts\platformio.exe' run -d firmware
& 'C:\Users\Emila_58035\.platformio\penv\Scripts\platformio.exe' run -d firmware -e sim
```

默认环境 `sht40_test` 使用 SHT40；`adafruit_feather_esp32s3` 使用 AHT20；`co2_pulse_test` 用于单次 CO₂ 脉冲实验。`sim` 模拟读数会驱动真实输出，绝不能烧录到连接加热器或阀门的设备。

在本目录运行时，省略 `-d firmware`。烧录使用 `run -d firmware -t upload --upload-port <COM口>`，串口监视使用 `device monitor -d firmware -p <COM口>`。根目录旧 `.pio/` 不再作为本工程的构建目录，新缓存生成在 `firmware/.pio/`。

## 配置与本地文件

- `src/`：固件源码和配置头文件。
- `include/`、`lib/`：工程头文件与本地库。
- `test/`：主机回归测试与桩文件。
- `src/Secrets.h`、`src/ServerCaCert.h`：本地联网配置，被 Git 忽略；模板与它们放在同一目录，迁移已有工程时需一并保留真实文件。

`platformio.ini` 中的 `${PROJECT_DIR}` 指向本目录。分区表 `tinyuf2-partitions-8MB.csv` 使用框架包内的文件。构建、烧录说明见[仓库说明](../README.md)，凭据交接见[接入指南](../docs/ONBOARDING.md)。

## 主机回归测试

从仓库根目录执行以下命令，需要本机 g++；不连接实际设备：

```powershell
New-Item -ItemType Directory -Force tmp/firmware-tests | Out-Null
g++ -std=c++11 -Wall -Wextra -Werror -I firmware/test/valve_controller/stubs -I firmware/src firmware/test/valve_controller/test_valve_controller.cpp firmware/src/ValveController.cpp firmware/src/SystemState.cpp -o tmp/firmware-tests/valve.exe
if ($LASTEXITCODE -eq 0) { & ./tmp/firmware-tests/valve.exe }
g++ -std=c++11 -Wall -Wextra -Werror -I firmware/test/valve_controller/stubs -I firmware/src firmware/test/capture_light/test_capture_light.cpp firmware/src/SystemState.cpp -o tmp/firmware-tests/capture-light.exe
if ($LASTEXITCODE -eq 0) { & ./tmp/firmware-tests/capture-light.exe }
g++ -std=c++11 -Wall -Wextra -Werror -I firmware/test/capture_light/stubs -I firmware/test/valve_controller/stubs -I firmware/src firmware/test/capture_light/test_light_controls.cpp firmware/src/LEDController.cpp firmware/src/SettingsStorage.cpp firmware/src/SystemState.cpp -o tmp/firmware-tests/light-controls.exe
if ($LASTEXITCODE -eq 0) { & ./tmp/firmware-tests/light-controls.exe }
```

覆盖范围见[阀门测试说明](test/valve_controller/README.md)及 `test/capture_light/` 中的现有用例。
