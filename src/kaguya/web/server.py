"""Local Web page + loopback API (stdlib http.server only).

Routes:
  GET  /                 -> config page
  GET  /api/status       -> JSON {state, port, config}
  POST /api/stream-start -> enter PENDING (returns immediately)
  POST /api/stream-end   -> enter IDLE (returns immediately)
  POST /api/toggle       -> toggle privacy screen
  POST /api/save         -> persist config (form/json)
"""

from __future__ import annotations

import base64
import io
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from kaguya.core import config as config_mod
from kaguya.core import ipc
from kaguya.core.config import Config
from kaguya.log import get_logger

log = get_logger("web")

_INDEX = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<title>Kaguya</title>
<style>
body{font-family:system-ui,sans-serif;max-width:640px;margin:40px auto;padding:0 16px}
h1{font-size:20px}label{display:block;margin:12px 0 4px}input,select{width:100%;padding:6px}
button{margin:16px 6px 0 0;padding:8px 16px;cursor:pointer}#status,#privacy{font-weight:600}
.on{color:#0a7d28}.off{color:#555}.hint{font-size:12px;color:#666;margin:4px 0 0}
#toast{position:fixed;right:20px;bottom:20px;padding:10px 16px;border-radius:6px;
  background:#0a7d28;color:#fff;font-weight:600;opacity:0;pointer-events:none;
  transition:opacity .25s;box-shadow:0 2px 8px rgba(0,0,0,.2)}
#toast.show{opacity:1}#toast.err{background:#c62828}
</style></head><body>
<div id="toast"></div>
<h1>Kaguya 控制台</h1>
<p>状态：<span id="status">?</span>　隐私屏：<span id="privacy">?</span></p>
<label>目标缩放 (%)
<select id="target_percent"></select></label>
<label>隐私屏方式
<select id="method"><option value="overlay">overlay</option>
<option value="monitoroff">monitoroff</option></select></label>
<label>遮罩图片（留空 = 纯黑）
<input id="image" placeholder="images/wallpaper.png 或 D:/img/a.png"></label>
<p class="hint">相对路径基于 Kaguya 目录；支持 PNG/JPG/BMP/GIF/WebP。图片强制不透明，不会漏出桌面。</p>
<label>图片显示方式
<select id="image_mode">
<option value="cover">铺满裁剪（cover）</option>
<option value="center">居中原尺寸（center）</option>
<option value="stretch">拉伸填满（stretch）</option>
</select></label>
<label>上传图片文件
<input id="image_file" type="file" accept="image/png,image/jpeg,image/bmp,image/gif,image/webp"></label>
<button onclick="upload()">上传并应用</button>
<label>全局热键<input id="keys" placeholder="ctrl+alt+b"></label>
<label style="display:flex;align-items:center;gap:8px"><input id="lock_after_stream" type="checkbox" style="width:auto">远控结束后锁定屏幕</label>
<button onclick="save()">保存配置</button>
<button onclick="toggle()">开/关遮罩</button>
<script>
function setVal(id,v){const e=document.getElementById(id);if(document.activeElement!==e)e.value=v;}
async function refresh(){
  const s=await (await fetch('/api/status')).json();
  document.getElementById('status').textContent=s.state;
  const pv=document.getElementById('privacy');
  pv.textContent=s.privacy_active?'已开启':'已关闭';
  pv.className=s.privacy_active?'on':'off';
  setVal('target_percent',s.config.dpi.target_percent);
  setVal('method',s.config.privacy.method);
  setVal('image',s.config.privacy.image||'');
  setVal('image_mode',s.config.privacy.image_mode||'cover');
  setVal('keys',s.config.hotkey.keys);
  document.getElementById('lock_after_stream').checked=s.config.privacy.lock_after_stream;
}
function sel(){const v=[100,125,150,175,200,225,250,300,350,400,450,500];
  document.getElementById('target_percent').innerHTML=v.map(x=>`<option>${x}</option>`).join('');}
