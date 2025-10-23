const chatScroll = document.getElementById('chat-scroll');
const inputEl = document.getElementById('user-input');
const sendBtn = document.getElementById('send-btn');
const newChatBtn = document.getElementById('new-chat-btn');

// 添加聊天消息到界面
function appendMsg(role, text){
  const wrap = document.createElement('div');
  wrap.className = 'msg ' + (role === 'user' ? 'user' : 'bot');

  const avatar = document.createElement('div');
  avatar.className = 'avatar';
  avatar.textContent = role === 'user' ? '我' : 'AI';

  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  if (role === 'bot' && /<[^>]+>/.test(text)) {
    bubble.innerHTML = text;
  } else {
    bubble.textContent = text;
  }

  if (role === 'user') {
    wrap.appendChild(bubble);
    wrap.appendChild(avatar);
  } else {
    wrap.appendChild(avatar);
    wrap.appendChild(bubble);
  }

  chatScroll.appendChild(wrap);
  chatScroll.scrollTop = chatScroll.scrollHeight + 120;
  return {wrap, bubble};
}

// =============== 通用函数：AI流式文本 ===============
async function streamToBubble(url, body, bubbleEl, asHTML = false) {
  const res = await fetch(url, {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify(body || {})
  });

  if (!res.ok) {
    const t = await res.text();
    throw new Error(t || res.statusText);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder('utf-8');
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    if (value) {
      const chunk = decoder.decode(value, { stream: true });
      if (asHTML) {
        bubbleEl.innerHTML += chunk;
      } else {
        bubbleEl.textContent += chunk;
      }
      chatScroll.scrollTop = chatScroll.scrollHeight + 120;
    }
  }
}

// =============== 新增函数：脚本化HTML流式 ===============
async function streamScriptedHTML(url, body, bubbleEl) {
  const res = await fetch(url, {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify(body || {})
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(t || res.statusText);
  }

  // 创建容器避免 innerHTML += 重解析
  let container = document.createElement('div');
  container.className = 'html-bubble-body';
  bubbleEl.appendChild(container);

  const reader = res.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let opened = false;

  const FLUSH = () => {
    if (!buffer) return;
    let safeIdx = -1;
    const lastGt = buffer.lastIndexOf('>');
    const lastLt = buffer.lastIndexOf('<');
    if (lastGt > lastLt) safeIdx = lastGt + 1;
    if (safeIdx < 0) {
      const m = buffer.match(/([.?!][”"]?\s)$/);
      if (m) safeIdx = buffer.lastIndexOf(m[0]) + m[0].length;
    }
    if (safeIdx > 0) {
      const chunk = buffer.slice(0, safeIdx);
      buffer = buffer.slice(safeIdx);
      if (!opened) {
        const firstGt = chunk.indexOf('>');
        const firstLt = chunk.indexOf('<');
        if (firstLt === 0 && firstGt > 0) opened = true;
      }
      container.insertAdjacentHTML('beforeend', chunk);
      chatScroll.scrollTop = chatScroll.scrollHeight + 120;
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    const text = decoder.decode(value, { stream: true });
    buffer += text;
    FLUSH();
  }

  if (buffer) {
    container.insertAdjacentHTML('beforeend', buffer);
  }
}

// =============== 发送文本（AI流式） ===============
async function sendTextStream(text) {
  if (!text.trim()) return;
  appendMsg('user', text);
  inputEl.value = '';

  const wrap = document.createElement('div');
  wrap.className = 'msg bot';
  const avatar = document.createElement('div');
  avatar.className = 'avatar';
  avatar.textContent = 'AI';
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  wrap.appendChild(avatar);
  wrap.appendChild(bubble);
  chatScroll.appendChild(wrap);
  chatScroll.scrollTop = chatScroll.scrollHeight + 120;

  try {
    await streamToBubble('/send_stream', { text }, bubble, false);
  } catch (err) {
    bubble.textContent = '发送失败：' + err.message;
  }
}

// =============== 按钮/快捷输入事件 ===============
sendBtn?.addEventListener('click', () => {
  const text = inputEl.value;
  sendTextStream(text);
});
inputEl?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    const text = inputEl.value;
    sendTextStream(text);
  }
});

// 处理所有按钮（开场白/快捷）
document.addEventListener('click', async (e) => {
  const btn = e.target.closest('.chip');
  if (!btn) return;
  const text = btn.getAttribute('data-text') || btn.textContent || '';
  if (!text.trim()) return;

  appendMsg('user', text);

  const wrap = document.createElement('div');
  wrap.className = 'msg bot';
  const avatar = document.createElement('div');
  avatar.className = 'avatar';
  avatar.textContent = 'AI';
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  wrap.appendChild(avatar);
  wrap.appendChild(bubble);
  chatScroll.appendChild(wrap);
  chatScroll.scrollTop = chatScroll.scrollHeight + 120;

  try {
    const withinPresetRow = !!btn.closest('.preset-row');
    if (withinPresetRow) {
      // ✅ 开场白3按钮 → 脚本化HTML真流（富文本支持）
      await streamScriptedHTML('/preset_scripted_stream', { text }, bubble);
    } else {
      // ✅ 其他按钮 → 真实AI流式
      await streamToBubble('/send_stream', { text }, bubble, false);
    }
  } catch (err) {
    bubble.textContent = '发送失败：' + err.message;
  }
});

// =============== 新建会话按钮 ===============
newChatBtn?.addEventListener('click', async () => {
  try {
    await fetch('/archive/new', { method: 'POST' });
    location.reload();
  } catch (_) {}
});
