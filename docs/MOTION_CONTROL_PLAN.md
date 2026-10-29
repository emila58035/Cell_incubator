# 三轴运动平台网页控制开发方案

更新时间：2026-10-29。状态：方案待确认，未开始写代码。

目标：把 `tmp/xbox/` 里已实机验证的手柄点动逻辑，改造成"网页 → 现场主机 → 雷赛 SMC304"的常驻服务，并与现有远程拍照网页合并为同一入口。

---

## 1. 本仓库现状（与提示词冲突的地方先摆出来）

| 项 | 实测现状 | 与提示词的冲突 |
|---|---|---|
| 网页端 | `server/static/camera.html`（培养箱相机），由云服务器 `175.24.182.190` 的 Nginx 反代到 `127.0.0.1:8000`，整站套 Nginx Basic Auth | 提示词说"远程拍照网页"，实际它不在现场，也不在树莓派上 |
| 后台 | `server/app.py`（FastAPI）+ `server/camera_api.py`；相机走独立 WebSocket | 可复用结构与样式，但业务上不应塞进遥测服务 |
| 树莓派 | Pi 4B 2GB，Raspbian 10 Buster，**armv7l 32 位，Python 3.7.3**（`docs/RASPBERRY_PI_CAMERA_PLAN.md:11-12`） | 提示词要求 Python 3.9+ / FastAPI，直接落不了地 |
| 树莓派连法 | **主动出站** `wss://…/api/v1/camera-stream`，不开放入站端口 | 网页要直接控制它，需要额外通道 |
| 运动 SDK | 只有 Windows x64 的 `LTSMC.dll`，`tmp/xbox/xbox_control.py:107-229` 已实测 | 树莓派加载不了 |

`Motion` 里值得原样保留的语义（已抄过一遍，确认无偏差）：`smc_set_connect_timeout(500)` → `board_init` → `get_total_axes` 校验 → `stop_all`；`heartbeat()` 250ms 检查运动轴 `check_done`，非 0 判故障；`stop_all()` 逐轴 try，单轴失败继续其余轴；换向先 `smc_stop(mode=1)` 并把速度记 0，下一轮 `check_done==1` 才发反向 `vmove`；同号调速用带符号的 `smc_change_speed_unit`。

---

## 2. 阻塞项 1：路线选择

结论：**先走 b（现场 Windows 主机执行运动），同时把 a 作为后续替换项追。**

| 路线 | 判断 | 理由 |
|---|---|---|
| a) 雷赛给 ARM `.so` | 保留，但不当主路 | 现有 Pi 是 32 位 armv7 + Buster，厂商大概率只出 aarch64/x86_64；即便拿到也得重装 64 位系统，相机栈要一起返工 |
| **b) Windows 小主机执行，网页/调度在别处** | **选它** | 唯一今天就能开工、且运动语义已在同一台雷赛控制器上验证过的路线；`ctypes` 代码可直接复用 |
| c) 自己实现以太网协议 | 不选 | 需要抓包逆向，出错是撞机不是报错 |
| d) 换控制卡/驱动 | 不选 | 等于重新验证一套硬件 |

因此代码按"`MotionBackend` 抽象 + 可替换实现"组织，三套实现：

- `MockBackend`：阶段 1，无硬件、无厂商库；
- `LtsmcDllBackend`：阶段 2，Windows，`ctypes.CDLL/WinDLL`；
- `LtsmcSoBackend`：预留，拿到 Linux 库后只加这一个文件，其余不动。

**向雷赛索取时要说清的：** 控制器型号（贴纸 SMC304）、固件版本、当前 SDK 版本、是否提供 Linux 库及其架构（x86_64 / aarch64 / armhf）。这三样决定 a 路线是否重启。

---

## 3. 拓扑（需要你拍板的一件事）

现有相机页在公网，树莓派只能出站；Windows 主机在现场。所以"网页怎么够到现场"有三种接法：

