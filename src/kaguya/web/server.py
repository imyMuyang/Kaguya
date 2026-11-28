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
:root{
  --text:#37352f;--muted:#787774;--faint:#9b9a97;--line:#e9e9e7;
  --soft:#f7f7f5;--accent:#2383e2;
  --green:#2f6b4f;--green-bg:rgba(68,131,97,.14);
  --amber:#9a6b1f;--amber-bg:rgba(203,145,47,.16);
}
*{box-sizing:border-box}
html{-webkit-font-smoothing:antialiased}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;
  color:var(--text);background:#fff;max-width:720px;margin:0 auto;
  padding:56px 24px 96px;line-height:1.5}
h1{font-size:30px;font-weight:600;letter-spacing:-.02em;margin:0 0 6px}
.subtitle{color:var(--muted);font-size:14px;margin:0 0 28px}
.statusbar{display:flex;gap:32px;flex-wrap:wrap;background:var(--soft);
  border-radius:8px;padding:14px 16px;margin-bottom:34px}
.statusbar .item{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--muted)}
.pill{display:inline-block;padding:2px 8px;border-radius:4px;font-size:12px;font-weight:500;line-height:1.6}
.on{color:var(--green);background:var(--green-bg)}
.warn{color:var(--amber);background:var(--amber-bg)}
.off{color:var(--muted);background:rgba(120,119,116,.13)}
section{margin-top:32px}
h2{font-size:12px;font-weight:600;color:var(--faint);letter-spacing:.04em;
  margin:0 0 14px;text-transform:uppercase}
label{display:block;font-size:13px;font-weight:500;margin:0 0 16px}
label>span{display:block;margin-bottom:6px}
input,select{width:100%;padding:8px 10px;font-size:14px;font-family:inherit;
  color:var(--text);background:#fff;border:1px solid var(--line);
  border-radius:6px;outline:none;transition:border-color .15s,box-shadow .15s}
input:focus,select:focus{border-color:var(--accent);box-shadow:0 0 0 2px rgba(35,131,226,.15)}
input::placeholder{color:var(--faint)}
input[type=checkbox]{width:16px;height:16px;accent-color:var(--accent);padding:0;cursor:pointer}
input[type=file]{padding:7px;font-size:13px}
input[type=file]::file-selector-button{font-family:inherit;font-size:13px;color:var(--text);
  background:var(--soft);border:1px solid var(--line);border-radius:5px;
  padding:5px 10px;margin-right:10px;cursor:pointer}
.check{display:flex;align-items:center;gap:9px;cursor:pointer}
.actions{display:flex;gap:10px;margin-top:36px;flex-wrap:wrap}
button{font-family:inherit;font-size:13px;font-weight:500;padding:8px 14px;
  border-radius:6px;cursor:pointer;border:1px solid var(--line);
  background:var(--soft);color:var(--text);transition:background .15s}
button:hover{background:#efefed}
button.primary{background:var(--text);color:#fff;border-color:var(--text)}
button.primary:hover{background:#2f2e2a}
#toast{position:fixed;right:24px;bottom:24px;padding:11px 15px;border-radius:8px;
  background:#fff;color:var(--text);border:1px solid var(--line);
  box-shadow:0 4px 16px rgba(15,15,15,.1);font-size:13px;font-weight:500;
  opacity:0;pointer-events:none;transition:opacity .2s,transform .2s;transform:translateY(4px)}
#toast.show{opacity:1;transform:translateY(0)}
#toast.err{color:#d44c47;border-color:#f2b8b5}
@media(max-width:520px){body{padding:32px 16px 64px}h1{font-size:26px}}
</style></head><body>
<div id="toast"></div>
<h1>Kaguya 控制台</h1>
<p class="subtitle">配置隐私保护与远程串流偏好</p>
<div class="statusbar">
  <div class="item">状态 <span id="status">?</span></div>
  <div class="item">隐私屏 <span id="privacy">?</span></div>
</div>

<section>
  <h2>显示与缩放</h2>
  <label><span>目标缩放 (%)</span>
  <select id="target_percent"></select></label>
</section>

<section>
  <h2>隐私遮罩</h2>
  <label><span>隐私屏方式</span>
  <select id="method"><option value="overlay">overlay</option>
  <option value="monitoroff">monitoroff</option></select></label>
  <label><span>遮罩图片（留空 = 纯黑）</span>
  <input id="image" placeholder="images/wallpaper.png 或 D:/img/a.png"></label>
  <label><span>图片显示方式</span>
  <select id="image_mode">
  <option value="cover">铺满裁剪（cover）</option>
  <option value="center">居中原尺寸（center）</option>
  <option value="stretch">拉伸填满（stretch）</option>
  </select></label>
  <label><span>上传图片文件</span>
  <input id="image_file" type="file" accept="image/png,image/jpeg,image/bmp,image/gif,image/webp"></label>
  <button type="button" onclick="upload()">上传并应用</button>
</section>

<section>
  <h2>快捷操作</h2>
  <label><span>全局热键</span>
  <input id="keys" placeholder="ctrl+alt+b"></label>
  <label class="check"><input id="lock_after_stream" type="checkbox">远控结束后锁定屏幕</label>
</section>

<div class="actions">
  <button type="button" class="primary" onclick="save()">保存配置</button>
  <button type="button" onclick="toggle()">开/关遮罩</button>
</div>
<script>
function setVal(id,v){const e=document.getElementById(id);if(document.activeElement!==e)e.value=v;}
async function refresh(){
  const s=await (await fetch('/api/status')).json();
  const st=document.getElementById('status');
  st.textContent=s.state;
  st.className='pill '+({idle:'off',pending:'warn',streaming:'on'}[s.state]||'off');
  const pv=document.getElementById('privacy');
  pv.textContent=s.privacy_active?'已开启':'已关闭';
  pv.className='pill '+(s.privacy_active?'on':'off');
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