# SHT40 替换测试

`sht40_test` 环境使用 Sensirion 官方 `Sensirion I2C SHT4x` 库替代 AHT20，
同时读取温度和湿度。默认环境仍使用 AHT20，`sim` 环境仍使用模拟数据。

## 接线和采样

| SHT40 模块引脚 | ESP32-S3 |
| --- | --- |
| VDD/VCC | 3.3V |
| GND | GND |
| SDA | GPIO1 |
| SCL | GPIO2 |

按模块标注核对针脚顺序。默认地址为 `0x44`；若模块地址不同，修改
`src/Config.h` 的 `Sht40Address`。

每秒以高精度模式读取一次，内部加热器关闭。沿用现有温度范围和跳变限制，
读数通过 `SystemState` 提供给温控、显示和遥测。
通信或 CRC 校验失败会使温湿度失效，温控暂停加热，每 5 秒尝试重新连接。

## 编译、烧录和查看日志

在项目根目录使用 PowerShell 执行：

```powershell
& 'C:\Users\Emila_58035\.platformio\penv\Scripts\platformio.exe' run -e sht40_test
& 'C:\Users\Emila_58035\.platformio\penv\Scripts\platformio.exe' run -e sht40_test -t upload
& 'C:\Users\Emila_58035\.platformio\penv\Scripts\platformio.exe' device monitor -b 115200
```

恢复 AHT20 时，将编译和烧录命令的环境改为 `adafruit_feather_esp32s3`。

## 实机检查

1. 启动日志出现 `[SHT40] Ready`，随后每秒输出温湿度；确认屏幕和遥测读数。
2. 在稳定环境中与参考温度计比较，观察读数和温控表现。
3. 模拟传感器断线，确认读数失效、加热占空比归零。
4. 恢复连接，确认自动重连、温湿度恢复，加热控制恢复。

该环境运行真实加热和阀门控制，编译通过不能替代上述实机检查。