| 方案 | 链路 | 代价 |
|---|---|---|
| **T1 局域网直连（推荐做阶段 1–2）** | 浏览器 → 现场主机:8000 → 控制器 | 只能在现场/同一 Wi-Fi 用，最稳，300ms 死人开关无跨网抖动 |
| T2 云中继 | 浏览器 → 云 → 现场主机出站 WSS → 控制器 | 复用相机模式，远程可用；但控制帧多两跳，网络抖动会误触发停机（安全但难用） |
| T3 树莓派做入口 | 浏览器 → Pi → 现场主机 → 控制器 | 多一跳，且 Pi 的 Python 3.7 要锁老版本 FastAPI；除非真需要 Pi 当现场网关，否则不值得 |

建议：阶段 1–2 用 T1 把逻辑和硬件跑通，阶段 3 再按实际使用场景决定是否加 T2；**死亡开关的权威判定永远放在离硬件最近的那台（现场主机）**，云端只做转发。若你确认"必须远程操作"，我把 T2 提前。

---

## 4. 服务设计

### 4.1 进程与并发

- 一个 `FastAPI` 进程 + **一个 SDK 工作线程**。HTTP/WS 处理器只构造命令对象入队，用 `Future` 等结果；所有 `ctypes` 调用只在工作线程发生。
- 工作线程自带 250ms tick：做心跳、TTL/死人开关、状态快照。**不放 asyncio 任务**，事件循环卡住时看门狗仍生效。
- 状态机：`disconnected → connected → (enabled) → moving`；`fault`（轴意外停止/库错误）与 `estopped`（锁存）为终态，只能走 `unlock` 或重连。
- 启动：只连接、`stop_all`、读轴数校验，**不使能、不回零、不运动**。systemd 重启后同样如此。

### 4.2 接口（在提示词基础上做的调整）

前缀统一 `/api/motion/`，与现有 `/api/v1` 分开，避免和遥测混：

| 接口 | 调整点 |
|---|---|
| `GET /health` `GET /status` | 加 `state`、`fault_reason`、`last_error`（保留原始非 0 错误码） |
| `POST /connect` `POST /disconnect` | 幂等；`disconnect` 内部 = `stop_all` → `board_close` |
| `POST /enable` | 带 `{axes:[0,1,2], enabled:bool}`；使能后轮询 `smc_read_sevon_pin==0`，超时判失败 |
| `POST /estop` `POST /unlock` | 锁存；`unlock` 前置条件：速度全 0、`check_done` 全 1、无活动会话 |
| `POST /jog` | `{axes:{0:v,1:v,2:v}, ttl_ms}`，`ttl_ms ∈ [50,300]`；语义是"续租"，不续租就停 |
| `POST /move` | `{axis,pos,mode,speed}`；`pos` 与 `speed` 都受服务端上限约束，超限 400 |
| `GET /positions` | 10Hz 轮询；同时 `WS /ws/state` 推状态，页面用哪个都行 |
| `WS /ws/control` | 帧 `{seq,ts,v:[z,x,y],ttl_ms}`，**单写者会话**：新连接携带 `session` 才能替换，否则 409 |

服务端硬上限（配置项，不是前端说了算）：`max_speed`（默认 1000 单位/s）、`max_accel_time`、`max_rel_move`、`max_abs_range`。API 默认单位是脉冲；毫米换算系数可配（Z 1600、X/Y 6400 脉冲/mm），只在 UI 层做显示/换算，避免歧义。

### 4.3 安全底线（不可协商）

1. 所有持续运动 300ms 无新帧 → `stop_all()`。判定在现场主机，不依赖浏览器。
2. 所有停止路径（TTL、异常、信号、WS 断开、刷新、进程退出、systemd stop）收敛到同一个 `stop_all()`；`stop_all()` 本身逐轴容错。
3. 单控制源；第二个标签页被拒并提示"已有会话"。
4. 速度只从 0 起转（`set_profile_unit` + `vmove`）；换向必须等停稳，不在未停稳时反向。
5. 任何非 0 返回码：原样写日志 + 原样进 API 响应，不吞、不改写。
6. 启动不使能、不自动恢复运动。

