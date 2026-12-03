# 阀门计时回归测试

在仓库根目录运行（需要本机 g++）：

```powershell
New-Item -ItemType Directory -Force -Path tmp/valve-controller | Out-Null
g++ -std=c++11 -Wall -Wextra -Werror -I firmware/test/valve_controller/stubs -I firmware/src firmware/test/valve_controller/test_valve_controller.cpp firmware/src/ValveController.cpp firmware/src/SystemState.cpp -o tmp/valve-controller/test.exe
if ($LASTEXITCODE -eq 0) { & ./tmp/valve-controller/test.exe }
```

测试直接编译生产用的 `ValveController.cpp` 和 `SystemState.cpp`，以桩替代 GPIO、串口和时钟，不连接实机。

覆盖按缺口计算剂量、固定本次脉冲时长、关阀后观察、浓度仍上升时继续等待、49,000/50,000 ppm 回差、拒绝超过剩余缺口的最小脉冲、异常关阀和毫秒计数回绕；同时验证测试模式不会自动补气、拒绝无效读数、只执行一次 100 或 50 ms 脉冲，以及终止后不会重新触发。

另以带有 60 秒测量延迟的理想无泄漏模型验证多次补气不会叠加，并能在配置剂量模型成立时进入控制区间。该测试不替代实际气路标定。
