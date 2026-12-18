#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跑步过程中的实时人脸抓拍服务。

- 跑步进程启动后打印本机地址；
- 手机/电脑浏览器打开页面，开始/中途/结束人脸请求出现时按提示拍照；
- 图片通过 HTTP POST 回传并临时保存到 live_faces/，只作用于本次人脸请求，避免复用档案照。
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from env_loader import load_env
load_env()
from urllib.parse import parse_qs, urlparse

CAPTURE_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<title>体适能人脸抓拍</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; background: #0f141a; color: #e8eef7;
         font-family: system-ui, -apple-system, "Microsoft YaHei", sans-serif; display: flex; align-items: center; justify-content: center; }
  .card { width: min(94vw, 560px); padding: 20px; }
  h1 { font-size: 20px; margin: 0 0 12px; font-weight: 600; }
  #demoBanner { display: none; margin: 0 0 12px; padding: 10px 12px; border-radius: 8px; background: #4a2a10; border: 1px solid #a86420; color: #ffd9a8; font-size: 13px; line-height: 1.6; }
  #prompt { padding: 14px; border-radius: 10px; font-size: 17px; font-weight: 600; margin-bottom: 14px; border: 1px solid #2a3442; background: #161d26; text-align: center; }
  #prompt.active { background: #14351f; border-color: #2f8f4e; color: #a9f3bd; }
  #prompt.idle { color: #9fb0c4; }
  video { width: 100%; border-radius: 12px; background: #000; display: block; margin-bottom: 12px; max-height: 62vh; object-fit: cover; }
  button, .filebtn { display: block; width: 100%; padding: 14px; border: 0; border-radius: 10px; background: #1769e0; color: #fff; font-size: 17px; font-weight: 600; text-align: center; cursor: pointer; }
  button:disabled { background: #334155; color: #8b9bb0; cursor: default; }
  .filebtn input { display: none; }
  .filebtn.secondary { background: #243244; color: #dbe7f7; margin-top: 10px; }
  #fallback { display: none; }
  #fallback p { font-size: 13px; color: #b6c4d6; line-height: 1.6; }
  #msg { min-height: 24px; margin-top: 12px; color: #7cc4ff; font-size: 14px; text-align: center; }
  .hint { color: #8b9bb0; font-size: 12px; line-height: 1.7; margin-top: 14px; }
  .auto { display: flex; align-items: center; gap: 6px; margin: 10px 0 0; color: #b6c4d6; font-size: 13px; }
</style>
</head>
<body>
<div class="card">
  <h1>体适能实时人脸抓拍</h1>
  <div id="demoBanner">独立演示模式：本页只测试拍照，没有连接跑步程序，也没有学校选择流程。正式使用请在终端运行 start.sh 或 main.py。</div>
  <div id="prompt" class="idle">正在连接跑步程序...</div>

  <div id="preview">
    <video id="video" playsinline muted autoplay></video>
    <button id="shoot" disabled>拍摄并上传</button>
    <label class="auto"><input id="autoShoot" type="checkbox" checked> 自动抓拍（提示后约 3 秒自动拍摄）</label>
    <label class="filebtn secondary">上传已有照片
      <input id="filePick" type="file" accept="image/*" disabled>
    </label>
  </div>

  <div id="fallback">
    <p>当前页面为普通 HTTP 访问，浏览器不开放实时预览。点击下面按钮会直接打开手机相机拍照，拍完自动上传：</p>
    <label class="filebtn">打开摄像头拍照
      <input id="fileCapture" type="file" accept="image/*" capture="user" disabled>
    </label>
  </div>

  <div id="msg"></div>
  <p class="hint">
    保持本页打开。程序在开始、中途、结束人脸校验时会发出请求，页面顶部会变绿并提示拍摄。<br>
    中途人脸请求会提前约 20 秒出现；勾选自动抓拍后会倒计时约 3 秒自动拍一张，也可以手动点“拍摄并上传”。
  </p>
</div>
<script>
let currentReq = null;
let stream = null;
let cameraReady = false;
let demoMode = false;
let uploading = false;
let autoScheduledReq = null;
let autoDeadline = 0;
let autoShotDone = false;

const promptEl = document.getElementById('prompt');
const previewEl = document.getElementById('preview');
const fallbackEl = document.getElementById('fallback');
const videoEl = document.getElementById('video');
const shootBtn = document.getElementById('shoot');
const fileInput = document.getElementById('fileCapture');
const filePick = document.getElementById('filePick');
const autoShootEl = document.getElementById('autoShoot');
const demoBanner = document.getElementById('demoBanner');
const msgEl = document.getElementById('msg');

async function initCamera() {
  if (navigator.mediaDevices && window.isSecureContext) {
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 960 } },
        audio: false
      });
      videoEl.srcObject = stream;
      await videoEl.play();
      cameraReady = true;
      previewEl.style.display = 'block';
      fallbackEl.style.display = 'none';
      return;
    } catch (e) {
      msgEl.textContent = '实时预览打开失败，改用拍照按钮：' + (e.message || e.name);
    }
  }
  previewEl.style.display = 'none';
  fallbackEl.style.display = 'block';
}

async function uploadBlob(blob) {
  if (!currentReq || uploading) return;
  uploading = true;
  shootBtn.disabled = true;
  fileInput.disabled = true;
  filePick.disabled = true;
  try {
    const res = await fetch('/api/upload?req=' + encodeURIComponent(currentReq.id), {
      method: 'POST',
      headers: { 'Content-Type': 'image/jpeg' },
      body: blob
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
    msgEl.textContent = demoMode ? '已上传（演示模式，本页未连接跑步程序）' : '已上传，等待跑步程序继续...';
    currentReq = null;
  } catch (e) {
    msgEl.textContent = '上传失败：' + e.message;
    shootBtn.disabled = false;
    fileInput.disabled = false;
    filePick.disabled = false;
  }
  uploading = false;
  poll();
}

function shoot() {
  if (!cameraReady || !currentReq) return;
  const canvas = document.createElement('canvas');
  canvas.width = videoEl.videoWidth || 960;
  canvas.height = videoEl.videoHeight || 720;
  const ctx = canvas.getContext('2d');
  ctx.drawImage(videoEl, 0, 0, canvas.width, canvas.height);
  canvas.toBlob((blob) => { if (blob) uploadBlob(blob); }, 'image/jpeg', 0.9);
}

async function sendFile(file) {
  if (!currentReq || !file) return;
  try {
    const bitmap = await createImageBitmap(file);
    const canvas = document.createElement('canvas');
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(bitmap, 0, 0);
    if (bitmap.close) bitmap.close();
    canvas.toBlob((blob) => { if (blob) uploadBlob(blob); }, 'image/jpeg', 0.9);
  } catch (e) {
    uploadBlob(file);
  }
}

async function poll() {
  try {
    const res = await fetch('/api/status', { cache: 'no-store' });
    const state = await res.json();
    demoMode = !!state.demo;
    demoBanner.style.display = demoMode ? 'block' : 'none';
    const pending = state.pending || [];
    const req = pending[0] || null;
    if (req) {
      const name = req.label || ({ 0: '演示拍照', 1: '开始人脸', 2: '中途人脸', 3: '结束人脸' })[req.faceType] || '人脸';
      if (!currentReq || currentReq.id !== req.id) {
        autoScheduledReq = null;
        autoDeadline = 0;
        autoShotDone = false;
      }
      currentReq = req;
      document.title = '请拍摄 ' + name;
      let promptText = '现在请拍摄：' + name;
      if (cameraReady && autoShootEl.checked && !uploading && !autoShotDone) {
        if (autoScheduledReq !== req.id) {
          autoScheduledReq = req.id;
          autoDeadline = Date.now() + 3000;
        }
        const remain = autoDeadline - Date.now();
        if (remain <= 0) {
          autoShotDone = true;
          promptText = '正在自动抓拍：' + name;
          shoot();
        } else {
          promptText = '请正对镜头，' + Math.ceil(remain / 1000) + ' 秒后自动抓拍：' + name;
        }
      }
      promptEl.textContent = promptText;
      promptEl.className = 'active';
      shootBtn.disabled = !cameraReady;
      fileInput.disabled = false;
      filePick.disabled = false;
    } else {
      promptEl.textContent = '暂时没有拍照请求，保持页面打开...';
      promptEl.className = 'idle';
      currentReq = null;
      autoScheduledReq = null;
      autoDeadline = 0;
      autoShotDone = false;
      document.title = '体适能人脸抓拍';
      shootBtn.disabled = true;
      fileInput.disabled = true;
      filePick.disabled = true;
    }
  } catch (e) {
    promptEl.textContent = '连接失败，正在重试...';
    promptEl.className = 'idle';
  }
}

shootBtn.addEventListener('click', shoot);
fileInput.addEventListener('change', (e) => {
  const f = e.target.files && e.target.files[0];
  if (f) sendFile(f);
  e.target.value = '';
});
filePick.addEventListener('change', (e) => {
  const f = e.target.files && e.target.files[0];
  if (f) sendFile(f);
  e.target.value = '';
});

initCamera();
poll();
setInterval(poll, 800);
</script>
</body>
</html>
"""


def _lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except OSError:
        ip = ""
    finally:
        s.close()
    if not ip or ip.startswith("127."):
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            ip = ""
    if ip.startswith("127."):
        return None
    return ip


class LiveFaceCapture:
    """带请求/状态/上传接口的本地抓拍服务。"""

    def __init__(self, out_dir="live_faces", host="0.0.0.0", port=8765):
        self.out_dir = Path(out_dir)
        self.host = host
        self.port = int(port)
        self._lock = threading.Lock()
        self._requests = {}
        self._httpd = None
        self._thread = None
        self.demo = False

    def start(self):
        handler_cls = self._make_handler()
        last_err = None
        for p in range(self.port, self.port + 20):
            try:
                self._httpd = ThreadingHTTPServer((self.host, p), handler_cls)
                self.port = p
                break
            except OSError as e:
                last_err = e
        if self._httpd is None:
            raise RuntimeError(f"人脸抓拍服务启动失败：{last_err}")
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        urls = self.urls()
        print("\n" + "=" * 62, flush=True)
        print("实时人脸抓拍：请用手机或电脑浏览器打开下面地址并保持页面打开", flush=True)
        for u in urls:
            print("  " + u, flush=True)
        print("开始/中途/结束人脸时会提示拍照；也可以用 TSN_FACE_SOURCE=cache 读取本地照片组。", flush=True)
        print("=" * 62 + "\n", flush=True)
        if not self.demo and os.environ.get("TSN_OPEN_BROWSER", "1").lower() not in ("0", "false", "no", "off"):
            try:
                import webbrowser
                webbrowser.open(urls[0])
            except Exception:
                pass
        return urls

    def urls(self):
        urls = [f"http://127.0.0.1:{self.port}/"]
        ip = _lan_ip()
        if ip:
            urls.append(f"http://{ip}:{self.port}/")
        return urls

    def stop(self):
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def request_face(self, face_type=1, due_ms=None, label=None):
        rid = uuid.uuid4().hex[:10]
        now_ms = int(time.time() * 1000)
        with self._lock:
            # 清理很旧的请求，避免无限增长
            if len(self._requests) > 30:
                cutoff = now_ms - 30 * 60 * 1000
                for k in [k for k, v in self._requests.items() if v["created"] < cutoff and v["captured"]]:
                    self._requests.pop(k, None)
            self._requests[rid] = {
                "id": rid,
                "faceType": int(face_type),
                "label": str(label or ""),
                "created": now_ms,
                "due": int(due_ms) if due_ms is not None else now_ms,
                "captured": False,
                "path": None,
            }
        return rid

    def status(self):
        now_ms = int(time.time() * 1000)
        with self._lock:
            pending = []
            for r in self._requests.values():
                if not r["captured"]:
                    pending.append({
                        "id": r["id"],
                        "faceType": r["faceType"],
                        "label": r.get("label", ""),
                        "due": r["due"],
                        "waitMs": max(0, r["due"] - now_ms),
                    })
            pending.sort(key=lambda x: x["due"])
            last = None
            if self._requests:
                newest = max(self._requests.values(), key=lambda x: x["created"])
                last = {"captured": bool(newest["captured"]), "faceType": newest["faceType"]}
            return {"pending": pending, "last": last, "now": now_ms, "demo": bool(self.demo)}

    def save_capture(self, req_id, data):
        if not data:
            return None, "空图片"
        if len(data) > 12 * 1024 * 1024:
            return None, "图片过大"
        with self._lock:
            req = self._requests.get(req_id)
            if req is None:
                return None, "请求不存在或已过期"
            if req["captured"]:
                return None, "该请求已经拍过"
            face_type = req["faceType"]
        out_dir = self.out_dir / f"{int(time.time())}_{req_id}"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"face_{face_type}.jpg"
            path.write_bytes(data)
        except OSError as e:
            return None, f"保存图片失败：{e}"
        with self._lock:
            req["captured"] = True
            req["path"] = str(path.resolve())
        return str(path.resolve()), None

    def wait_for_capture(self, req_id, timeout=180.0):
        deadline = time.time() + float(timeout)
        while time.time() < deadline:
            with self._lock:
                req = self._requests.get(req_id)
                if req is not None and req["captured"]:
                    return req["path"]
            time.sleep(0.2)
        raise TimeoutError("等待摄像头拍照超时")

    def _make_handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _json(self, code, payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _html(self, text):
                body = text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                parsed = urlparse(self.path)
                if parsed.path == "/" or parsed.path == "/index.html":
                    self._html(CAPTURE_HTML)
                elif parsed.path == "/api/status":
                    self._json(200, outer.status())
                else:
                    self._json(404, {"ok": False, "error": "not found"})

            def do_POST(self):
                parsed = urlparse(self.path)
                if parsed.path != "/api/upload":
                    self._json(404, {"ok": False, "error": "not found"})
                    return
                qs = parse_qs(parsed.query)
                req_id = (qs.get("req") or [""])[0]
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if length <= 0:
                    self._json(400, {"ok": False, "error": "空图片"})
                    return
                if length > 12 * 1024 * 1024:
                    self._json(413, {"ok": False, "error": "图片过大"})
                    return
                data = self.rfile.read(length)
                path, err = outer.save_capture(req_id, data)
                if err:
                    self._json(409, {"ok": False, "error": err})
                else:
                    self._json(200, {"ok": True})

        return Handler


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="实时人脸抓拍页面（可单独启动测试）")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--out-dir", default="live_faces")
    ap.add_argument("--demo", action="store_true", help="持续创建测试拍照请求，用于验证浏览器/摄像头")
    args = ap.parse_args()

    cap = LiveFaceCapture(out_dir=args.out_dir, host=args.host, port=args.port)
    cap.demo = bool(args.demo)
    cap.start()
    if args.demo:
        print("演示模式：本页未连接跑步程序，只会反复提示测试拍照；按 Ctrl+C 停止。", flush=True)
    else:
        print("服务已启动；当前没有拍照请求（正式跑步时由程序自动发起）。按 Ctrl+C 停止。", flush=True)
    try:
        while True:
            if args.demo and not cap.status().get("pending"):
                cap.request_face(0)
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        cap.stop()
