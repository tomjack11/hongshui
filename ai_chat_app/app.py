import os
import re
import uuid
from collections import deque
from datetime import datetime

# ========== 读取 .env ==========
def load_env_file(path=".env"):
    if not os.path.exists(path):
        return {}
    env = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env

ENV = load_env_file(".env")

# ========== 通用配置（来自 .env，带默认值）==========
FLASK_SECRET = ENV.get("FLASK_SECRET", "change_me")
MEMORY_TURNS  = int(ENV.get("MEMORY_TURNS", "10"))
PORT          = int(ENV.get("PORT", "5000"))
DEBUG         = ENV.get("DEBUG", "true").lower() == "true"

OPENING_LINE = ENV.get("OPENING_LINE", "欢迎来到 AI 教学助手！")
OPENING_BTNS = [
    ENV.get("OPENING_BTN_1", "示例问题 1"),
    ENV.get("OPENING_BTN_2", "示例问题 2"),
    ENV.get("OPENING_BTN_3", "示例问题 3"),
]
QUICK_BTNS = [
    ENV.get("QUICK_BTN_1", "快捷 1"),
    ENV.get("QUICK_BTN_2", "快捷 2"),
    ENV.get("QUICK_BTN_3", "快捷 3"),
    ENV.get("QUICK_BTN_4", "快捷 4"),
]

SYSTEM_PROMPT = ENV.get(
    "SYSTEM_PROMPT",
    "你是一名严谨、友好的教学助理。回答简洁、有条理，必要时用项目符号。"
)

# ========= 开场白按钮的内置脚本化回答（HTML，可包含<img>）=========
PRESET_1_HTML = ENV.get("PRESET_1_HTML", "").strip()
PRESET_2_HTML = ENV.get("PRESET_2_HTML", "").strip()
PRESET_3_HTML = ENV.get("PRESET_3_HTML", "").strip()

# ========== OpenAI 设置（只从 .env 读）==========
# 注意：OPENAI_BASE_URL 需以 /v1 结尾，例如 https://api.openai.com/v1
OPENAI_BASE_URL = ENV.get("OPENAI_BASE_URL", "").strip()
OPENAI_API_KEY  = ENV.get("OPENAI_API_KEY",  "").strip()
OPENAI_MODEL    = ENV.get("OPENAI_MODEL",    "").strip()
OPENAI_PROXY    = ENV.get("OPENAI_PROXY",    "").strip()  # 可选，例: http://127.0.0.1:7890

_openai_client = None
def get_openai_client():
    """
    构建 OpenAI 客户端（v1.x 正确用法）。如需代理，用 httpx.Client(proxies=...) 注入。
    """
    global _openai_client
    if _openai_client is not None:
        return _openai_client
    if not (OPENAI_API_KEY and OPENAI_MODEL):
        return None  # 未配置则走 echo

    try:
        from openai import OpenAI
        import httpx
        httpx_kwargs = {"timeout": 60.0, "transport": httpx.HTTPTransport(retries=3)}
        if OPENAI_PROXY:
            httpx_kwargs["proxies"] = OPENAI_PROXY
        http_client = httpx.Client(**httpx_kwargs)
        init_kwargs = {"api_key": OPENAI_API_KEY, "http_client": http_client}
        if OPENAI_BASE_URL:
            init_kwargs["base_url"] = OPENAI_BASE_URL
        _openai_client = OpenAI(**init_kwargs)
        return _openai_client
    except Exception as e:
        print("初始化 OpenAI 失败，将使用 echo 模式：", e)
        return None

# ========== 内存会话 ==========
sessions_store = {}  # { uid: {"active":{...}, "archives":[...]} }

def _now_iso():
    return datetime.utcnow().isoformat()

def _new_conv(title="新会话"):
    return {
        "id": str(uuid.uuid4()),
        "title": title,
        "messages": deque(maxlen=2 * MEMORY_TURNS + 2)  # user/assistant 成对
    }

def _first_user_question(messages):
    for m in messages:
        if m.get("role") == "user":
            return (m.get("content") or "").strip()[:40] or "未命名会话"
    return f"会话@{datetime.now().strftime('%H:%M:%S')}"

def _ensure_user(uid):
    if uid not in sessions_store:
        conv = _new_conv("新会话")
        conv["messages"].append({"role": "assistant", "content": OPENING_LINE, "ts": _now_iso()})
        sessions_store[uid] = {"active": conv, "archives": []}

