# 阀门计时回归测试

在仓库根目录运行（需要本机 g++）：

```powershell
New-Item -ItemType Directory -Force -Path tmp/valve-controller | Out-Null
g++ -std=c++11 -Wall -Wextra -Werror -I test/valve_controller/stubs -I src test/valve_controller/test_valve_controller.cpp src/ValveController.cpp src/SystemState.cpp -o tmp/valve-controller/test.exe
if ($LASTEXITCODE -eq 0) { & ./tmp/valve-controller/test.exe }
```

测试直接编译生产用的 `ValveController.cpp` 和 `SystemState.cpp`，以桩替代 GPIO、串口和时钟，不连接实机。

覆盖开阀期间跨浓度档位、脉冲结束后重新等待、手动关闭、数据失效、达到浓度上限和毫秒计数回绕；同时验证测试模式不会自动补气、拒绝无效读数、只执行一次 500 ms 脉冲，以及终止后不会重新触发。
