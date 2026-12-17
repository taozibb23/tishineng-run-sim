# 体适能校园跑轨迹模拟（自研轨迹引擎）

一个体适能校园跑接口学习与轨迹模拟项目：保留上游的命令行管理、公版/私版 SDK 和跑步上传流程，把轨迹来源改为 **每次开始跑步时自动打开地图、由你实时绘制路线**，不再复用账号历史运动记录。

> **先说明：主程序是终端菜单。** 开始跑步后程序会自动打开地图并实时获取这一趟的打卡点；你在地图上直接点路线，虚拟位置就按你实时画出的线走；路线画到尽头时位置停在端点，继续画线才会继续前进。达到本次随机目标距离后自动结束并上传。浏览器里的 `http://127.0.0.1:8765/` 是可选的人脸抓拍辅助页。必须先从终端启动主程序，按菜单完成“更新学校列表 → 授权账号 → 开始跑步”，单独运行 `live_face.py --demo` 只是测试拍照，不会进入学校流程。

## 学习来源与参考

本项目最初从下面这个仓库学习接口流程与 SDK 封装，并在其基础上继续改造：

- 上游仓库：[taozibb23/TiShiNengRunning](https://github.com/taozibb23/TiShiNengRunning)
- 参考基础提交：[`6cc8abc`](https://github.com/taozibb23/TiShiNengRunning/tree/6cc8abc503880821ecdc724d05e6efcec787d5f4)
- 上游许可证：GPL-3.0

从上游学到并沿用的内容：

- 体适能公版/私版 SDK 的请求格式、字段加密与签名方式；
- 学校列表、账号授权、跑步设置、记录上传等接口的调用顺序；
- SQLite 账号/路线数据结构与命令行交互框架；
- 跑步任务中人脸校验、检查点、上传参数的总体流程。

本项目新增或重写的核心部分：

- `TiShiNengRunning/realistic_track.py`：真实感轨迹生成引擎；
- `tsn_path_sim.py`：生成公版/私版上传 JSON 的命令行工具；
- `route_draw.html`：鼠标点选路线并导出 GPX 的本地网页工具；
- `validate_run_json.py`：轨迹物理量/统计量自洽校验器；
- 跑步流程改造、接口字段一致性修复与说明文档。

更细的来源声明见 [NOTICE.md](<NOTICE.md>)，全部改动清单见 [RUN_TRACK_README.md](<RUN_TRACK_README.md>)，APK 静态分析记录见 [APK_REVERSE_NOTES.md](<APK_REVERSE_NOTES.md>)。

## 功能

- 三种跑步类型：晨跑 / 阳光跑 / 自由跑（沿用上游）；
- 自动生成平滑闭合环路，支持指定距离与配速；
- 电脑浏览器地图实时画线（可搜索学校；程序实时获取打卡点并按你画出来的线移动；默认实时模式无需保存）；
- 每次打开地图默认随机距离 2.51~3.50km、基础配速 5:00~7:00/km；实际运动速度按距离分段在 4:30~7:00/km 内变化；
- 每次变速度持续 150~500m，变速度起点间隔 200~1000m，距离均为非整数、非整百米的一位小数；
- 地图页按已授权账号、当前起点实时获取本趟打卡点；**每次只使用这一趟起点返回的那一组 3 个点，不会把历史/池子里的其他点合并进来**；这 3 个点会在开始时全部显示；
- 打卡点在地图上直接显示名称；接口/高德 GCJ-02 坐标会转为 OSM 的 WGS-84 坐标显示，画好的路线回传前再转回 GCJ-02，避免点位和路线整体偏移；
- 约 1Hz 采样、轻微时间抖动与偶发丢点；
- AR(1) 横向 GPS 噪声，轨迹不会精确贴合规划线；
- 速度带自相关、起步热身、慢走段和转弯限速；
- 步频随速度变化，步数与分段步数严格自洽；
- 按上传坐标重算距离，目标距离与折线距离一致；
- 检查点按轨迹实际进入半径的时间生成；
- 公版起点设置、起始人脸与轨迹首点坐标保持一致；
- 提供本地校验脚本，生成后可直接检查结果；
- 公版人脸上传默认使用实时抓拍页面：开始/中途/结束人脸校验都在手机或电脑浏览器里现拍一张；设置 `TSN_FACE_SOURCE=profile` 才退回档案照。

## 快速开始

环境：Python 3.10+（上游声明 3.7+，本仓库在当前 Linux + Python 3.10 环境验证）。

```bash
pip install -r TiShiNengRunning/requirements.txt
```

### 1. 在电脑地图上画路线

```bash
python3 route_map_server.py
# 浏览器打开终端打印的地址，默认是 http://127.0.0.1:8090/route_draw.html
```

地图页面（OpenStreetMap，需联网；Leaflet 已放在 `vendor/leaflet/`）：

1. 搜索框输入学校/地点，或直接拖动地图到学校；
2. 在地图上点击拐点描路线，点错可点圆点删除或“撤销”；
3. 勾选/取消“闭合环路”；
4. 左侧**目标距离**和**基础配速**每次打开都会自动随机（2.51~3.50km、5:00~7:00/km），可直接用也可以手动改；跑步中各段速度还会在 4:30~7:00/km 之间随机变化；
5. 默认实时模式下，你每点一个拐点，浏览器会把当前路线发给程序；程序按你实时画出的线移动。路线没有画到的位置，位置会停在端点等待。达到目标距离后自动结束。点“保存到项目”的旧绘制模式可用 `TSN_LIVE_DRAW=0` 启用。

页面会实时显示已画折线长度，并提示：闭合路线目标距离更大时会多圈累计，开放路线会沿原路折返累计。

**打卡点规划**（需要先在终端菜单 `2` 授权账号）：

- 在“学校打卡点”里选择账号、跑步类型，点“获取/刷新打卡点”；起点取第 1 个已画路线点，没有画点时用地图中心；
- 每次从接口获取到的都只是**这一趟随机抽中的 3 个打卡点**；页面只保留这一组，不显示打卡点池里的其他点；
- 实时模式开始跑步时直接显示本趟这一组 **3 个打卡点**，位置和名称都按本次取到的点表；
- 不同次 `getSetting` 返回的池子点位不会合并；点击“获取/刷新”只会用新的这一组替换旧组；
- 实时模式点“获取/刷新打卡点”会用这一趟的新点表**替换**旧点表，不再把多次获取的点合并累积；自动刷新在实时模式关闭；非实时模式仍保留原来的获取逻辑；
- 跑步进行中刷新地图页/重新打开地图，服务端会直接返回本趟点表并拒绝重新调用 `getSetting`，防止换掉本趟 `identify` 或刷新 token 导致中途人脸 401；
- 开跑时优先复用地图预览时保存的 `exerciseSetting`（`routes/prepared_setting.json`，默认 30 分钟内有效），这样地图上看到的打卡点就是本趟实际打卡点；缓存不存在或过期时会重新获取并提示，点表可能变化；
- 跑步开始后，程序把本次实际轨迹、当前位置和打卡点写入 `routes/live_run.json`；地图页每秒读取并显示绿色已跑轨迹、当前位置、打卡点已到达/未到达状态。运行中默认不再请求 `getSetting`（`TSN_CHECKPOINT_POLL_SEC=0`），避免每次拿到不同随机点表；
- 未到达的打卡点显示橙色，路线进入 `okRadius`（缺失时默认 50m）后变绿；保存前会提示还有多少个打卡点没被路线经过；
- 如果学校接口没有返回打卡点，或者起点不在校区、token 失效，页面会提示原因；重新授权后点“刷新账号”。

> 打卡点列表来自 `exerciseSetting`（公版）或 `getSportSetting`（私版），`campusList` 会按账号的 campusId 选校区。实际跑步时仍按服务端返回的完整 `pointList` 做校验与上传。
>
> **严格按手绘路线跑**：默认 `TSN_STRICT_DRAWN_ROUTE=1`，轨迹直接沿你在地图上画的折线生成，不做平滑、不为了打卡点自动绕路；`TSN_FORCE_CHECKPOINT_ROUTE` 默认改为 `0`。
>
> **绕过打卡检查**：默认 `TSN_BYPASS_CHECKPOINTS=1`；路线没经过的打卡点会按时间补进 `okPointList`，但不会改动你的运动轨迹。服务端可能拿 GPS 轨迹核对打卡点，严格路线下漏点存在被判无效的风险。需要自动绕路时把 `TSN_FORCE_CHECKPOINT_ROUTE=1` 打开。

### 2. 生成并校验轨迹

地图导出的 JSON 带距离和配速，`tsn_path_sim.py` 可以直接读取：

```bash
python3 tsn_path_sim.py --gpx routes/latest.json --out run.json
python3 validate_run_json.py run.json
```

GPX 或手动指定参数也可以：

```bash
python3 tsn_path_sim.py --gpx route_xxx.gpx --distance 3 --pace 6:00 --out run.json
```

自动生成模式：

```bash
python3 tsn_path_sim.py --lat 31.2304 --lon 121.4737 --distance 5 --pace 5:30 --out run5k.json
```

### 3. 进入正式流程（终端菜单）

```bash
cd ~/Foray_project/tishineng-run-sim
./start.sh
# 等价于：python3 TiShiNengRunning/main.py
```

启动后会在终端看到菜单，顺序是：

1. `1` 更新学校列表（首次或学校有变化时）；
2. `2` 授权账号（选择学校、输入账号密码）；
3. `3` 开始跑步（选择账号 → 跑步类型 → 程序自动打开实时地图 → 地图实时获取并显示本趟 3 个打卡点 → 你直接在地图上点拐点；程序从第一段线开始按实时画出的路线移动，路线到头停住；达到随机目标距离后自动结束并上传）。

默认实时模式不需要画完再点保存，也不需要在终端输入距离/配速：地图打开时窗口里已经有本次随机距离和基础配速，程序在收到至少两个路线点后启动实时画线跑步。`TSN_LIVE_DRAW=0` 可切回旧的“先画完保存 → 终端输入/确认 → 再开跑”流程。

- 轨迹来源：每次都在自动打开的浏览器地图上点击绘制；保存后使用 `routes/latest.json`；
- 地图实时显示：跑步开始后，页面会显示实际生成轨迹、当前位置、已到达/未到达的打卡点；数据来自 `routes/live_run.json`。

确认开始后，程序会自动在电脑浏览器打开实时人脸抓拍页，并在终端打印地址（形如 `http://192.168.x.x:8765/`）：

- 电脑本机用 `http://127.0.0.1:8765/`，浏览器有摄像头权限时显示实时预览；页面默认勾选“自动抓拍”，提示后约 3 秒倒计时自动拍摄，也可以手动点“拍摄并上传”或“上传已有照片”；
- 手机和电脑在同一局域网时，用打印出的局域网地址打开，点击“打开摄像头拍照”会调用手机相机；
- 保持该页面打开，人脸流程为：开始跑步时第 1 次人脸 → 服务端 `middleFaces` 指定里程处第 2 次人脸（该字段是公里数，如 `1.079` = 全程 1.079km 处）→ 点击结束时第 3 次人脸。真机通常表现成完成第一个打卡点后继续跑约 200 多米触发；触发前约 20 秒提示，`TSN_OPEN_BROWSER=0` 可关闭自动打开浏览器。

> 抓拍服务只在“开始跑步”确认后、且学校配置了人脸校验时启动。若浏览器打不开地址，先在项目目录单独测试：
> 
> ```bash
> python3 TiShiNengRunning/live_face.py --demo
> ```
> 
> 这是**独立演示**：页面会显示橙色提示“独立演示模式，本页未连接跑步程序”，只验证摄像头和上传按钮，不会进入学校流程。要真正跑流程请用上面的 `start.sh`。
> 
> 终端会打印 `http://127.0.0.1:8765/` 和局域网地址；本机用前者，手机/其他设备用后者（同一 WiFi、关闭路由器 AP 隔离、防火墙放行 TCP 端口）。端口被占用时会自动换到 8766/8767…，以终端实际打印为准。远程主机/WSL/容器运行时，需要把 8765 端口转发到能访问的本机地址；如果局域网始终连不上，直接用本机页面并点“上传已有照片”即可继续。

可选环境变量：

| 变量 | 作用 |
|---|---|
| `TSN_MAP_PORT` | 地图服务端口，默认 8090；主程序启动地图服务时使用 |
| `TSN_PREPARED_SETTING_MAX_AGE` | 复用地图预览 `exerciseSetting` 的最大秒数，默认 1800 |
| `TSN_ROUTE_FILE` | direct-run 用：直接指定 GPX/JSON 路线；主菜单开始跑步时始终用地图绘制 |
| `TSN_START_LAT` / `TSN_START_LON` | 自动生成环路的起点 |
| `TSN_PACE_SEC_PER_KM` | direct-run 用：基础配速（秒/公里）；主菜单用地图页数值 |
| `TSN_NATURAL_SPEED` | 默认 `1`：按距离分段随机速度，每段配速在 4:30~7:00/km，分段 150~500m、间隔 200~1000m；设为 `0` 回到旧的 AR 速度波动 |
| `TSN_LIVE_DRAW` | 默认 `1`：开始跑步后实时取点、实时画线、位置跟线；设为 `0` 恢复旧的先画完保存再开跑 |
| `TSN_DEVICE_BRAND` / `TSN_DEVICE_MODEL` / `TSN_OS_VERSION` / `TSN_ABI_LIST` | 覆盖设备画像（默认 OPPO PLA110 / Android 16；也可复制 `device_profile.example.json` 为 `device_profile.json` 改型号和系统版本） |
| `TSN_FACE_SOURCE` | 默认 `live` 使用实时抓拍；设为 `profile` 退回账号档案照 |
| `TSN_LIVE_FACE_PORT` | 抓拍页面端口，默认 8765 |
| `TSN_FACE_TIMEOUT` | 单次等待拍照超时秒数，默认 180 |
| `TSN_OPEN_BROWSER` | 默认 `1`：启动抓拍页时自动用默认浏览器打开本机地址；设为 `0` 关闭 |
| `TSN_MIDFACE_UNIT` | 默认 `km`：`middleFaces` 数值按公里处理；设为 `ratio` 时按全程比例处理 |
| `TSN_BYPASS_CHECKPOINTS` | 默认 `1`：路线未覆盖全部打卡点时允许自动处理并补齐 `okPointList`；设为 `0` 则严格按实际经过点校验 |
| `TSN_STRICT_DRAWN_ROUTE` | 默认 `1`：手绘路线不做平滑，严格按画的折线运动；设为 `0` 恢复平滑 |
| `TSN_FORCE_CHECKPOINT_ROUTE` | 默认 `0`：严格按手绘路线，不为打卡点自动绕路；设为 `1` 才会插入缺失打卡点 |
| `TSN_CHECKPOINT_POLL_SEC` | 跑步等待期间刷新打卡点的间隔秒数，默认 0 关闭；运行中重复调用 getSetting 会拿到服务端新的随机点表，真实模拟时保持 0 |
| `TSN_LIVE_FACE_DIR` | 临时抓拍图片保存目录，默认 `live_faces/` |

## 目录结构

```text
.
├── README.md
├── NOTICE.md
├── LICENSE
├── RUN_TRACK_README.md          # 详细改动说明与用法
├── route_draw.html              # 电脑地图点选路线、距离/配速
├── route_map_server.py          # 启动地图页并把路线保存到 routes/
├── tsn_path_sim.py              # 生成轨迹 JSON
├── simulate_run.py              # 直接导出 GPX
├── validate_run_json.py         # 轨迹自洽校验
├── examples/
│   └── route_drawn_sample.gpx   # 示例手绘路线
├── vendor/leaflet/              # 本地 Leaflet 资源
└── TiShiNengRunning/            # 改造后的主程序与 SDK
    ├── main.py
    ├── realistic_track.py
    ├── live_face.py             # 手机/电脑浏览器实时人脸抓拍
    ├── tsnRunServer.py
    └── ...
```

## 本地验证样例

| 数据 | 折线距离 | 用时 | 步数合计==末点 e | 速度 lag-1 | 急折返 |
|---|---|---|---|---|---|
| 自动 3km 公版 | 3.000 km | 18.00 min | 3125==3125 | 0.883 | 0/1071 |
| 自动 3km 私版 | 3.000 km | 18.01 min | —（私版无 e 字段） | 0.898 | 0/1067 |
| 手绘 2km 公版 | 2.000 km | 11.49 min | 2016==2016 | 0.931 | 0/681 |

> 未指定 `--seed` 时每次数据会略有差异。

复现：

```bash
python3 tsn_path_sim.py --gpx examples/route_drawn_sample.gpx --distance 2.0 --pace 5:45 --out tsn_run_drawn.json
python3 validate_run_json.py tsn_run_drawn.json
```

## 已知限制

- 实时抓拍默认使用摄像头单张照片，满足“本次拍摄、与档案照不同”的目标；若服务端要求眨眼/转头等动作活体检测，单张照片仍可能通不过。`TSN_FACE_SOURCE=profile` 模式会复用账号档案照，检测面更高；
- 设备画像默认已按 USB/ADB 读到的真机信息设为 OPPO / PLA110 / Android 16（API 36）；如以后系统升级，用 `device_profile.json` 或环境变量更新 `os_version`；
- 公版 `environment.oppo`、`d/f/m/h` 为客户端自证字段，若服务端校验真实设备证明，会出现不一致；
- Python httpx 的 TLS/HTTP 指纹与真实 App 的 OkHttp 存在差异；
- 私版人脸接口尚未接入跑步流程；
- 学校自定义的 `limitSpeed`、`limitStride`、`limitStepFrequency`、`isSequencePoint` 阈值语义尚未逐校确认；
- 自动闭合环路不保证落在学校地理围栏内或经过学校检查点，正式上传前建议用鼠标把路线画到检查点附近；
- 默认会先自动补绕打卡点进入轨迹，再在必要时伪造 `okPointList`；如果目标距离比调整后的路线短、打卡点在截断部分之后，轨迹几何仍可能对不上，正式测试时把距离设够或关闭截断。

详细原因与处理记录见 [RUN_TRACK_README.md](<RUN_TRACK_README.md>)。

## 许可

本项目基于上游 GPL-3.0 代码修改，按 GPL-3.0 发布，见 [LICENSE](<LICENSE>)。第三方组件许可见 [NOTICE.md](<NOTICE.md>)。
