# 体适能 App APK 逆向记录

本文件记录对用户提供的体适能 Android 安装包进行静态分析得到的线索，供后续完善模拟器和核对接口。

## 样本信息

- 文件：`base..apk`
- SHA-256：`2a1e7f24563deaf13fba728a199c449692023dcacf136092fcd00902f5296a76`
- 包名：`com.bxkj.student`
- versionName：`2.0.26`
- versionCode：`20260`
- minSdkVersion：21，targetSdkVersion：30
- Application 类：`com.SecShell.SecShell.AW`
- appComponentFactory：`com.SecShell.SecShell.AP`

项目已把请求里的版本号从旧的 2.0.16 / 20160 更新为 APK 中的 2.0.26 / 20260（`TiShiNengSdkBase.py`）。

真机 ADB 只读核对：已安装 APK 与附件 APK SHA-256 完全一致；手机为 OPPO Reno14（PLA110），Android 16 / API 36，系统构建 `PLA110_16.0.10.600(CN01)`，App versionName 2.0.26 / versionCode 20260。

- 安装包路径：`/data/app/~~bx4cDEp7fiuXtFuy880QEg==/com.bxkj.student-TOxTg48r-VKU9TzbiZ9G4A==/base.apk`
- splits=[base]，primaryCpuAbi=arm64-v8a，flags=[HAS_CODE ALLOW_CLEAR_USER_DATA LARGE_HEAP]，包未开启 debuggable，`run-as` 不可用
- 当前前台 Activity：`com.bxkj.student/.v2.ui.sports.v3.V3SportsHomeActivity`；日志还出现 `SelectSchoolV2Activity`、`LoginActivity`、`MainActivity` 等
- 体适能外部存储 `/sdcard/Android/data/com.bxkj.student` 目前只看到 `amap` 等缓存目录；内部数据目录 `/data/user/0/com.bxkj.student` 受系统权限保护
- 进程日志里未发现打印 HTTP 请求的调试日志（没有直接暴露接口 URL/参数）
- 应用已是 V3SportsHomeActivity 版本，结合新版本 API 路径，说明模拟器后续需要重点验证旧 `/exercise/.../2a36d143` 接口是否仍被所在学校服务器支持

## 加固与保护

- 使用 SecShell 加固：`libSecShell.so`、`libxeno_native.so`、`libtsnsecret.so`。
- 可见 `classes.dex` 的 DEX 数据区只有约 1.4MB、541 个类（主要是 AndroidX 等壳代码），文件却有约 73MB，尾部是保护壳载荷。
- androguard 可以解析壳 DEX，但真实业务类（`com.bxkj.student...`）不在可见的 class defs 里；完整反编译需要在运行环境脱壳或抓包。
- 字符串池中仍能看到业务类名、接口路径和字段名，价值很高。

## 从 APK 字符串里发现的新接口路径

新版 App 中大量使用 `app/...` 前缀的接口，旧模拟器 SDK 主要使用 `/exercise/.../2a36d143/...`：

- `app/exerciseSettingV2`
- `app/getStartTime`
- `app/addExerciseRecord`
- `app/getExerciseRecord`
- `app/getExerciseStatistics`
- `app/getExerciseDescription`
- `app/getRecordDetail`
- `app/getRecordList`
- `app/feedbackExerciseRecord`
- `app/runingFace/appRuningFace`
- `app/runingFace/isUpFaces`
- `app/runingFace/registerFaceApi`
- `app/faceCheck`
- `app/faceDetect`
- `app/faceCollect`
- `app/checkFaceResult`
- `app/syscampus/getCampusList`
- `app/field/getFieldByCampus`
- `exercise/addAiFitnessRecord`

同时能看到这些域名：

- `https://m.boxkj.com/`
- `https://tsncs.boxkj.com/`
- `https://h.boxkj.com/`
- `https://mall.boxkj.com/`

App 字符串里仍有旧的 `appSecret`（e816…）和公版 `appId`（c929…），说明部分公版加密参数可能沿用；但新接口是否使用相同加密封装，要结合运行时抓包确认。`libtsnsecret.so` 里能看到 `aesRsaEncrypt`、`aesRsaDecrypt`、AES/RSA/OpenSSL/nlohmann::json 等符号，说明新版仍使用 AES+RSA 请求封装，只是可能换了接口路径或参数包装。

### 无凭据接口探测（2026-12-16）

