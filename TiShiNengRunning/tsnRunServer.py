import asyncio
import datetime
import enum
import io
import json
import os
import random
import time
from pathlib import Path

import httpx
from PIL import Image
from loguru import logger
from sqlalchemy import select, func

from env_loader import load_env
load_env()

from TiShiNengError import TiShiNengError
from realistic_track import (DensePath, build_ok_points_for_upload, compute_ok_points, generate_auto_route, generate_run, load_route_file, build_natural_pace_schedule, haversine)
from live_face import LiveFaceCapture
from face_cache import FaceCache, FaceCacheError
from checkpoint_utils import extract_setting_points, normalize_checkpoints
from database import get_db
from models import TsnAccount_Model, RunPath
from services.tsnAccount.tsnAccountDao import getTsnAccountByid
from tsnClient import getTsnClientById


class TsnRunType(enum.Enum):
    morningRun = 1
    sumRun = 2
    freedom = 3


def seconds_to_time_format(total_seconds):
    # 计算小时、分钟和秒
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60

    # 使用字符串格式化将它们组合成 "00:05:24" 的格式
    time_formatted = '{:02d}:{:02d}:{:02d}'.format(hours, minutes, seconds)

    return time_formatted


class TsnRunServer:
    def __init__(self, accountId: int, runKiloMeter: float, logRunType: TsnRunType,
                 routeFile=None, startLat=None, startLon=None, paceSecPerKm=None, seed=None,
                 liveDraw=False):
        self.accountId = accountId
        self.runKiloMeter = runKiloMeter
        self.logRunType = logRunType
        self.routeFile = routeFile
        self.liveDraw = bool(liveDraw)
        self.live_target_m = None
        self.live_waiting = False
        self.live_route_total = 0.0
        self.live_visible_checkpoints = None
        self.live_checkpoint_total = 0
        self.configStartLat = None if startLat is None else float(startLat)
        self.configStartLon = None if startLon is None else float(startLon)
        self.paceSecPerKm = None if paceSecPerKm is None else float(paceSecPerKm)
        self.seed = seed
        self._route = None
        self._routeClosed = False
        self._auto_center = None
        self.middleFacePoints = []
        self.face_status_field = 0
        self._live_face = None

        self.accountModel: TsnAccount_Model | None = None
        self.tsnClient = None
        self.identify = None
        self.start_timestamp = None
        self.exerciseSetting = None
        self.geofence = None
        self.endStride = None
        self.limitSpeed = None
        self.endLimitStepFrequency = None
        self.pointList = None
        self.isMongoPath = True
        self.isPublic = False
        self.isFaceStatus = 1
        self.planUseTime = None

        self.needRunKm = None

        self.isStartFace = 0
        self.isEndFace = 0
        self.isMidwayFace = 0
        self.middleFaces = []
        self.startLongitude = 0
        self.startLatitude = 0

    @classmethod
    def publicRunTypeConvert(cls, runType: TsnRunType):
        # logger.info(f'publicRunTypeConvert:{runType}')
        if runType == TsnRunType.morningRun:
            return 2
        elif runType == TsnRunType.sumRun:
            return 1
        elif runType == TsnRunType.freedom:
            return 0
        else:
            raise ValueError('runType error')

    @staticmethod
    def _randomize_coordinates(longitude, latitude):
        random_longitude = random.uniform(longitude - 0.0005, longitude + 0.0005)
        random_latitude = random.uniform(latitude - 0.0005, latitude + 0.0005)
        return random_longitude, random_latitude

    @staticmethod
    def add_random_pixels_to_image(image_bytes: bytes, num_pixels: int = None) -> bytes:
        """只在四角极小区域做像素微调，改变文件哈希，不碰中央人脸区域。

        默认 2~4 个像素，每个点只改一个通道 ±1；JPEG 重新编码质量 95。
        """
        if not image_bytes:
            return image_bytes

        try:
            # 默认只改 2~4 个边缘像素
            if num_pixels is None:
                num_pixels = random.randint(2, 4)

            # 从字节数据加载图片
            image = Image.open(io.BytesIO(image_bytes))

            # 转换为RGB模式（如果是RGBA或其他模式）
            if image.mode != 'RGB':
                image = image.convert('RGB')

            # 获取图片尺寸
            width, height = image.size

            # 加载像素数据
            pixels = image.load()

            # 四角外缘 4% 的角块；避开人脸所在的中央区域。
            band_x = max(1, min(width, int(width * 0.04) or 1))
            band_y = max(1, min(height, int(height * 0.04) or 1))
            for _ in range(num_pixels):
                corner = random.randrange(4)
                left = corner in (0, 2)
                top = corner in (0, 1)
                x0 = 0 if left else max(0, width - band_x)
                y0 = 0 if top else max(0, height - band_y)
                x = random.randrange(x0, min(width, x0 + band_x))
                y = random.randrange(y0, min(height, y0 + band_y))

                new_pixel = list(pixels[x, y])
                channel = random.randrange(3)
                delta = random.choice((-1, 1))
                new_pixel[channel] = max(0, min(255, new_pixel[channel] + delta))
                pixels[x, y] = tuple(new_pixel)

            # 保存修改后的图片到字节流
            output = io.BytesIO()
            # 使用较高质量保存，减少失真
            image.save(output, format='JPEG', quality=95)
            modified_bytes = output.getvalue()

            logger.debug(
                f"图片边缘微调完成: {num_pixels} 个角落像素，原始大小: {len(image_bytes)} bytes, 修改后: {len(modified_bytes)} bytes")

            return modified_bytes

        except Exception as e:
            logger.error(f"修改图片失败: {e}, 返回原始图片")
            return image_bytes

    async def getFaceImage(self):
        """
        获取人脸图片
        优先从本地文件夹读取，如果没有则调用API获取并下载保存
        返回: 人脸图片字节数据
        抛出: TiShiNengError - 当无法获取人脸图片时
        """
        # 创建人脸图片存储目录 (使用 school_id/user_id 避免冲突)
        face_dir = Path("face_images") / str(self.accountModel.school_id) / str(self.accountModel.user_id)
        face_dir.mkdir(parents=True, exist_ok=True)

        # 检查文件夹中是否已有人脸图片
        existing_images = list(face_dir.glob("*.jpg")) + list(face_dir.glob("*.png"))

        if existing_images:
            # 随机选择一张已有的图片
            selected_image = random.choice(existing_images)
            logger.info(f"使用本地人脸图片: {selected_image}")
            with open(selected_image, 'rb') as f:
                return f.read()

        # 本地没有图片，调用API获取
        logger.info("本地没有人脸图片，从服务器获取...")

        face_list_resp = await self.tsnClient.listBasUserImageFace()
        logger.info(f"API返回数据: {face_list_resp}")

        if not face_list_resp:
            raise TiShiNengError("获取人脸列表失败，请检查网络连接或账号状态", 20001)

        face_data = face_list_resp
        if not face_data or len(face_data) == 0:
            raise TiShiNengError("该账号没有人脸图片记录，请先在APP中上传人脸照片", 20002)

        # 下载并保存所有人脸图片
        download_count = 0
        async with httpx.AsyncClient() as client:
            for idx, face_item in enumerate(face_data):
                image_url = face_item.get('imageRouteUrl')
                if not image_url:
                    continue

                try:
                    logger.info(f"下载人脸图片 {idx + 1}/{len(face_data)}: {image_url}")
                    resp = await client.get(image_url, timeout=30.0)

                    if resp.status_code == 200:
                        # 保存图片
                        image_id = face_item.get('id', f'face_{idx}')
                        # 从URL中提取文件扩展名
                        ext = '.jpg'
                        if '.' in image_url:
                            ext = '.' + image_url.rsplit('.', 1)[-1].split('?')[0]

                        file_path = face_dir / f"{image_id}{ext}"
                        with open(file_path, 'wb') as f:
                            f.write(resp.content)
                        logger.info(f"人脸图片已保存: {file_path}")
                        download_count += 1
                    else:
                        logger.warning(f"下载失败，状态码: {resp.status_code}")

                except Exception as e:
                    logger.error(f"下载人脸图片失败: {e}")
                    continue

        # 再次检查是否有下载成功的图片
        existing_images = list(face_dir.glob("*.jpg")) + list(face_dir.glob("*.png"))
        if existing_images:
            selected_image = random.choice(existing_images)
            logger.info(f"使用刚下载的人脸图片: {selected_image} (共下载 {download_count} 张)")
            with open(selected_image, 'rb') as f:
                return f.read()
        else:
            raise TiShiNengError(f"人脸图片下载失败，尝试下载 {len(face_data)} 张但都失败了，请检查网络连接", 20003)

    async def uploadFace(self, coordinates, sleep=0, faceType=1):
        """
        上传人脸识别
        faceType: 1-开始 2-中间 3-结束

        live 使用本次运行期间摄像头抓拍；cache 使用 face_cache 中本趟抽中的
        01/02/03 照片。账号底片加噪模式已停用。
        """
        if not self.isPublic:
            return

        if self._live_face is not None:
            # 中途人脸提前约 20 秒请求拍照，给用户打开相机的时间
            if faceType == 2 and sleep > 25:
                await asyncio.sleep(sleep - 20)
                sleep = 20
            due = time.time() + max(0.0, sleep)
            req_id = self._live_face.request_face(faceType, int(due * 1000))
            timeout = float(os.environ.get('TSN_FACE_TIMEOUT', '180'))
            try:
                face_path = await asyncio.get_running_loop().run_in_executor(
                    None, self._live_face.wait_for_capture, req_id, timeout)
            except TimeoutError:
                raise TiShiNengError('等待摄像头人脸抓拍超时，请确认抓拍页面已打开并拍照', 200000)
            remaining = due - time.time()
            if remaining > 0:
                await asyncio.sleep(remaining)
            with open(face_path, 'rb') as f:
                modified_image = f.read()
        else:
            if sleep > 0:
                await asyncio.sleep(sleep)
            if getattr(self, 'faceSource', os.environ.get('TSN_FACE_SOURCE', 'live').lower()) == 'cache':
                cached_set = getattr(self, '_face_cache_set', None)
                if cached_set is None:
                    raise TiShiNengError('人脸缓存未选中照片组，请确认 TSN_FACE_SOURCE=cache 且照片结构完整', 200000)
                original_image = cached_set.read_image(faceType)
                logger.info(f'人脸上传使用缓存照片：{cached_set.name}/{int(faceType):02d}')
            else:
                raise TiShiNengError('当前只支持 live 或 cache 人脸来源', 200000)
            modified_image = self.add_random_pixels_to_image(original_image)

        try:
            await self.tsnClient.exerciseRunningFace(modified_image, coordinates, self.identify,
                                                     self.publicRunTypeConvert(self.logRunType), faceType)
        except TiShiNengError as e:
            # 中途人脸在长跑中可能碰到 access token 过期；刷新一次登录态后重试。
            # 如果是本趟 identify 被新的 getSetting 顶掉，这里仍会失败（已由地图服务端的活动跑步锁阻止）。
            if getattr(e, 'code', None) != 401:
                raise
            logger.warning('人脸接口返回 401，刷新登录 token 后重试一次')
            async for newDb in get_db():
                self.tsnClient = await getTsnClientById(self.accountId, newDb)
                break
            await self.tsnClient.exerciseRunningFace(modified_image, coordinates, self.identify,
                                                     self.publicRunTypeConvert(self.logRunType), faceType)

    @staticmethod
    def _normalized_to_raw(points):
        out = []
        for p in points or []:
            raw = {
                "latitude": p["lat"],
                "longitude": p["lon"],
                "id": p.get("id"),
                "content": p.get("content", ""),
            }
            if p.get("sort") is not None:
                raw["sort"] = p["sort"]
            if p.get("okRadius") is not None:
                raw["okRadius"] = p["okRadius"]
            if p.get("isMustPoint") is not None:
                raw["isMustPoint"] = p["isMustPoint"]
            out.append(raw)
        return out

    def _merge_raw_points(self, incoming_raw):
        def key(p):
            pid = p.get("id")
            if pid not in (None, ""):
                return ("id", str(pid))
            try:
                return ("ll", round(float(p.get("latitude")), 7), round(float(p.get("longitude")), 7))
            except (TypeError, ValueError):
                return ("raw", str(p))

        merged = []
        index = {}
        for p in list(self.pointList or []) + list(incoming_raw or []):
            if not isinstance(p, dict):
                continue
            k = key(p)
            if k in index:
                merged[index[k]] = p
            else:
                index[k] = len(merged)
                merged.append(p)
        self.pointList = merged

    def _save_exercise_setting_debug(self):
        try:
            path = Path(__file__).resolve().parent.parent / "routes" / "last_exercise_setting.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.exerciseSetting, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        except Exception as e:
            logger.warning(f"保存 exerciseSetting 失败: {e}")

    def _write_live_points(self):
        try:
            data = {
                "timestamp": int(time.time() * 1000),
                "account_id": int(self.accountId),
                "run_type": int(self.logRunType.value),
                "points": normalize_checkpoints(self.pointList or []),
            }
            path = Path(__file__).resolve().parent.parent / "routes" / "live_checkpoints.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name("live_checkpoints.json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(str(tmp), str(path))
        except Exception as e:
            logger.warning(f"写入实时打卡点文件失败: {e}")

    def _write_live_run(self, geo, status="running"):
        try:
            if not geo:
                return
            track = []
            for p in geo:
                lat, lon = self._point_latlon(p, self.isPublic)
                ts = p['t'] if self.isPublic else p['time']
                track.append({'lat': lat, 'lon': lon, 't': int(ts)})
            all_points = self.pointList or []
            visible_count = getattr(self, 'live_visible_checkpoints', None)
            if visible_count is None:
                shown_points = all_points
            else:
                shown_points = all_points[:max(0, min(len(all_points), int(visible_count)))]
            data = {
                'timestamp': int(time.time() * 1000),
                'account_id': int(self.accountId),
                'run_type': int(self.logRunType.value),
                'status': status,
                'start': track[0]['t'],
                'end': track[-1]['t'],
                'track': track,
                'checkpoints': normalize_checkpoints(shown_points),
                'checkpoint_total': len(all_points),
                'checkpoint_visible': len(shown_points),
                'checkpoint_done': int(getattr(self, 'live_checkpoint_done', 0)),
                'middle_faces': getattr(self, 'middleFacePoints', []),
                'target_m': getattr(self, 'live_target_m', None),
                'waiting': bool(getattr(self, 'live_waiting', False)),
                'route_length_m': getattr(self, 'live_route_total', None),
                'checkpoint_reveal_at_m': getattr(self, 'live_reveal_at_m', None),
            }
            path = Path(__file__).resolve().parent.parent / 'routes' / 'live_run.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name('live_run.json.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            os.replace(str(tmp), str(path))
        except Exception as e:
            logger.warning(f'写入实时跑步文件失败: {e}')

    async def _fetch_latest_points(self):
        try:
            if self.isPublic:
                setting = await self.tsnClient.getExerciseSetting(
                    self.publicRunTypeConvert(self.logRunType),
                    float(self.startLongitude), float(self.startLatitude))
            else:
                setting = await self.tsnClient.getSportSetting(int(self.logRunType.value))
        except Exception as e:
            logger.warning(f"刷新打卡点请求失败: {e}")
            return
        campus_id = None
        if isinstance(setting, dict) and isinstance(setting.get("campusList"), list) and setting.get("campusList"):
            try:
                user_info = await self.tsnClient.getLoginUserInfo()
                campus_id = user_info.get("campusId")
            except Exception as e:
                logger.warning(f"刷新打卡点读取校区失败: {e}")
        pts, _ = extract_setting_points(setting, campus_id)
        if pts:
            before = len(self.pointList or [])
            self._merge_raw_points(self._normalized_to_raw(pts))
            self._write_live_points()
            added = max(0, len(self.pointList) - before)
            if added:
                logger.warning(f"运行中刷新到 {added} 个新打卡点，已写入实时打卡点文件")

    async def _poll_points(self, interval):
        while True:
            await asyncio.sleep(interval)
            await self._fetch_latest_points()

    def _strict_drawn_route(self):
        # 默认开启平滑；只有显式设为 1 才严格沿手绘折线。
        if os.environ.get('TSN_STRICT_DRAWN_ROUTE', '0').lower() in ('0', 'false', 'no', 'off'):
            return False
        return bool(self.routeFile or os.environ.get('TSN_ROUTE_FILE'))

    @staticmethod
    def _finish_ready(cp_hit, distance_m, target_m):
        """必须全部打卡点完成，且距离至少达到本趟目标和学校 2.5km 下限。"""
        all_done = all(cp_hit) if cp_hit else True
        return all_done and float(distance_m) >= max(float(target_m), 2500.0)

    def _route_geometry_params(self):
        """返回 (smooth_iters, simplify_tol)。严格模式关平滑；默认平滑但不做 RDP 简化。

        实时画线的路线会持续追加点，简化（RDP）会让总长度在追加时缩短并导致
        路线更新被丢弃；Chaikin 平滑本身只改折角，适合逐点增长的实时路线。
        """
        if self._strict_drawn_route():
            return 0, 0.0
        return 3, 0.0

    def _load_prepared_setting(self):
        """复用地图预览时保存的 exerciseSetting，保证预览打卡点就是本趟打卡点。"""
        try:
            if not self.routeFile:
                return None
            path = Path(__file__).resolve().parent.parent / 'routes' / 'prepared_setting.json'
            if not path.exists():
                return None
            data = json.loads(path.read_text(encoding='utf-8'))
            if int(data.get('account_id', -1)) != int(self.accountId):
                return None
            if int(data.get('run_type', -1)) != int(self.logRunType.value):
                return None
            if bool(data.get('public', True)) != bool(self.isPublic):
                return None
            max_age = float(os.environ.get('TSN_PREPARED_SETTING_MAX_AGE', '1800'))
            age = time.time() - float(data.get('timestamp', 0)) / 1000.0
            if age < 0 or age > max_age:
                logger.warning(f'地图预览的 exerciseSetting 已过期({age:.0f}s)，本次重新获取')
                return None
            setting = data.get('setting')
            if isinstance(setting, dict) and setting.get('identify'):
                logger.info('使用地图预览保存的 exerciseSetting（打卡点与本趟一致）')
                return setting
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as e:
            logger.warning(f'读取地图预览 exerciseSetting 失败: {e}')
        return None

    def _resolve_route_source(self):
        """读取用户点选/自动生成路线；不使用历史运动记录。返回 (lat, lon)。"""
        route_path = self.routeFile or os.environ.get('TSN_ROUTE_FILE')
        if route_path:
            route, closed = load_route_file(route_path)
            self._route, self._routeClosed = route, closed
            strict = self._strict_drawn_route()
            dense = DensePath(route, closed, simplify_tol=0.0 if strict else 1.8,
                              smooth_iters=0 if strict else 3)
            lon0, lat0 = dense.to_lonlat(*dense.position(0.0)[0])
            return float(lat0), float(lon0)
        lat = self.configStartLat
        lon = self.configStartLon
        if lat is None and os.environ.get('TSN_START_LAT'):
            lat = float(os.environ['TSN_START_LAT'])
        if lon is None and os.environ.get('TSN_START_LON'):
            lon = float(os.environ['TSN_START_LON'])
        if lat is None or lon is None:
            raise TiShiNengError('未配置轨迹来源：请在主菜单选择自动生成/GPX，或设置 TSN_ROUTE_FILE / TSN_START_LAT / TSN_START_LON', 200000)
        self._auto_center = (float(lat), float(lon))
        self._route, self._routeClosed = generate_auto_route(
            float(lat), float(lon), max(1.0, float(self.runKiloMeter)) * 1000, seed=self.seed)
        dense = DensePath(self._route, self._routeClosed)
        lon0, lat0 = dense.to_lonlat(*dense.position(0.0)[0])
        return float(lat0), float(lon0)

    @staticmethod
    def _point_latlon(point, is_public=None):
        if is_public is None:
            is_public = 'a' in point and 'o' in point
        if is_public:
            return float(point['a']), float(point['o'])
        return float(point['latitude']), float(point['longitude'])

    def _build_middle_face_points(self, geo, sum_distance):
        """中途人脸按服务端 middleFaces 返回的公里位置触发（如 1.079 表示 1.079km 处）。"""
        if not self.middleFaces or not geo:
            return []
        cum = []
        total = 0.0
        for p in geo:
            total += float(p.get('distance', 0.0))
            cum.append(total)
        if total <= 0:
            total = float(sum_distance)
        unit = os.environ.get('TSN_MIDFACE_UNIT', 'km').lower()
        out = []
        for item in self.middleFaces:
            if isinstance(item, dict):
                if all(k in item for k in ('timestamp', 'latitude', 'longitude')):
                    out.append({'timestamp': int(item['timestamp']),
                                'latitude': float(item['latitude']),
                                'longitude': float(item['longitude'])})
                continue
            try:
                val = float(item)
            except (TypeError, ValueError):
                continue
            if unit in ('ratio', 'fraction'):
                target = val * total
            else:
                target = val * 1000.0
            target = max(0.0, min(total, target))
            idx = len(geo) - 1
            for i, c in enumerate(cum):
                if c >= target:
                    idx = i
                    break
            p = geo[idx]
            lat, lon = self._point_latlon(p, self.isPublic)
            ts = p['t'] if self.isPublic else p['time']
            out.append({'timestamp': int(ts), 'latitude': lat, 'longitude': lon})
        dedup = []
        seen = set()
        for it in out:
            if it['timestamp'] not in seen:
                dedup.append(it)
                seen.add(it['timestamp'])
        return dedup

    async def queryPath(self):
        resultStmt = select(RunPath).where(
            RunPath.school_code == self.tsnClient.schoolCode,
        ).order_by(
            func.abs(RunPath.sport_range - self.runKiloMeter)
        ).limit(10)
        async for newDb in get_db():
            result = await newDb.execute(resultStmt)
            runPathList = result.scalars().all()
            if len(runPathList) == 0:
                raise TiShiNengError('没有可用的跑步路线', 200000)
            runPath = random.choice(runPathList)
            result = {
                'runLinePath': json.loads(runPath.run_line_path)
            }
            runLinePath = result['runLinePath']

            return runLinePath
        return None

    def getOkPointList(self, startTime, endTime):
        okPointList = []
        timeStep = (endTime - startTime) // (len(self.pointList) + 4)
        timeStamp = startTime + timeStep
        for i in self.pointList:
            dt_object = datetime.datetime.fromtimestamp(timeStamp / 1000)
            formatted_string = dt_object.strftime('%Y-%m-%d %H:%M:%S')
            tmp = {
                'latitude': float(i['latitude']),
                'content': i['content'],
                'id': i['id'],
                'time': formatted_string,
                'longitude': float(i['longitude'])
            }
            if 'sort' in i:
                tmp['sort'] = i['sort']
            okPointList.append(tmp)
            timeStamp += timeStep
        return okPointList

    async def uploadRunPath(self, path, stepNumbers, sumDistance):
        sportRange = str(round(sumDistance / 1000, 2))
        gpsDistance = sportRange
        if self.isPublic:
            endTime = path[-1]['t']
        else:
            endTime = path[-1]['time']
        endTime += random.randint(100, 200)
        endTimeStr = datetime.datetime.fromtimestamp(endTime / 1000).strftime('%Y-%m-%d %H:%M:%S')
        logger.info(f"跑步中，预计结束时间：{endTimeStr}")
        usedTime = (endTime - int(self.start_timestamp)) // 1000
        distanceKm = sumDistance / 1000
        paceTime = usedTime / distanceKm
        paceMinute = int(paceTime // 60)
        paceSecond = int(paceTime % 60)
        pace = f"{paceMinute}'{paceSecond}\""
        logger.info(f'配速：{pace}')
        logger.info(f'usedTime:{usedTime}')
        sleepTime = int(endTime) / 1000 - time.time()
        taskList = []
        logger.info(f'等待{sleepTime}秒')
        taskList.append(asyncio.sleep(sleepTime))
        middleFacePoints = getattr(self, 'middleFacePoints', [])
        logger.info(middleFacePoints)
        for middleFaceItem in middleFacePoints:
            if sleepTime > 0:
                middleUsedTime = int(middleFaceItem['timestamp']) / 1000 - time.time()
                if middleUsedTime < 0:
                    middleUsedTime = 0
            else:
                middleUsedTime = 0
            latitude = middleFaceItem['latitude']
            longitude = middleFaceItem['longitude']
            coordinates = f"{latitude},{longitude}"
            taskList.append(self.uploadFace(coordinates=coordinates, sleep=middleUsedTime, faceType=2))
        try:
            # 真实 App 的打卡点来自本次 exerciseSetting；运行中重复调用 getSetting 会得到新的随机点表
            poll_interval = float(os.environ.get('TSN_CHECKPOINT_POLL_SEC', '0'))
        except ValueError:
            poll_interval = 0.0
        poll_task = None
        if poll_interval > 0:
            poll_task = asyncio.create_task(self._poll_points(poll_interval))
        try:
            await asyncio.gather(*taskList)
            if poll_interval > 0:
                await self._fetch_latest_points()
        finally:
            if poll_task is not None:
                poll_task.cancel()
                try:
                    await poll_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass
        bypass_check = os.environ.get('TSN_BYPASS_CHECKPOINTS', '1').lower() not in ('0', 'false', 'no', 'off')
        okPointList = build_ok_points_for_upload(path, self.pointList, self.isPublic, bypass=bypass_check)
        avgSpeed = round(sumDistance / usedTime * 3.6, 2)
        if self.isEndFace == 1:
            logger.info('结束跑人脸识别')
            lastPoint = path[-1]
            if self.isPublic:
                lat = lastPoint['a']
                lng = lastPoint['o']
            else:
                lat = lastPoint['latitude']
                lng = lastPoint['longitude']
            coordinates = f"{lat},{lng}"
            await self.uploadFace(coordinates=coordinates, sleep=0, faceType=3)
        pointList = self.pointList.copy()
        for point in pointList:
            if 'isMustPoint' in point:
                point['isMustPoint'] = float(point['isMustPoint'])
            if 'okRadius' in point:
                point['okRadius'] = float(point['okRadius'])
        logger.info('上传跑步数据')
        for item in path:
            item.pop('distance', None)
        if self.isPublic:
            total_steps = sum(int(n) for n in stepNumbers)
            setting = self.exerciseSetting or {}
            try:
                start_qualified = int(setting.get('startQualifiedTime', 0)) * 60
                end_qualified = int(setting.get('endQualifiedTime', -1)) * 60
                min_range = float(setting.get('totalRange', 0)) * 1000.0
                min_steps = int(setting.get('step', 0))
                is_valid = int(usedTime >= start_qualified and (end_qualified < 0 or usedTime <= end_qualified)
                               and sumDistance >= min_range and total_steps >= min_steps)
            except (TypeError, ValueError):
                is_valid = None
            stopResp, exerciseRecordId = await self.tsnClient.addExerciseRecord(
                sportType=self.publicRunTypeConvert(self.logRunType),
                startTime=self.start_timestamp,
                endTime=endTime,
                sportTime=usedTime,
                sportRange=sportRange,
                speed=pace,
                avgSpeed=str(avgSpeed),
                gitudeLatitude=json.dumps(path),
                stepNumbers=json.dumps(stepNumbers),
                isSequencePoint=getattr(self, 'isSequencePoint', '0'),
                pointList=json.dumps(pointList, ensure_ascii=False),
                okPointList=json.dumps(okPointList, ensure_ascii=False),
                isFaceStatus=self.face_status_field,
                uploadType=0,
                identify=self.identify,
                geofence=json.dumps(self.geofence),
                limitSpeed=self.limitSpeed,
                limitStride=self.endStride,
                limitStepFrequency=self.endLimitStepFrequency,
                gpsDistance=gpsDistance,
                isValid=is_valid
            )
            await self.tsnClient.sumExerciseRecord()
            logger.info(stopResp)
            logger.info(exerciseRecordId)
            if exerciseRecordId is not None:
                exerciseRecordResp = await self.tsnClient.getExerciseRecord(exerciseRecordId)
                sportStatus = exerciseRecordResp['sportStatus']
                remark = exerciseRecordResp['remark']
                logger.info(remark)
                if str(sportStatus) != '1':
                    raise TiShiNengError(remark, 200000)
                await self.tsnClient.getFeedbackBalance()
                await self.tsnClient.sumExerciseRecord()
                await self.tsnClient.statisticsExerciseRecord()
        else:
            formatSportTime = seconds_to_time_format(usedTime)
            stopResp = await self.tsnClient.appAddSportRecord(
                runType=self.logRunType.value,
                startTime=self.start_timestamp,
                endTime=endTime,
                gitudeLatitude=json.dumps(path),
                identify=self.identify,
                formatSportTime=formatSportTime,
                formatSportRange=sportRange,
                avgspeed=str(avgSpeed),
                speed=pace,
                okPointList=json.dumps(okPointList),
                stepNumbers=json.dumps(stepNumbers),
                isFaceStatus=self.face_status_field,
                points=json.dumps(self.pointList),
                uploadType=0,
            )
            logger.info(stopResp)
            sportRecord = await self.tsnClient.sumSportRecord()
            await asyncio.sleep(5)
            appSportRecordList = await self.tsnClient.appSportRecordList()
            appSportRecordListData = appSportRecordList['data'][0]
            if appSportRecordListData['sportStatus'] != 1:
                raise TiShiNengError(appSportRecordListData['remark'], 200000)
            logger.info("跑步数据上传完成")

    async def startRun(self):
        async for newDb in get_db():
            self.accountModel = await getTsnAccountByid(self.accountId, newDb)
            self.tsnClient = await getTsnClientById(self.accountModel.id, newDb)

        self.isPublic = self.tsnClient.isPublic()
        canRunTypeList = []
        if self.isPublic:
            initSumRunResp = await self.tsnClient.sumExerciseRecord()

            if initSumRunResp['morningRun']['isShow'] == '1':
                canRunTypeList.append(TsnRunType.morningRun)
            if initSumRunResp['sunRun']['isShow'] == '1':
                canRunTypeList.append(TsnRunType.sumRun)
            if initSumRunResp['freedomRun']['isShow'] == '1':
                canRunTypeList.append(TsnRunType.freedom)
        else:
            initSettingResp = await self.tsnClient.sportRecordSetting()
            freedom = initSettingResp['freedom']
            sunRun = initSettingResp['sunRun']
            morningRun = initSettingResp['morningRun']
            if freedom == 0:
                canRunTypeList.append(TsnRunType.freedom)
            if sunRun == 0:
                canRunTypeList.append(TsnRunType.sumRun)
            if morningRun == 0:
                canRunTypeList.append(TsnRunType.morningRun)
        if len(canRunTypeList) == 0:
            raise TiShiNengError('没有可用的跑步类型', 200000)
        logger.info(f"可用跑步类型：{canRunTypeList}")
        if self.logRunType not in canRunTypeList:
            raise TiShiNengError('当前跑步类型不可用', 200000)

        start_lat, start_lon = self._resolve_route_source()
        startPoint = (start_lon, start_lat)
        logger.info(f"起点信息：{startPoint}")

        if self.isPublic:
            longitude, latitude = startPoint[0], startPoint[1]
            self.startLongitude = longitude
            self.startLatitude = latitude
            prepared = self._load_prepared_setting()
            if prepared is not None:
                self.exerciseSetting = prepared
            else:
                if self.routeFile:
                    logger.warning('没有可用的地图预览打卡点缓存，本次重新获取 exerciseSetting；地图上的旧点可能与本趟不同')
                self.exerciseSetting = await self.tsnClient.getExerciseSetting(
                    self.publicRunTypeConvert(self.logRunType), longitude, latitude)
            logger.info(f"school{self.tsnClient.schoolId} setting Info:{self.exerciseSetting}")
            await self.tsnClient.getExerciseExplanation()
        else:
            prepared = self._load_prepared_setting()
            if prepared is not None:
                self.exerciseSetting = prepared
            else:
                self.exerciseSetting = await self.tsnClient.getSportSetting(self.logRunType.value)

        self._save_exercise_setting_debug()
        self.identify = self.exerciseSetting.get('identify', self.identify)
        self.isSequencePoint = str(self.exerciseSetting.get('isSequencePoint', '0'))
        self.isStartFace = int(self.exerciseSetting.get('isStartFace', 0))
        self.isEndFace = int(self.exerciseSetting.get('isEndFace', 0))
        self.middleFaces = list(self.exerciseSetting.get('middleFaces', []) or [])
        self.isMidwayFace = int(self.exerciseSetting.get('isMidwayFace', 0))
        if len(self.middleFaces) == 0 and self.isMidwayFace == 1:
            self.middleFaces.append(random.uniform(0.5, 1.2))
        face_required = bool(self.middleFaces or self.isStartFace == 1 or self.isEndFace == 1 or self.isMidwayFace == 1)
        self.face_status_field = 1 if self.isPublic else 0
        face_source = os.environ.get('TSN_FACE_SOURCE', 'live').lower()
        if face_source in ('camera', 'webcam'):
            face_source = 'live'
        elif face_source in ('files', 'folder', 'folders'):
            face_source = 'cache'
        if face_source not in ('live', 'cache'):
            raise TiShiNengError('TSN_FACE_SOURCE 只支持 live 或 cache；账号底片加噪模式已停用', 200000)
        self.faceSource = face_source
        self._face_cache = None
        self._face_cache_set = None
        if self.isPublic and face_required and face_source == 'cache':
            try:
                self._face_cache = FaceCache()
                self._face_cache_set = self._face_cache.choose(self.accountId)
                logger.info(f'人脸缓存：本趟使用照片组 {self._face_cache_set.name} ({self._face_cache_set.directory})')
            except FaceCacheError as e:
                raise TiShiNengError(str(e), 200000) from e
        use_live_face = bool(self.isPublic and face_required and face_source == 'live')
        self.geofence = self.exerciseSetting['geofence']
        self.pointList = self.exerciseSetting.get('list', [])
        if self.pointList == "":
            self.pointList = []
        if "campusList" in self.exerciseSetting:
            campusList = self.exerciseSetting['campusList']
            campusIdPointDict = {}
            for campus in campusList:
                campusIdPointDict[campus['id']] = campus['point']
            userInfo = await self.tsnClient.getLoginUserInfo()
            campusId = userInfo['campusId']
            if campusId in campusIdPointDict:
                self.pointList = campusIdPointDict[campusId]
            else:
                campus_key = sorted(campusIdPointDict.keys(), key=str)[0]
                self.pointList = campusIdPointDict[campus_key]

        logger.info(f'pointList:{self.pointList}')
        self.needRunKm = self.exerciseSetting['totalRange']
        if self.runKiloMeter < self.needRunKm:
            self.runKiloMeter = self.needRunKm + random.uniform(0.1, 0.2)

        if self._route is None:
            self._route, self._routeClosed = generate_auto_route(
                self._auto_center[0], self._auto_center[1], self.runKiloMeter * 1000, seed=self.seed)
        bypass_check = os.environ.get('TSN_BYPASS_CHECKPOINTS', '1').lower() not in ('0', 'false', 'no', 'off')
        force_route = os.environ.get('TSN_FORCE_CHECKPOINT_ROUTE', '0').lower() not in ('0', 'false', 'no', 'off')
        self._write_live_points()
        logger.info(self.exerciseSetting)

        if use_live_face:
            self._live_face = LiveFaceCapture(
                out_dir=os.environ.get('TSN_LIVE_FACE_DIR', 'live_faces'),
                port=int(os.environ.get('TSN_LIVE_FACE_PORT', '8765')))
            self._live_face.start()

        if self.identify is None:
            raise TiShiNengError('exerciseSetting 缺少 identify', 200000)
        base_start = None
        start_face_live_done = False
        if self.start_timestamp is None:
            if self.isPublic:
                startTimeResp = await self.tsnClient.getExerciseStartTime(self.identify)
            else:
                startTimeResp = await self.tsnClient.getRunningStartTime(self.identify)
            base_start = int(startTimeResp['startTime'])
            if not (use_live_face and self.isStartFace == 1):
                delay_ms = random.randint(4000, 7000) if self.isStartFace == 1 else random.randint(1500, 3000)
                self.start_timestamp = max(base_start + 500, int(time.time() * 1000) + delay_ms)
        if use_live_face and self.isStartFace == 1:
            logger.info('开始人脸识别（实时摄像头）')
            await self.uploadFace(coordinates=f"{start_lat},{start_lon}", faceType=1)
            start_face_live_done = True
            if self.start_timestamp is None:
                self.start_timestamp = max(base_start + 500, int(time.time() * 1000) + random.randint(1500, 2500))

        pace = self.paceSecPerKm
        if pace is None:
            env_pace = os.environ.get('TSN_PACE_SEC_PER_KM')
            pace = float(env_pace) if env_pace else random.uniform(330.0, 390.0)
            self.paceSecPerKm = pace
        self.planUseTime = self.runKiloMeter * pace
        logger.info(f'planUseTime:{self.planUseTime}')
        natural_speed = os.environ.get('TSN_NATURAL_SPEED', '1').lower() not in ('0', 'false', 'no', 'off')
        if natural_speed:
            logger.info('启用手绘/自然速度分段：速度按距离在4:30~7:00之间变化，分段距离使用非整百小数')
        if self.isPublic:
            self.endStride = self.exerciseSetting['endStride']
            self.limitSpeed = self.exerciseSetting['limitSpeed']
            self.endLimitStepFrequency = self.exerciseSetting['endLimitStepFrequency']

        if self.liveDraw:
            await self._run_live_draw(start_lat, start_lon, start_face_live_done)
            return

        force_points = self.pointList if (bypass_check and force_route) else None
        strict = self._strict_drawn_route()
        if strict:
            logger.info('已启用严格绘制路线：不为了打卡点自动绕路，也不平滑路线')
        route_smooth = 0 if strict else 3
        route_simplify = 0.0 if strict else 1.8
        result = generate_run(self._route, self._routeClosed, self.runKiloMeter * 1000,
                              int(self.start_timestamp), pace, self.isPublic, seed=self.seed,
                              force_checkpoints=force_points,
                              smooth_iters=route_smooth, simplify_tol=route_simplify,
                              natural_pace=natural_speed)
        geoData, stepList, sumDistance = result['geoData'], result['stepList'], result['sumDistance']

        def _missing_must_points(points):
            preview = compute_ok_points(points, self.pointList, self.isPublic)
            got = {str(i.get('id')) for i in preview}
            result_missing = []
            for item in self.pointList:
                if not isinstance(item, dict):
                    continue
                try:
                    must = float(item.get('isMustPoint', 0) or 0) != 0.0
                except (TypeError, ValueError):
                    must = str(item.get('isMustPoint', '')).strip().lower() in ('true', 'yes')
                if must and str(item.get('id')) not in got:
                    result_missing.append(item.get('id'))
            return result_missing

        # 提前校验必打点：目标距离刚好压在 totalRange 时，追尾点可能来不及经过。
        # 若还有合格时间余量，自动把目标距离加长一点再重排，不要靠 okPointList 硬补。
        missing = _missing_must_points(geoData)
        try:
            end_q_min = int(self.exerciseSetting.get('endQualifiedTime', 0) or 0)
        except (TypeError, ValueError):
            end_q_min = 0
        max_km = 5.0
        if end_q_min > 0 and pace > 0:
            max_km = min(max_km, (end_q_min * 60.0 / pace) * 0.99)
        extra_tries = 0
        while missing and force_points and extra_tries < 8 and self.runKiloMeter + 0.2 <= max_km:
            self.runKiloMeter += 0.2
            self.planUseTime = self.runKiloMeter * pace
            logger.warning(f'路线未经过必打点 {missing}，目标距离调到 {self.runKiloMeter:.1f}km 后重排')
            result = generate_run(self._route, self._routeClosed, self.runKiloMeter * 1000,
                                  int(self.start_timestamp), pace, self.isPublic, seed=self.seed,
                                  force_checkpoints=force_points,
                                  smooth_iters=route_smooth, simplify_tol=route_simplify,
                                  natural_pace=natural_speed)
            geoData, stepList, sumDistance = result['geoData'], result['stepList'], result['sumDistance']
            missing = _missing_must_points(geoData)
            extra_tries += 1
        if missing:
            bypass_check = os.environ.get('TSN_BYPASS_CHECKPOINTS', '1').lower() not in ('0', 'false', 'no', 'off')
            if bypass_check:
                logger.warning(f'路线未经过必打点 {missing}，已启用 okPointList 补齐绕过检查')
            else:
                raise TiShiNengError(f'路线未经过必打点 {missing}，请用鼠标把路线画到这些点附近（默认半径 50m）', 200000)

        self.middleFacePoints = self._build_middle_face_points(geoData, sumDistance)
        first_lat, first_lon = self._point_latlon(geoData[0], self.isPublic)
        self.startLatitude, self.startLongitude = first_lat, first_lon
        if self.isStartFace == 1 and self.isPublic and not start_face_live_done:
            logger.info('开始人脸识别')
            wait_s = (int(self.start_timestamp) - 1800) / 1000.0 - time.time()
            if wait_s > 0:
                await asyncio.sleep(wait_s)
            await self.uploadFace(coordinates=f"{first_lat},{first_lon}", faceType=1)
        self._write_live_run(geoData, 'running')
        try:
            await self.uploadRunPath(geoData, stepList, sumDistance)
        finally:
            self._write_live_run(geoData, 'finished')


    @staticmethod
    def _pace_from_schedule(schedule, s):
        for start, end, pace in schedule:
            if s < end:
                return pace
        return schedule[-1][2] if schedule else 360.0

    def _live_middle_thresholds_m(self, target_path_m):
        unit = os.environ.get('TSN_MIDFACE_UNIT', 'km').lower()
        out = []
        for item in (self.middleFaces or []):
            if isinstance(item, dict):
                continue
            try:
                val = float(item)
            except (TypeError, ValueError):
                continue
            if unit in ('ratio', 'fraction'):
                out.append(max(0.0, min(target_path_m, val * target_path_m)))
            else:
                out.append(val * 1000.0)
        return sorted(set(out))

    async def _run_live_draw(self, start_lat, start_lon, start_face_live_done):
        """实时画线：路线文件每新增一个点，虚拟位置就沿新线继续走；线路到头停在端点。"""
        route_file = self.routeFile
        if not route_file:
            raise TiShiNengError('实时画线模式缺少路线文件', 200000)

        # 开始人脸：cache 模式需要在上报点之前上传；摄像头模式已在上面完成
        if self.isStartFace == 1 and self.isPublic and not start_face_live_done:
            wait_s = (int(self.start_timestamp) - 1800) / 1000.0 - time.time()
            if wait_s > 0:
                await asyncio.sleep(wait_s)
            logger.info('实时画线：开始人脸识别')
            await self.uploadFace(coordinates=f"{start_lat},{start_lon}", faceType=1)
        wait_s = int(self.start_timestamp) / 1000.0 - time.time()
        if wait_s > 0:
            await asyncio.sleep(wait_s)

        # 实际开始走动的时刻作为本次跑步起点
        start_ms = int(time.time() * 1000)
        self.start_timestamp = start_ms
        self.startLatitude, self.startLongitude = start_lat, start_lon
        target_chord_m = float(self.runKiloMeter) * 1000.0
        pace_base = float(self.paceSecPerKm) if self.paceSecPerKm else 360.0
        schedule = build_natural_pace_schedule(target_chord_m * 1.02, pace_base, seed=self.seed)
        self.live_target_m = target_chord_m
        self.live_waiting = False
        # 只使用本次开始跑步时返回的整组打卡点（3 个）；
        # 初始只显示当前第一个，完成第一个后再跑约 200~300m 显示其余点。
        self.live_checkpoint_total = len(self.pointList or [])
        self.live_visible_checkpoints = 1 if self.live_checkpoint_total else 0

        route, _ = load_route_file(route_file)
        if len(route) < 2:
            raise TiShiNengError('实时路线至少需要两个点', 200000)
        smooth_iters, simplify_tol = self._route_geometry_params()
        path = DensePath(route, False, simplify_tol=simplify_tol, smooth_iters=smooth_iters)
        route_snapshot = list(route)
        self.live_route_total = path.total

        middle_targets = self._live_middle_thresholds_m(target_chord_m * 1.02)
        middle_done = [False] * len(middle_targets)
        cp_info = []
        for cp in (self.pointList or []):
            try:
                cp_info.append((float(cp['latitude']), float(cp['longitude']),
                                float(cp.get('okRadius') or 50),
                                str(cp.get('content') or '')))
            except (KeyError, TypeError, ValueError):
                cp_info.append(None)
        cp_hit = [False] * len(cp_info)
        first_cp_hit = False
        reveal_at_s = None
        self.live_checkpoint_done = 0
        geo = []
        step_list = []
        current_s = 0.0
        sum_distance = 0.0
        steps_total = 0
        step_float = 0.0
        bucket_steps = 0
        bucket_time = 0.0
        last_ts = start_ms
        last_lat = last_lon = None
        last_point_distance = 0.0

        def make_point(ts, lat, lon, speed, steps, delta):
            seconds = max(0, int(round((ts - start_ms) / 1000.0)))
            if self.isPublic:
                return {
                    "a": lat, "c": seconds, "e": steps, "i": False,
                    "l": 1, "o": lon, "s": round(speed, 2), "t": int(ts),
                    "distance": round(delta, 6),
                }
            return {
                "countTime": 0, "latitude": lat, "locationType": 1,
                "longitude": lon, "puase": False, "speed": round(speed, 2),
                "stability": 0, "time": int(ts), "distance": round(delta, 6),
            }

        def add_point(ts, lat, lon, speed, steps, delta):
            nonlocal current_s, last_ts, last_lat, last_lon, last_point_distance
            geo.append(make_point(ts, lat, lon, speed, steps, delta))
            last_ts = int(ts)
            last_lat, last_lon = lat, lon
            last_point_distance = float(delta)

        xy0 = path.position(0.0)[0]
        lon0, lat0 = path.to_lonlat(*xy0)
        add_point(start_ms, round(lat0, 7), round(lon0, 7), 0.0, steps_total, 0.0)
        self._write_live_run(geo, 'running')

        try:
            while True:
                await asyncio.sleep(1.0)
                now_ms = max(last_ts + 1, int(time.time() * 1000))
                dt = min(2.0, max(0.01, (now_ms - last_ts) / 1000.0))

                # 读取用户新画的路线；只接受追加，不回退已经跑过的路径
                try:
                    new_route, _ = load_route_file(route_file)
                    if len(new_route) > len(route_snapshot):
                        new_path = DensePath(new_route, False, simplify_tol=simplify_tol, smooth_iters=smooth_iters)
                        # 平滑后的累计长度偶尔会因端点插值缩短一两分米；路线仍在追加就直接采用，位置按新路径继续。
                        if new_path.total + 1e-6 >= current_s:
                            route_snapshot = list(new_route)
                            path = new_path
                            current_s = min(current_s, path.total)
                except Exception:
                    pass

                # 线路到此为止时速度记 0，位置保持不动；用户继续画线后自动恢复前进
                can_move = path.total - current_s > 1e-6
                pace_here = self._pace_from_schedule(schedule, current_s)
                speed = 1000.0 / pace_here if can_move else 0.0
                s_new = min(path.total, current_s + speed * dt)
                moved_s = max(0.0, s_new - current_s)
                current_s = s_new

                xy = path.position(current_s)[0]
                lon, lat = path.to_lonlat(*xy)
                lat, lon = round(lat, 7), round(lon, 7)
                chord_delta = 0.0
                if last_lat is not None:
                    chord_delta = haversine(last_lat, last_lon, lat, lon)
                sum_distance += chord_delta

                added_steps = 0
                if can_move and moved_s > 0:
                    cadence = 175.0 + 15.0 * (speed - 2.78)
                    cadence = max(110.0, min(200.0, cadence))
                    step_float += cadence / 60.0 * dt
                    new_steps = int(step_float + 1e-9)
                    added_steps = new_steps - steps_total
                    steps_total = new_steps

                if bucket_time + dt > 60.0:
                    step_list.append(bucket_steps)
                    bucket_steps = 0
                    bucket_time = 0.0
                bucket_steps += max(0, added_steps)
                bucket_time += dt

                # 上报速度保持在 4:30~7:00/km；等待阶段按 0 速度记录
                if can_move and moved_s > 0:
                    speed_report = max(1000.0 / 420.0, min(1000.0 / 270.0, speed))
                else:
                    speed_report = 0.0

                add_point(now_ms, lat, lon, speed_report, steps_total, moved_s)

                # 记录全部必打点；路线到头也要等点打完，不能用距离提前结束。
                for i, info in enumerate(cp_info):
                    if info is None or cp_hit[i]:
                        continue
                    if haversine(lat, lon, info[0], info[1]) <= info[2]:
                        cp_hit[i] = True
                        logger.info(f'实时画线：到达打卡点 {info[3] or (i + 1)}')

                # 真实 App：完成第一个打卡点后再跑约 200~300m，剩余两个打卡点一起出现。
                if cp_info and not first_cp_hit and cp_hit[0]:
                    first_cp_hit = True
                    reveal_at_s = current_s + random.uniform(200.0, 300.0)
                    self.live_reveal_at_m = reveal_at_s
                    logger.info(f'到达第一个打卡点，剩余打卡点将在再跑约 {reveal_at_s - current_s:.0f}m 后显示')
                if (first_cp_hit and reveal_at_s is not None
                        and current_s >= reveal_at_s
                        and self.live_visible_checkpoints < self.live_checkpoint_total):
                    self.live_visible_checkpoints = self.live_checkpoint_total
                    logger.info('显示剩余打卡点')

                # 运行到中途人脸位置时实时上传人脸
                for i, target_s in enumerate(middle_targets):
                    if not middle_done[i] and current_s >= target_s:
                        logger.info(f'实时画线：到达中途人脸点 {target_s / 1000.0:.3f}km')
                        await self.uploadFace(coordinates=f"{lat},{lon}", sleep=0, faceType=2)
                        middle_done[i] = True

                finish_ready = self._finish_ready(cp_hit, sum_distance, target_chord_m)
                self.live_checkpoint_done = sum(1 for hit in cp_hit if hit)
                self.live_route_total = path.total
                # 路线到头但打卡点未齐或距离不足，也属于等待继续画线。
                self.live_waiting = (path.total - current_s <= 1e-6) and not finish_ready
                self._write_live_run(geo, 'running')

                # 先打完所有打卡点，再看本趟目标距离；任一条件不足就继续走/等画线。
                if finish_ready:
                    logger.info(f'本趟打卡点已全部到达且距离达到目标 {sum_distance / 1000.0:.3f}km，结束')
                    break
        except Exception:
            logger.exception('实时画线运行异常')
            if geo:
                self._write_live_run(geo, 'finished')
            raise

        if len(geo) >= 2:
            if self.isPublic:
                geo[-1]['i'] = True
                geo[-2]['i'] = True
            else:
                geo[-1]['puase'] = True
                geo[-2]['puase'] = True
        step_list.append(bucket_steps)
        self.middleFacePoints = []
        self.live_waiting = False
        self._write_live_run(geo, 'running')
        try:
            await self.uploadRunPath(geo, step_list, sum_distance)
        finally:
            self._write_live_run(geo, 'finished')

    async def startRunHandle(self):
        logger.info("开始运行")
        try:
            await self.startRun()
        finally:
            if getattr(self, '_live_face', None) is not None:
                self._live_face.stop()
                self._live_face = None