def _strip_html(html: str) -> str:
    # 简易去标签（用于写入 LLM 记忆）
    return re.sub(r"<[^>]+>", "", html)

def _build_prompt(messages_deque):
    sys_msg = {"role": "system", "content": SYSTEM_PROMPT}
    recent = list(messages_deque)[-(2 * MEMORY_TURNS):]
    return [sys_msg] + recent

def _archive_current_and_new(uid):
    active = sessions_store[uid]["active"]
    title = _first_user_question(active["messages"])
    sessions_store[uid]["archives"].insert(0, {
        "id": active["id"],
        "title": title,
        "created_at": _now_iso()
    })
    newc = _new_conv("新会话")
    newc["messages"].append({"role": "assistant", "content": OPENING_LINE, "ts": _now_iso()})
    sessions_store[uid]["active"] = newc

# ========== 非流式后备 ==========
def _reply_with_llm(user_text, ctx):
    ctx["messages"].append({"role": "user", "content": user_text, "ts": _now_iso()})
    client = get_openai_client()
    if client:
        try:
            prompt_msgs = _build_prompt(ctx["messages"])
            resp = client.chat.completions.create(
                model=OPENAI_MODEL,
                messages=prompt_msgs,
                temperature=0.7,
            )
            reply = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            reply = f"调用 OpenAI 失败：{e}"
    else:
        reply = f"（echo）你说：{user_text}"
    ctx["messages"].append({"role": "assistant", "content": reply, "ts": _now_iso()})
    return reply

# ========== 真·流式生成器：OpenAI ==========
def _iter_openai_stream(client, model, messages):
    stream = client.chat.completions.create(
        model=model,
        messages=messages,
        temperature=0.7,
        stream=True
    )
    for chunk in stream:
        if chunk and chunk.choices:
            delta = chunk.choices[0].delta
            if delta and getattr(delta, "content", None):
                yield delta.content

# ========== 真·流式生成器：脚本化 HTML ==========
def _iter_scripted_html_stream(html: str):
    """
    将 HTML 流式输出（打字机效果）：
    - 文本按字符流式；
    - <img ...> 标签作为一个整体块，一次性输出，避免中间态破坏。
    """
    html = html.strip()
    import time
    i, n = 0, len(html)
    while i < n:
        if html[i] == "<":
            # 尝试识别完整标签，尤其是 <img ...>
            j = html.find(">", i)
            if j == -1:
                # 标签不完整，直接逐字输出剩余内容
                yield html[i]
                i += 1
                time.sleep(0.003)
                continue
            tag = html[i:j+1]
            # 如果是 <img ...> 或者任何标签，整体输出（更稳）
            yield tag
            i = j + 1
            # 图片标签整体输出后可以稍作停顿，模拟“图片出现”的感觉
            if tag.lower().startswith("<img"):
                time.sleep(0.02)
        else:
            # 普通字符打字机
            yield html[i]
            i += 1
            time.sleep(0.003)

def _iter_echo_stream(text):
    import time
    for ch in text:
        yield ch
        time.sleep(0.01)

# ========== 优先 Flask，回退 FastAPI ==========
USE_FLASK = True
try:
    from flask import Flask, render_template, request, session, jsonify
except Exception:
    USE_FLASK = False