- `https://m.boxkj.com/app/exerciseSettingV2` → HTTP 200，`{"returnCode":601,"returnMsg":"认证失败"}`
- `https://m.boxkj.com/app/getStartTime`、`/app/runingFace/isUpFaces` → 同样返回 601，说明接口存在
- `https://m.boxkj.com/exercise/exerciseSetting/2a36d143/getSetting` → 404
- `http://a.sxstczx.com/exercise/exerciseSetting/2a36d143/getSetting` → 403（未带鉴权）
- `http://a.sxstczx.com/app/exerciseSettingV2` → 404
- `https://tsncs.boxkj.com/app/...` → 500，旧 `/exercise/...` → 404

结论：服务器上至少存在两套接口：`m.boxkj.com/app/...`（新版）和 `a.sxstczx.com/exercise/...`（旧公版云）。用户所在学校实际走哪一套，需要授权后从学校配置或抓包确认；这一步决定模拟器是否也要切换到 `/app/exerciseSettingV2`、`/app/getStartTime`、`/app/runingFace/appRuningFace` 等新路径。

## 人脸相关

- 集成了 **百度 IDL FaceSDK 4.1.5**（`Baidu-IDL-FaceSDK`、`libbdface_sdk.so`、`assets/detect.ms`、`align`、`blur`、`occlusion`、`mouth_close` 等模型）。
- 含动作活体枚举：眨眼、张嘴、抬头、点头、摇头、左右转（`BDFACE_ACTION_LIVE_*`）。
- 相关类/页面：`FaceLiveV3Activity`、`FaceCheckRepository`、`FaceDetectRepository`、`FaceCollectRepository`、`SportsHomeVM$checkSendFaceResult`。
- 运行流程还出现 `app/runingFace/isUpFaces`、`app/runingFace/registerFaceApi`，说明人脸可能分注册/检测/结果上报多个步骤。
- 本地数据库有 `face` 表，字段包括 `identify`、`type`、`facePath`、`coordinates`、`timeStamp`。

当前模拟器用的是旧的 `/exercise/exerciseRunningFace/2a36d143/face` 单图接口，PC 摄像头是实时抓拍单张照片；若服务端升级到新版动作活体，单张照片可能对不上。需要运行时抓包确认跑中三次人脸实际调用哪个接口、是否要求动作序列或本地活体结果。

## 打卡点/轨迹相关字段

在 APK 字符串和 SQLite 表结构里看到了：

- 接口：`app/exerciseSettingV2`、`app/syscampus/getCampusList`
- 字段：`userPassPointList`、`transformPointList`、`pointList`、`okPointList`、`passLatLngList`、`isSequencePoint`、`middleFaces`、`faceCheckingDistance`、`faceDetectCount`、`faceOutIndex`
- 真机用户观察：点开始先人脸识别；完成第一个打卡点后继续跑约 200 多米（随机）会触发第二次人脸，同时出现第二、第三个打卡点；点击结束时触发第三次人脸识别。
- 实测服务端 `getSetting` 的 `middleFaces` 返回的是公里数（如 `[0.526]`、`[1.079]`，且每次请求会变），不是全程比例；例如第 1.079km 处人脸，若首个打卡点在 ~0.86km，就表现成打卡后再跑 200 多米。模拟器已按公里位置触发中途人脸，结束时以 `faceType=3` 上传第三次人脸。
- 本地表 `runDb` / `sports` 包含：
  - `latLngList`、`stepList`、`passLatLngList`、`points`
  - `distance`、`gpsDistance`
  - `isFaceOut`、`faceDetectCount`、`startFace`、`midFace`、`endFace`
  - `uploadType`、`isException`、`faceCheckingDistance`、`pauseLatLng`、`uploadType`

这说明新版 App：
- 本地会记录已通过的打卡点（`passLatLngList`）和待上传队列；
- 人脸校验受距离/次数触发（`faceCheckingDistance`、`faceDetectCount`），不只是固定开始/中/结束三次；
- `userPassPointList` 可能与打卡点进度回传或校准有关。

目前模拟器已经支持运行中轮询并合并新打卡点、生成时自动补绕打卡点、并可从接口返回里保存完整的 `exerciseSetting` 到 `routes/last_exercise_setting.json`，用于核对真实字段。

## 风控/环境检测线索

- `isFromMockProvider`、`setIsFromMockProvider`、`getSetIsFromMockProviderMethod`
- `libemulator_check.so`、`libadscope_security.so`、`libdevInfo.so`、`libcommonV2DevInfo.so`
- `com.secneo...`? 未确认
- OPPO 安全环境字段（`environment.oppo`）与旧模拟器里的自证对象对应

## 账号实测补充（2026-12-16）

