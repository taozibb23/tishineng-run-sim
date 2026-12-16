# 体适能校园跑轨迹模拟（自研轨迹引擎）

一个体适能校园跑接口学习与轨迹模拟项目：保留上游的命令行管理、公版/私版 SDK 和跑步上传流程，把轨迹来源改为 **自动生成闭合环路** 或 **鼠标绘制 GPX 路线**，不再复用账号历史运动记录。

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

更细的来源声明见 [NOTICE.md](<NOTICE.md>)，全部改动清单见 [RUN_TRACK_README.md](<RUN_TRACK_README.md>)。

## 功能

- 三种跑步类型：晨跑 / 阳光跑 / 自由跑（沿用上游）；
- 自动生成平滑闭合环路，支持指定距离与配速；
- 鼠标绘制 GPX 路线，简化后平滑并按目标距离生成跑步数据；
- 约 1Hz 采样、轻微时间抖动与偶发丢点；
- AR(1) 横向 GPS 噪声，轨迹不会精确贴合规划线；
- 速度带自相关、起步热身、慢走段和转弯限速；
- 步频随速度变化，步数与分段步数严格自洽；
- 按上传坐标重算距离，目标距离与折线距离一致；
- 检查点按轨迹实际进入半径的时间生成；
- 公版起点设置、起始人脸与轨迹首点坐标保持一致；
- 提供本地校验脚本，生成后可直接检查结果。

## 快速开始

环境：Python 3.10+（上游声明 3.7+，本仓库在当前 Linux + Python 3.10 环境验证）。

```bash
pip install -r TiShiNengRunning/requirements.txt
```

### 1. 鼠标绘制路线

浏览器打开 `route_draw.html`（Leaflet 已放在 `vendor/leaflet/`，地图瓦片需联网）：

1. 点击地图添加点；
2. 勾选“闭合环路”；
3. 导出 `route_xxx.gpx`。

### 2. 生成并校验轨迹

```bash
python3 tsn_path_sim.py --gpx route_xxx.gpx --distance 3 --pace 6:00 --out run.json
python3 validate_run_json.py run.json
```

自动生成模式：

```bash
python3 tsn_path_sim.py --lat 31.2304 --lon 121.4737 --distance 5 --pace 5:30 --out run5k.json
```

### 3. 进入正式流程

```bash
python3 TiShiNengRunning/main.py
```

依次选择学校、授权账号、开始跑步。跑步任务中会提示：

- 轨迹来源：自动生成（输入起点经纬度）或导入 GPX；
- 目标配速：例如 `6:00`，留空则在 5:30–6:30/km 内随机。

可选环境变量：

| 变量 | 作用 |
|---|---|
| `TSN_ROUTE_FILE` | 指定 GPX/JSON 路线 |
| `TSN_START_LAT` / `TSN_START_LON` | 自动生成环路的起点 |
| `TSN_PACE_SEC_PER_KM` | 目标配速（秒/公里） |
| `TSN_DEVICE_BRAND` / `TSN_DEVICE_MODEL` / `TSN_OS_VERSION` / `TSN_ABI_LIST` | 覆盖设备画像 |

## 目录结构

```text
.
├── README.md
├── NOTICE.md
├── LICENSE
├── RUN_TRACK_README.md          # 详细改动说明与用法
├── route_draw.html              # 鼠标绘制路线
├── tsn_path_sim.py              # 生成轨迹 JSON
├── simulate_run.py              # 直接导出 GPX
├── validate_run_json.py         # 轨迹自洽校验
├── examples/
│   └── route_drawn_sample.gpx   # 示例手绘路线
├── vendor/leaflet/              # 本地 Leaflet 资源
└── TiShiNengRunning/            # 改造后的主程序与 SDK
    ├── main.py
    ├── realistic_track.py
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

- 人脸校验仍使用账号档案照（像素微调 + JPEG 重编码），服务端若做活体检测或与档案照做感知哈希比对，仍可识别为复用图片；
- 公版 `environment.oppo`、`d/f/m/h` 为客户端自证字段，若服务端校验真实设备证明，会出现不一致；
- Python httpx 的 TLS/HTTP 指纹与真实 App 的 OkHttp 存在差异；
- 私版人脸接口尚未接入跑步流程；
- 学校自定义的 `limitSpeed`、`limitStride`、`limitStepFrequency`、`isSequencePoint` 阈值语义尚未逐校确认；
- 自动闭合环路不保证落在学校地理围栏内或经过学校检查点，正式上传前建议用鼠标把路线画到检查点附近。

详细原因与处理记录见 [RUN_TRACK_README.md](<RUN_TRACK_README.md>)。

## 许可

本项目基于上游 GPL-3.0 代码修改，按 GPL-3.0 发布，见 [LICENSE](<LICENSE>)。第三方组件许可见 [NOTICE.md](<NOTICE.md>)。