if USE_FLASK:
    # -------------------- Flask 版本 --------------------
    from flask import Response as FlaskResponse, stream_with_context
    app = Flask(__name__, static_url_path='/static', static_folder='static', template_folder='templates')
    app.secret_key = FLASK_SECRET

    def _uid():
        if "uid" not in session:
            session["uid"] = str(uuid.uuid4())
        return session["uid"]

    @app.route("/", methods=["GET"])
    def index():
        uid = _uid()
        _ensure_user(uid)
        data = sessions_store[uid]
        return render_template(
            "index.html",
            opening_buttons=OPENING_BTNS,
            quick_buttons=QUICK_BTNS,
            archives=data["archives"],
            active_messages=list(data["active"]["messages"]),
            MEMORY_TURNS=MEMORY_TURNS
        )

    # 非流式备选
    @app.route("/send", methods=["POST"])
    def send_message():
        uid = _uid()
        _ensure_user(uid)
        payload = request.get_json(force=True, silent=True) or {}
        text = (payload.get("text") or "").strip()
        if not text:
            return jsonify({"ok": False, "error": "EMPTY"}), 400
        ctx = sessions_store[uid]["active"]
        reply = _reply_with_llm(text, ctx)
        return jsonify({"ok": True, "assistant": reply})

    @app.route("/preset", methods=["POST"])
    def preset():
        uid = _uid()
        _ensure_user(uid)
        payload = request.get_json(force=True, silent=True) or {}
        text = (payload.get("text") or "").strip()
        if not text:
            return jsonify({"ok": False, "error": "EMPTY"}), 400
        ctx = sessions_store[uid]["active"]
        reply = _reply_with_llm(text, ctx)
        return jsonify({"ok": True, "assistant": reply})

    # ------ 真·流式：AI ------
    def _flask_stream_response(gen_fn, html=False):
        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
            "Content-Type": ("text/html; charset=utf-8" if html else "text/plain; charset=utf-8")
        }
        return FlaskResponse(stream_with_context(gen_fn()), headers=headers)

    @app.route("/send_stream", methods=["POST"])
    def send_stream():
        # 输入框/上方快捷按钮：走真实 AI 流式
        uid = _uid()
        _ensure_user(uid)
        payload = request.get_json(force=True, silent=True) or {}
        user_text = (payload.get("text") or "").strip()
        if not user_text:
            return jsonify({"ok": False, "error": "EMPTY"}), 400

        ctx = sessions_store[uid]["active"]

        def gen():
            ctx["messages"].append({"role":"user","content":user_text,"ts":_now_iso()})
            buffer = []
            client = get_openai_client()
            try:
                if client:
                    prompt_msgs = _build_prompt(ctx["messages"])
                    for delta_text in _iter_openai_stream(client, OPENAI_MODEL, prompt_msgs):
                        buffer.append(delta_text)
                        yield delta_text
                else:
                    for delta_text in _iter_echo_stream(f"（echo流）你说：{user_text}"):
                        buffer.append(delta_text)
                        yield delta_text
            finally:
                full = "".join(buffer).strip()
                ctx["messages"].append({"role":"assistant","content":full,"ts":_now_iso()})

        return _flask_stream_response(gen, html=False)

    # ------ 真·流式：脚本化（仅开场白3按钮）------
    @app.route("/preset_scripted_stream", methods=["POST"])
    def preset_scripted_stream():
        """
        如果 text == OPENING_BTN_1/2/3 且设置了 PRESET_*_HTML，
        则返回脚本化内置 HTML 的真·流式；否则回落到 AI 流式。
        """
        uid = _uid()
        _ensure_user(uid)
        payload = request.get_json(force=True, silent=True) or {}
        user_text = (payload.get("text") or "").strip()
        if not user_text:
            return jsonify({"ok": False, "error": "EMPTY"}), 400

        # 选择脚本内容
        preset_html = ""
        if user_text == OPENING_BTNS[0] and PRESET_1_HTML:
            preset_html = PRESET_1_HTML
        elif user_text == OPENING_BTNS[1] and PRESET_2_HTML:
            preset_html = PRESET_2_HTML
        elif user_text == OPENING_BTNS[2] and PRESET_3_HTML:
            preset_html = PRESET_3_HTML

        ctx = sessions_store[uid]["active"]

        if preset_html:
            # 走脚本化流式（HTML 真流）
            def gen_html():
                # 先把“用户提问”写入
                ctx["messages"].append({"role":"user","content":user_text,"ts":_now_iso()})
                # 逐段/逐字流式输出 HTML
                buffer = []
                try:
                    for piece in _iter_scripted_html_stream(preset_html):
                        buffer.append(piece)
                        yield piece
                finally:
                    full_html = "".join(buffer)
                    # 写入记忆时去掉 HTML 标签，避免污染后续上下文
                    plain = _strip_html(full_html)
                    ctx["messages"].append({"role":"assistant","content":plain,"ts":_now_iso()})
            return _flask_stream_response(gen_html, html=True)

        # 否则回落到真实 AI 流式
        return send_stream()

    @app.route("/archive/new", methods=["POST"])
    def archive_new():
        uid = _uid()
        _ensure_user(uid)
        _archive_current_and_new(uid)
        return ("", 204)

    @app.route("/history", methods=["GET"])
    def history():
        uid = _uid()
        _ensure_user(uid)
        return jsonify({"ok": True, "messages": list(sessions_store[uid]["active"]["messages"])})