- 学校云地址取学校表 `lan_url`：`https://zqu.boxkj.com`；原 `setCloudUrl` 只接受含 `edu.cn` 的地址，导致请求被发到默认 `http://a.sxstczx.com`，已修复为接受任意学校域名。
- 旧 refresh token 过期时，服务器返回 `msg` 而不是抛出异常，原代码会继续用过期的 access token；已改为 refresh 失败时自动用账号密码重新登录并写回 token。
- 阳光跑（runType=1）实测设置：`totalRange=2.5`、`startQualifiedTime=10`、`endQualifiedTime=25`、`step=1500`、`limitSpeed=3.33`、`isStartFace=1`、`isEndFace=1`、`isMidwayFace=0`、`middleFaces=[0.526]/[1.079]`（每次请求随机）、`livingFace=1`。
- `middleFaces` 单位是公里；`isMidwayFace` 为 0 时也可能给出 `middleFaces`，所以是否上传中途人脸要看 `middleFaces` 列表本身。
- `campusList` 里可能有多个校区/多组打卡点，需要按 `getLoginUserInfo.campusId` 选当前校区（`getLoginUserInfo` 在服务器繁忙时会返回 503）。
- 人脸底片/档案照是从 `upms/basUserImage/listBasUserImageFace` 取得并加噪后上传；多份公开实现实测表明服务器会用账号本人底片做 1:1 比对。
- 实测服务器前置了宝塔 WAF：用 httpx `files=` 生成普通 multipart（key/param 带 `multipart/form-data` part 头）会返回 HTML `from-data请求error`。改为真机格式后成功：boundary 为 `Boundary+16位大写HEX`，key/param 两个字段不带 part Content-Type，文件字段 name=file、filename=fileIOS.jpg、Content-Type=image/jpeg。
- 使用服务器登记的本人底片加少量随机像素作为人脸图，开始人脸返回 `{"code":0,"msg":"跑步人脸识别成功！","data":true}`；配置里的 `livingFace=1` 并没有拦截这张静态底片。
- 服务器会间歇性返回 503/`网络繁忙，请稍后再试`，以及连接超时；公版请求和上传增加了重试。每次失败的开始人脸可能消耗“今日已取消跑步”次数，测试时注意额度。
- 实测运行中每 20 秒重复调用 `getSetting` 会不停返回新的随机 3 个打卡点和新的 `identify`；这不是真实 App 的“打卡点逐步出现”机制，重复轮询会把点表越积越多。`TSN_CHECKPOINT_POLL_SEC` 默认已改为 0（关闭），打卡点以开跑时那份 setting 为准，由 App 本地决定何时显示。
- 当目标距离恰为 2.5km 时，补绕算法可能来不及在终点前经过最后一个必打点（实测漏 1 个）；把目标里程放到约 2.6km 以上可覆盖全部必打点。测试用 3.0km 目标，仍在合格时长 10~25 分钟内。
- 开跑前现在会自动检查必打点：如仍漏点，会在不超出合格时长/5km 上限的前提下每次增加 0.2km 重排轨迹，最多 8 次；仍漏点才走 okPointList 补齐。

## 真机账号端到端测试（2026-12-16）

- 测试参数：肇庆学院、阳光跑、3.0km、配速 6'00"/km、起点为电子围栏中心附近、seed=2。
- 使用 `TSN_FACE_SOURCE=profile`（服务器登记的本人底片加少量随机像素）完成开始 / 中途 / 结束三次人脸，三次均返回 `code=0, msg=跑步人脸识别成功！`。该模式现已停用，当前只保留 live/cache 两种人脸来源。
- 开始时间 14:23:44，结束时间 14:41:50，用时 1080s；`addExerciseRecord` 返回成功，`getExerciseRecord` 校验通过；`sumExerciseRecord` 返回 `sunRun.succeed=1, runSportRange=3.0`。
- 测试过程中因 multipart 被 WAF 拒绝 2 次、运行中恶意轮询后主动中止 1 次，共消耗 3 次“今日已取消跑步”额度；之后成功提交。
- 结论：当前学校的公版旧接口 `/exercise/.../2a36d143/...` 仍可完成整套提交；`livingFace=1` 不阻止服务器登记底片；运行中反复请求 `getSetting` 会破坏本次点表，应关闭。

## 结论与下一步

1. 新版 App 的接口路径和旧模拟器 SDK 已有明显差异，很可能存在接口版本迁移；需要 App 实际跑一次跑步并抓包，确认学校当前使用的接口和字段。
2. 人脸不只是简单单图：APK 内含百度动作活体和多步人脸接口，若要跟新版完全一致，需要脱壳或在真机/模拟器抓取人脸请求与本地活体结果。
3. 已经根据 APK 更新请求版本号为 2.0.26 / 20260，并保留抓包/设置落盘工具，方便下一步对比。
4. 脱壳方向：手机开启 USB 调试后用 adb + Frida/BlackDex 类工具在运行时 dump 真实 dex，或使用新版 App 抓包确认实际调用的接口。
