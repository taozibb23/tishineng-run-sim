# 来源与第三方声明

## 上游参考项目

- 项目：`taozibb23/TiShiNengRunning`
- 地址：https://github.com/taozibb23/TiShiNengRunning
- 参考的基础提交：[`6cc8abc503880821ecdc724d05e6efcec787d5f4`](https://github.com/taozibb23/TiShiNengRunning/tree/6cc8abc503880821ecdc724d05e6efcec787d5f4)
- 许可证：GNU General Public License v3.0（见根目录 `LICENSE`）

本项目从上游学习中沿用的部分：

- 体适能 App 的菜单流程、账号与学校数据管理、SQLite 数据模型；
- 公版 SDK 的 OAuth 登录、字段加密/签名、跑步记录与人脸上传流程；
- 私版 SDK 的接口封装与设备参数结构；
- 原 `tsnRunServer.py` 的跑步任务编排方式（作为改造基础）。

## 本项目的主要改动

- 新增 `TiShiNengRunning/realistic_track.py` 真实感轨迹引擎；
- 新增 `tsn_path_sim.py`、`validate_run_json.py`、`route_draw.html`；
- 跑步路线来源由历史记录改为“自动生成 / 鼠标绘制 GPX”；
- 修复步数、距离、起点坐标、时间线、检查点、中途人脸、MIME、设备版本等一致性问题；
- 详细说明见 `RUN_TRACK_README.md`。

## 第三方组件

- **Leaflet 1.9.4** — BSD-2-Clause License
  - 主页：https://leafletjs.com/
  - 本地副本：`vendor/leaflet/`
  - 许可证：`vendor/leaflet/LICENSE`

## 许可

本项目基于上游 GPL-3.0 代码修改，整体按 GPL-3.0 发布，见根目录 `LICENSE`。