else:
    # -------------------- FastAPI 回退（同等能力）--------------------
    from fastapi import FastAPI, Request, Response
    from fastapi.staticfiles import StaticFiles
    from fastapi.templating import Jinja2Templates
    from fastapi.responses import StreamingResponse

    app = FastAPI()
    app.mount("/static", StaticFiles(directory="static"), name="static")
    templates = Jinja2Templates(directory="templates")

    def _uid_fast(request: Request, response: Response):
        uid = request.cookies.get("uid")
        if not uid:
            uid = str(uuid.uuid4())
            response.set_cookie("uid", uid, samesite="lax")
        return uid

    @app.get("/")
    async def index(request: Request):
        response = Response(media_type="text/html")
        uid = _uid_fast(request, response)
        _ensure_user(uid)
        data = sessions_store[uid]
        html = templates.get_template("index.html").render(
            request=request,
            opening_buttons=OPENING_BTNS,
            quick_buttons=QUICK_BTNS,
            archives=data["archives"],
            active_messages=list(data["active"]["messages"]),
            MEMORY_TURNS=MEMORY_TURNS
        )
        response.body = html.encode("utf-8")
        return response

    @app.post("/send_stream")
    async def send_stream(request: Request):
        response = Response(media_type="text/plain; charset=utf-8")
        uid = _uid_fast(request, response)
        _ensure_user(uid)
        payload = await request.json()
        user_text = (payload.get("text") or "").strip()
        if not user_text:
            return Response(status_code=400, content='{"ok":false,"error":"EMPTY"}', media_type="application/json")

        ctx = sessions_store[uid]["active"]

        def gen():
            ctx["messages"].append({"role":"user","content":user_text,"ts":_now_iso()})
            buffer = []
            client = get_openai_client()
            try:
                if client:
                    prompt_msgs = _build_prompt(ctx["messages"])
                    for delta_text in _iter_openai_stream(client, OPENAI_MODEL, prompt_msgs):
                        buffer.append(delta_text)
                        yield delta_text
                else:
                    for delta_text in _iter_echo_stream(f"（echo流）你说：{user_text}"):
                        buffer.append(delta_text)
                        yield delta_text
            finally:
                full = "".join(buffer).strip()
                ctx["messages"].append({"role":"assistant","content":full,"ts":_now_iso()})

        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
            "Content-Type": "text/plain; charset=utf-8"
        }
        return StreamingResponse(gen(), headers=headers)

    @app.post("/preset_scripted_stream")
    async def preset_scripted_stream(request: Request):
        response = Response(media_type="text/html; charset=utf-8")
        uid = _uid_fast(request, response)
        _ensure_user(uid)
        payload = await request.json()
        user_text = (payload.get("text") or "").strip()
        if not user_text:
            return Response(status_code=400, content='{"ok":false,"error":"EMPTY"}', media_type="application/json")

        preset_html = ""
        if user_text == OPENING_BTNS[0] and PRESET_1_HTML:
            preset_html = PRESET_1_HTML
        elif user_text == OPENING_BTNS[1] and PRESET_2_HTML:
            preset_html = PRESET_2_HTML
        elif user_text == OPENING_BTNS[2] and PRESET_3_HTML:
            preset_html = PRESET_3_HTML

        ctx = sessions_store[uid]["active"]

        if preset_html:
            def gen_html():
                ctx["messages"].append({"role":"user","content":user_text,"ts":_now_iso()})
                buffer = []
                try:
                    for piece in _iter_scripted_html_stream(preset_html):
                        buffer.append(piece)
                        yield piece
                finally:
                    full_html = "".join(buffer)
                    plain = _strip_html(full_html)
                    ctx["messages"].append({"role":"assistant","content":plain,"ts":_now_iso()})
            headers = {
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
                "Content-Type": "text/html; charset=utf-8"
            }
            return StreamingResponse(gen_html(), headers=headers)

        # 没脚本则回落 AI 流式
        return await send_stream(request)

if __name__ == "__main__":
    if USE_FLASK:
        app.run(host="0.0.0.0", port=PORT, debug=DEBUG)
    else:
        import uvicorn
        uvicorn.run(app, host="0.0.0.0", port=PORT, reload=DEBUG)