### 4.4 目录与配置

新增 `motion/`（独立服务，不改 `server/` 现有代码）：

```
motion/
  app.py            FastAPI + 静态页 + 路由
  core.py           状态机、命令队列、看门狗、限幅
  backend/base.py   MotionBackend 抽象
  backend/mock.py   假后端（带位置积分，便于网页联调）
  backend/ltsmc.py  Windows ctypes 实现（移植 Motion）
  config.py         JSON 校验（沿用 tmp/xbox/xbox_control.py:62-93 的思路）
  config.json       连接参数、轴映射、限幅、换算系数、日志级别
  static/           运动控制页（复用 camera.html 的样式与写法）
  tests/            假后端单元测试
  deploy/motion.service
```

前端合并策略：先在 `motion/static/` 做独立页面，样式直接抄 `camera.html`；跑通后在 `camera.html` 里加"运动控制"卡片链过去，两页共用 Nginx Basic Auth。不改现有页面结构，避免动到已部署的相机功能。

### 4.5 日志

JSON 行 → stdout → journald。每条记录含 `ts`、`source`（http/ws/watchdog/signal）、`action`、`args`、`result`、`error_code`、`axis`、`state`。指令与停机各一条，不刷屏（jog 帧只记状态变化）。

---

## 5. 分阶段与验收

沿用提示词的三阶段，落到本仓库：

**阶段 1**：`MotionBackend` + `MockBackend` + 全部 HTTP/WS + `--dry-run` + 单元测试。验收：不接硬件，网页点动看到位置积分回显；关标签/断网 300ms 内回"已停止"；`pytest` 全绿且不依赖真机。

**阶段 2**：`LtsmcDllBackend`，现场 Windows 主机，单轴低速点动。验收：方向一致；松手/超时 300ms 内停；反向前有明确停稳等待（日志可证）；单轴 stop 返错时其余轴仍停；故障态可复现（拔限位/断网）。

**阶段 3**：三轴联动、定位、回零（取决于控制器是否配了回零）、故障恢复、T2 远程接入、运维文档、现场检查表。

移植测试重点（对应 `tmp/xbox/tests/test_xbox_control.py`）：等待停稳再反向、单轴 stop 失败继续其余轴、启动需先归零/松开、锁存不可被误清除。

---

## 6. 我做出的假设

1. 控制器与现场主机同网段（`192.168.5.11` 可达），尚未验证。
2. 现场可以留一台常开 Windows 主机（就是现在跑手柄脚本的那台）。
3. 网页与运动共用 Nginx Basic Auth，不做多用户/权限分级。
4. 阶段 1 不修改 `server/` 与已部署的相机功能。
5. 轴映射按"函数名"暂定 0=Z、1=X、2=Y、3=E，**必须现场核对后才写进配置定稿**。
6. 不显式调用 `smc_set_el_mode`（会改变设备原有行为），限位按控制器既有配置。

---

## 7. 需要你确认

1. **路线**：接受 b（现场 Windows 主机执行运动）吗？还是要求先向雷赛索取 Linux 库、按 a 路线重装 64 位系统？
2. **使用场景**：现场操作，还是必须远程（决定 T1 还是 T2）。
3. **现场主机**：能否常开一台 Windows 机器？就是现在跑手柄脚本的那台吗？
4. **运动需求**：除点动外要不要"输入坐标自动到位"？精度要求多少（脉冲级还是 0.01mm）？要不要回零？
5. **权限**：需要区分"能动设备"和"能解除急停"的人吗？
6. **现场核对**：轴号/方向/限位/急停接线什么时候能核？`smc_set_el_mode` 要不要由本服务设置（默认不动）。