let toastTimer=null;
function toast(msg,isErr){
  const t=document.getElementById('toast');
  t.textContent=msg;t.className='show'+(isErr?' err':'');
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>{t.className='';},3000);
}
async function save(){
  try{
    const r=await fetch('/api/save',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({dpi:{target_percent:+document.getElementById('target_percent').value},
        privacy:{method:document.getElementById('method').value,
          image:document.getElementById('image').value,
          image_mode:document.getElementById('image_mode').value,
          lock_after_stream:document.getElementById('lock_after_stream').checked},
        hotkey:{keys:document.getElementById('keys').value}})});
    if(!r.ok)throw new Error('HTTP '+r.status);
    toast('✓ 配置已保存');
  }catch(e){toast('保存失败：'+e.message,true);}
  refresh();
}
async function upload(){
  const f=document.getElementById('image_file').files[0];
  if(!f){alert('请先选择图片文件');return;}
  if(f.size>20*1024*1024){alert('图片不能超过 20MB');return;}
  const data=await new Promise((ok,bad)=>{
    const r=new FileReader();
    r.onload=()=>ok(String(r.result).split(',')[1]);
    r.onerror=bad;
    r.readAsDataURL(f);
  });
  const resp=await fetch('/api/image',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name:f.name,data:data})});
  const out=await resp.json();
  if(!resp.ok){alert(out.error||'上传失败');return;}
  document.getElementById('image').value=out.path;
  await save();
}
async function toggle(){await fetch('/api/toggle',{method:'POST'});refresh();}
sel();refresh();setInterval(refresh,2000);
</script></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    app: Any = None
    config: Config = None  # type: ignore[assignment]
    on_save: Callable[[dict[str, Any]], None] | None = None

    def log_message(self, fmt: str, *args: Any) -> None:  # silence default stderr
        log.debug("http " + fmt, *args)

    def _send(self, code: int, body: bytes, ctype: str = "text/plain") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: Any, code: int = 200) -> None:
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, _INDEX.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/status":
            self._json(
                {
                    "state": self.app.state_name(),
                    "privacy_active": bool(
                        getattr(self.app, "privacy_active", lambda: False)()
                    ),
                    "port": self.config.web.port,
                    "config": {
                        "dpi": {"target_percent": self.config.dpi.target_percent},
                        "privacy": {
                            "method": self.config.privacy.method,
                            "image": self.config.privacy.image,
                            "image_mode": self.config.privacy.image_mode,
                            "lock_after_stream": self.config.privacy.lock_after_stream,
                        },
                        "hotkey": {"keys": self.config.hotkey.keys},
                    },
                }
            )
        else:
            self._send(404, b"not found")

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if path == "/api/stream-start":
            self.app.start_streaming_async()
            self._json({"ok": True})
        elif path == "/api/stream-end":
            # Sunshine undo: restore privacy/DPI, then exit the tray entirely.
            self.app.stop_streaming_async(exit_after=True)
            self._json({"ok": True})
        elif path == "/api/toggle":
            # Tray menu, hotkey and Web button share this path: it only
            # raises/lowers the privacy screen; DPI and the state machine
            # are untouched.
            self.app.toggle_overlay_only_async()
            self._json({"ok": True})
        elif path == "/api/image":
            # Upload a local image into <runtime dir>/images and return the
            # relative path to put into privacy.image. Base64 JSON avoids
            # hand-rolling multipart parsing (the cgi module is gone in 3.13+).
            try:
                payload = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                self._send(400, b"bad json")
                return
            name, data = payload.get("name"), payload.get("data")
            if not isinstance(name, str) or not isinstance(data, str):
                self._send(400, b"bad image payload")
                return
            simple = name.replace("\\", "/").split("/")[-1]
            # Keep Unicode (e.g. Chinese) names; drop Windows-invalid chars.
            stem = "".join(
                c for c in simple if c not in '<>:"/\\|?*' and ord(c) >= 32
            ).strip(" .")[:60] or "image"
            base, ext = Path(stem).stem, Path(stem).suffix.lower()
            if ext not in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"):
                ext = ".png"
            try:
                content = base64.b64decode(data, validate=True)
            except Exception:
                self._send(400, b"bad base64")
                return
            if len(content) > 20 * 1024 * 1024:
                self._send(413, b"image too large")
                return
            try:
                with Image.open(io.BytesIO(content)) as probe:
                    probe.verify()
            except Exception:
                self._send(400, b"not a valid image")
                return
            image_dir = config_mod.runtime_dir() / "images"
            image_dir.mkdir(parents=True, exist_ok=True)
            filename = base + ext
            (image_dir / filename).write_bytes(content)
            self._json({"ok": True, "path": f"images/{filename}"})
        elif path == "/api/save":
            try:
                data = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                self._send(400, b"bad json")
                return
            if self.on_save is not None:
                self.on_save(data)
            self._json({"ok": True})
        else:
            self._send(404, b"not found")


def _make_handler(app: Any, config: Config, on_save: Callable[[dict[str, Any]], None]):
    return type("BoundHandler", (_Handler,), {"app": app, "config": config, "on_save": on_save})


def serve(app: Any, config: Config, on_save: Callable[[dict[str, Any]], None]) -> ThreadingHTTPServer:
    """Bind a loopback server, auto-shifting the port on conflict, and publish it."""
    last_err: OSError | None = None
    for offset in range(20):
        port = config.web.port + offset
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(app, config, on_save))
        except OSError as exc:
            last_err = exc
            continue
        config.web.port = port
        ipc.write_port(port)
        log.info("web server on http://127.0.0.1:%d", port)
        threading.Thread(target=httpd.serve_forever, name="web", daemon=True).start()
        return httpd
    raise last_err if last_err else OSError("no free port")