# 跑步轨迹模拟改版说明

## 改了什么

| 原问题 | 现在的处理 |
|---|---|
| 直接复用账号历史运动轨迹 | 删除跑步流程对 `queryPath()` 的调用；轨迹改为 **自动生成闭合环路** 或 **鼠标绘制 GPX**，两种方式都不读取历史运动记录 |
| 轨迹落点严格贴在旧折线上、无 GPS 噪声 | 新引擎在局部平面生成轨迹，叠加 AR(1) 横向噪声（约 1.25m）+ 独立小抖动，坐标保留 7 位小数 |
| 采样间隔恒为 1.0–1.3s 的均匀随机 | 约 1Hz，允许调度抖动（0.92–1.10s）和偶发丢点（约 0.6% 概率变 2s） |
| 速度是每点独立均匀随机，无起步/趋势 | 速度因子用 AR(1)（lag-1≈0.9）+ 慢波动；开头 18–30s 热身爬升；长距离有概率插入 8–20s 慢走段；急弯限速 |
| 折返点瞬间掉头 | 仅开放路线自动折返，距端点 10m 内减速；闭合路线直接循环 |
| 速度字段 9 位小数、与位移/Δt 完全一致 | 速度保留 2 位小数并叠加约 2% 的独立上报噪声 |
| 步距 0.7–0.9m 导致步频偏高 | 步频 = 175 + 15×(v−2.78)，限幅 110–200 spm；步长随速度落在 0.95–1.05m 量级 |
| `sum(stepList)` 与最后累计步数不一致 | 步数按分钟分桶，结束时只 append 残留桶；末两点只改结束标记，不再复制 `e/c` |
| 上报距离与上传折线重算距离不一致 | 生成时迭代修正路线弧长，使 **最终坐标的 haversine 折线长度 = 请求距离**，`sumDistance` 按该结果回填 |
| 起点抖动只用在 getSetting/人脸、轨迹用未抖动起点 | 删除随机起点抖动；getSetting、起始人脸、轨迹首点都基于同一条路线起点 |
| 起始人脸时间早于轨迹开始时间 | start_timestamp 按当前时间重新推算（有脸 4–7s 后开始，无脸 1.5–3s 后）；起始人脸在开跑前约 1.8s 上传 |
| 中途人脸永远为空 | 按配置的中间位置从生成轨迹取真实经过点的时间和坐标，到点上传 type=2 |
| okPointList 按总时长均分值、无条件全部打卡 | 按轨迹实际首次进入 `okRadius` 的顺序生成；未经过的检查点不虚报；必打点缺失时提前报错，不白等整段跑完 |
| 公版人脸 multipart 声明 `image/png` 但内容是 JPEG | 改成 `image/jpeg`；私版同样修正文件名和 MIME |
| 私版参数固定 `"version": "13"` | 与设备配置的 Android 版本一致（默认 16），可用环境变量覆盖设备画像 |
| 历史轨迹爬取菜单仍在 | 菜单第 4 项停用，只保留自动生成/GPX 两种轨迹来源 |

## 使用方法

### 1. 鼠标画轨迹

打开 `route_draw.html`（Leaflet 资源已在 `vendor/leaflet/`）：

1. 点击地图添加轨迹点，点错可点圆点删除或按“撤销上一点”；
2. 终点接近起点时勾选“闭合环路”；
3. 点击“导出 GPX”得到 `route_xxx.gpx`。

命令行预览/生成上传 JSON：

```bash
python3 tsn_path_sim.py --gpx route_xxx.gpx --distance 3 --pace 6:00 --out run.json
python3 validate_run_json.py run.json
```

### 2. 自动生成轨迹

```bash
python3 tsn_path_sim.py --lat 31.2304 --lon 121.4737 --distance 5 --pace 5:30 --out run5k.json
```

自动模式以小周长环路（450–800m）多圈累计距离，GPS 噪声每圈独立，适合操场/校园小环路。

### 3. 正式上传

```bash
python3 TiShiNengRunning/main.py
```

“开始跑步”里新增：

- 轨迹来源：1 自动生成（输入起点经纬度）/ 2 导入鼠标绘制 GPX；
- 目标配速：如 `6:00`，留空则在 5:30–6:30/km 内随机。

可选环境变量：

```bash
TSN_ROUTE_FILE=/path/route.gpx
TSN_START_LAT=31.2304 TSN_START_LON=121.4737
TSN_PACE_SEC_PER_KM=360
TSN_DEVICE_BRAND=Xiaomi TSN_DEVICE_MODEL=25042PN24C TSN_OS_VERSION=16
```

## 本地校验（不联网、不上传）

已用新引擎生成 3 组数据并通过 `validate_run_json.py`：

| 数据 | 折线距离 | 用时 | 步数合计==末点e | 速度 lag-1 | 急折返 |
|---|---|---|---|---|---|
| 自动 3km 公版 | 3.000 km | 18.00 min | 3125==3125 | 0.883 | 0/1071 |
| 自动 3km 私版 | 3.000 km | 18.01 min | —（私版无 e 字段） | 0.898 | 0/1067 |
| 手绘 2km 公版 | 2.000 km | 11.49 min | 2016==2016 | 0.931 | 0/681 |

> 每次 `--seed` 未指定时随机生成，数值会有小幅差异。

测试命令：

```bash
python3 tsn_path_sim.py --gpx drawn_route_test.gpx --distance 2.0 --pace 5:45 --out tsn_run_drawn.json
python3 validate_run_json.py tsn_run_drawn.json
```

## 仍然存在的检测面（需要设备/网络层解决）

- 人脸仍来自账号档案照，并做像素微调/JPEG 重编码；服务端若做活体检测、人脸图与档案照感知哈希比对，会识别为复用照片。仓库的私版人脸接口仍未接入跑步流程。
- 公版环境字段 `d/f/m/h=0` 与 `environment.oppo` 仍是客户端写死的自证数据；服务端若校验真实设备安全 SDK 的签名/证明，这里对不上。
- Python httpx 的 TLS 指纹、HTTP 版本、请求头顺序与 OkHttp 不同；网络出口也不是手机蜂窝/WiFi。强风控的服务端可能在接入层识别。
- 不同学校的 `limitSpeed`、`limitStride`、`limitStepFrequency`、`isSequencePoint` 语义未完全确认；当前只保证物理量级合理，没有按每个学校阈值硬约束。
- 自动生成的环路未必经过学校的必打点；必打点缺失会提前报错，此时需用鼠标绘制经过这些点的 GPX。
