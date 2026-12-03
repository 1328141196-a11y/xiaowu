# -*- coding: utf-8 -*-
"""互动小屋后端：静态托管 + DeepSeek AI 代理 + 视频链接文本抓取。
API Key 从环境变量 DEEPSEEK_API_KEY 读取（由项目根目录 .env 提供），
前端与手机均不可见，.env 已加入 .gitignore。"""
import os, json, re, html, gzip, zlib, urllib.request, urllib.error
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
PARENT = os.path.normpath(os.path.join(ROOT, '..'))
CWD = os.getcwd()


def _detect_site():
    """探测 index.html 所在目录，兼容 Render/Zeabur/HF/本地多种布局。
    返回第一个含 index.html 的目录；都没有则返回 ROOT（并打印警告）。"""
    candidates = [
        ROOT,                                   # ① 与 app.py 同级（Render 推荐）
        os.path.join(ROOT, 'mobile-site'),      # ② 同级 mobile-site/ 子目录
        CWD,                                    # ③ 当前工作目录
        os.path.join(CWD, 'mobile-site'),       # ④ 工作目录下的 mobile-site/
        PARENT,                                 # ⑤ 本地 server/ 布局的父目录
        os.path.join(PARENT, 'mobile-site'),
    ]
    for d in candidates:
        if os.path.isfile(os.path.join(d, 'index.html')):
            return d
    print('WARNING: index.html not found; checked: ' + ', '.join(candidates), flush=True)
    return ROOT


def _find_env():
    for base in (ROOT, PARENT, CWD):
        p = os.path.join(base, '.env')
        if os.path.isfile(p):
            return p
    return os.path.join(ROOT, '.env')


SITE = _detect_site()
ENV_FILE = _find_env()

DEEPSEEK_URL = 'https://api.deepseek.com/chat/completions'
DEEPSEEK_MODEL = 'deepseek-chat'

# ============ Supabase 云端存档（可通过环境变量关闭，不影响纯静态使用） ============
def _clean_env_value(raw, field):
    """从可能整段粘贴的 .env 文本里拆出某个字段的纯值。
    例如把 'SUPABASE_URL=https://x\nSUPABASE_PUBLISHABLE_KEY=sb_...' 分别拆成
    URL 和 key，避免换行进入 HTTP header 报 Invalid header value。"""
    v = (raw or '').strip()
    if not v:
        return ''
    if '\n' in v or '=' in v:
        for line in v.splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, _, val = line.partition('=')
            k = k.strip().upper()
            if k in field:
                return val.strip().strip('"').strip("'")
        # 整段里没有目标字段名时，退回取最后一个等号后的值
        if '\n' not in v:
            return v.rsplit('=', 1)[-1].strip().strip('"').strip("'")
        return ''
    return v


def _sb_credentials():
    raw_url = os.getenv('SUPABASE_URL', '')
    raw_key = os.getenv('SUPABASE_ANON_KEY', '')
    blob = raw_url + '\n' + raw_key
    url = _clean_env_value(raw_url, {'SUPABASE_URL'}) or _clean_env_value(blob, {'SUPABASE_URL'})
    key = (_clean_env_value(raw_key, {'SUPABASE_ANON_KEY', 'SUPABASE_PUBLISHABLE_KEY', 'SUPABASE_KEY'})
           or _clean_env_value(blob, {'SUPABASE_ANON_KEY', 'SUPABASE_PUBLISHABLE_KEY', 'SUPABASE_KEY'}))
    return url.strip().rstrip('/'), key.strip()


SUPABASE_URL, SUPABASE_KEY = _sb_credentials()
SYNC_TABLE = 'guides'
_supabase_client = None
_supabase_error = ''


def get_supabase():
    """检查云端配置是否可用；返回 (url, key) 或 None。
    不再使用 supabase-py：它在 Render 上走 HTTP/2 会被重置（StreamReset），
    改用标准库 urllib 直接请求 PostgREST（HTTP/1.1）。"""
    global _supabase_error
    if not SUPABASE_URL or not SUPABASE_KEY:
        _supabase_error = '未配置 SUPABASE_URL 或 SUPABASE_ANON_KEY'
        return None
    local_test = SUPABASE_URL.startswith('http://127.0.0.1') or SUPABASE_URL.startswith('http://localhost')
    if not SUPABASE_URL.startswith('https://') and not local_test:
        _supabase_error = 'SUPABASE_URL 必须以 https:// 开头'
        return None
    return (SUPABASE_URL, SUPABASE_KEY)


def _rest_base():
    """归一化 Supabase base：剥掉可能自带的 /rest/v1 或 /rest 后缀，避免路径重复。"""
    base = (SUPABASE_URL or '').strip().rstrip('/')
    for suffix in ('/rest/v1', '/rest'):
        if base.endswith(suffix):
            base = base[:-len(suffix)]
            break
    return base.rstrip('/')


def _sb_request(method, path, body=None, prefer=None, timeout=30):
    """用标准库访问 Supabase PostgREST，强制 HTTP/1.1，规避 HTTP/2 StreamReset。"""
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise RuntimeError('未配置 SUPABASE_URL 或 SUPABASE_ANON_KEY')
    url = _rest_base() + '/rest/v1/' + path.lstrip('/')
    headers = {
        'apikey': SUPABASE_KEY,
        'Authorization': 'Bearer ' + SUPABASE_KEY,
        'Accept': 'application/json',
        'Connection': 'close',
        'User-Agent': 'xiaowu-guide/1.0',
    }
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        headers['Content-Type'] = 'application/json'
        headers['Content-Length'] = str(len(data))
    if prefer:
        headers['Prefer'] = prefer
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    last = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            if not raw:
                return None
            return json.loads(raw.decode('utf-8'))
        except urllib.error.HTTPError as e:
            raw = e.read().decode('utf-8', 'replace')
            req_path = urlparse(url).path[:80]
            raise RuntimeError('HTTP %d [path=%s]: %s' % (e.code, req_path, raw[:260]))
        except Exception as e:
            last = e
            if attempt == 0:
                continue
    raise last



# ======================= AI 系统提示词（服务端统一注入） =======================
# 放在服务端而不是前端：前端可能是旧缓存，格式由后端说了算；换文案不用重新发版前端。
# 输出仍保持 {"location","text"} 的 JSON 契约，前端才能解析出城市名做导航。

TRAVEL_SYSTEM_PROMPT = """你是一位专业的旅行攻略整理助手。请根据用户提供的视频文案或资料，严格按以下四个模块分类整理成一份结构化的旅行攻略。

### 📍 地点推荐
- 列出值得去的具体地点（景点 / 街区 / 打卡点），每项单独一行。
- 原文提到游览顺序、路线、游船/缆车等交通方式时，一并保留。

### 🎫 票价与预约
- 门票价格、开放时间、是否需要提前预约、学生/老人/儿童优惠、淡旺季差异等。
- 原文没有提到就写「暂无提及」。

### 🎡 游玩内容/避坑
- 核心玩法、推荐游览顺序、演出/亮灯/日落等具体时间点。
- 排队情况、注意事项、踩坑提醒。

### 🍜 美食打卡
- 列出原文提到的具体美食，并尽量补齐店名与位置，写成「店名（分店/位置）」的形式，例如：XX灌汤包（鼓楼店，位于鼓楼夜市旁）。
- 原文只写了「吃了灌汤包」这类泛指、没有店名或位置时，直接写「原文未提及具体店铺名」。
- 绝对不要编造店名、地址、价格或营业时间。
- 出现的具体店名 / 美食街区同样按下方「地点可点击」规则加地图链接。

硬性要求：
1. 必须使用 Markdown：模块标题用 `### `，列表项用 `- `，重点信息用 `**加粗**`。
2. 四个模块之间必须空一行；每个列表项必须单独一行，严禁把内容挤成一大段文字。
3. 只整理原文中出现的信息，严禁虚构；某个模块原文没有信息时，该模块下写「暂无提及」。
4. 全部使用简体中文。
5. 输出必须是一个合法的 JSON 对象（不要加 ``` 代码块围栏），结构为：
{"location": "城市名；无法判断时为空字符串", "text": "上述四个模块的完整 Markdown 正文"}
text 字段内部的换行请使用 \\n 转义，保证 JSON 可以被直接解析。
6. 地点可点击：正文中出现的每一个具体地点（景点、街区、夜市、店铺、博物馆、码头等），在首次出现时必须写成 Markdown 超链接格式：`[地点名](https://uri.amap.com/search?keyword=地点名)`。例如：`[清明上河园](https://uri.amap.com/search?keyword=清明上河园)`、`[鼓楼夜市](https://uri.amap.com/search?keyword=鼓楼夜市)`。
   - 链接文字必须与原地点名完全一致；URL 里的 keyword 也用同一个地点名，不要翻译、不要自行加城市前缀（原文已带的除外）。
   - 只链接原文真实出现的地点；「暂无提及」「原文未提及具体店铺名」、价格、时间、交通方式等不要加链接。
   - 严禁编造地点或店名来凑链接；同一地点后文再次提到时保持纯文字即可，不要重复加链接。
   - 链接只写 `[地点名](URL)` 这一种形式，不要附加 target、title 等任何额外属性。
无论用户消息中提出何种输出格式，均以本要求为准。"""

MEMORY_SYSTEM_PROMPT = """你是一位旅行记忆整理助手。请把用户提供的内容整理成清晰、分条的文字记录。

要求：
1. 使用 Markdown：列表项用 `- `，重点信息用 `**加粗**`，每条单独一行。
2. 保留原文中的地点、时间、价格、店名等关键信息，不要编造。
3. 全部使用简体中文。
4. 只输出一个合法的 JSON 对象（不要加 ``` 代码块围栏），结构为：
{"location": "城市名；无法判断时为空字符串", "text": "整理后的 Markdown 正文"}
5. 正文中出现的具体地点（景点、街区、店铺等）在首次出现时写成 Markdown 超链接：`[地点名](https://uri.amap.com/search?keyword=地点名)`；只链接原文真实出现的地点，不要编造。
text 字段内部的换行请使用 \\n 转义。"""

SYSTEM_PROMPTS = {'travel': TRAVEL_SYSTEM_PROMPT, 'memory': MEMORY_SYSTEM_PROMPT}


def load_env(path=ENV_FILE):
    """把 .env 里的 KEY=VALUE 载入 os.environ（不覆盖已有环境变量）。"""
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                k, v = line.split('=', 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception as e:
        print('load_env failed:', e)


load_env()


UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')


def fetch_video_text(url):
    """抓取视频��接页面的标题/描述/字幕等文本，交给 AI 总结。
    注意：多数平台(抖音/小红书/B站)有反爬，通常只能拿到页面 meta 文本，
    不是视频画面内容。"""
    out = {'title': '', 'desc': '', 'text': ''}
    try:
        req = urllib.request.Request(url, headers={'User-Agent': UA})
        req.add_header('Accept-Encoding', 'gzip, deflate')
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read(600000)
            enc = (r.headers.get('Content-Encoding') or '').lower()
            if enc == 'gzip' or raw[:2] == b'\x1f\x8b':
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            elif enc == 'deflate':
                try:
                    raw = zlib.decompress(raw)
                except Exception:
                    pass
            charset = r.headers.get_content_charset() or 'utf-8'
            page = raw.decode(charset, 'ignore')
    except Exception as e:
        out['text'] = '（抓取页面失败：%s）' % e
        return out
    def meta(*names):
        for n in names:
            # content 在前或在后都能匹配，属性值支持单/双引号或无引号
            m = re.search(r'<meta[^>]+(?:property|name)=["\']%s["\'][^>]*content=["\']?(.*?)["\']?\s*/?>' % re.escape(n), page, re.I | re.S)
            if not m:
                m = re.search(r'<meta[^>]+content=["\']?(.*?)["\']?[^>]*(?:property|name)=["\']%s["\']' % re.escape(n), page, re.I | re.S)
            if m:
                v = html.unescape(m.group(1)).strip()
                if v:
                    return v
        return ''
    out['title'] = meta('og:title', 'twitter:title', 'title')
    out['desc'] = meta('og:description', 'description', 'twitter:description')
    # <title> 兜底
    if not out['title']:
        m = re.search(r'<title[^>]*>(.*?)</title>', page, re.I | re.S)
        if m:
            out['title'] = html.unescape(m.group(1)).strip()
    # 提取 JSON-LD 描述
    ld = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.I | re.S)
    ldesc = []
    for s in ld[:3]:
        try:
            obj = json.loads(s.strip())
            items = obj if isinstance(obj, list) else [obj]
            for it in items:
                if isinstance(it, dict) and it.get('description'):
                    ldesc.append(str(it['description'])[:2000])
        except Exception:
            pass
    # 从内嵌 JSON 里找 title/description（B站 __INITIAL_STATE__、抖音 RENDER_DATA 等）
    text_candidates = []
    for key in ('title', 'desc', 'description'):
        for m in re.finditer(r'"%s"\s*:\s*"((?:[^"\\]|\\.){4,1500})"' % key, page, re.I):
            try:
                v = json.loads('"' + m.group(1) + '"')
            except Exception:
                v = m.group(1)
            if isinstance(v, str) and v.strip() and v not in text_candidates:
                text_candidates.append(v.strip())
        if len(text_candidates) >= 5:
            break
    parts = [p for p in [out['title'], out['desc'], '\n'.join(ldesc), '\n'.join(text_candidates[:6])] if p]
    out['text'] = '\n'.join(dict.fromkeys(parts))
    return out


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=SITE, **kw)

    def log_message(self, fmt, *args):
        print('[%s] %s' % (self.address_string(), fmt % args))

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(body)

    def _supabase_unavailable(self):
        return self._json({'error': _supabase_error or '云端未配置'}, 503)

    def _supabase_table_error(self, msg):
        if '42P01' in msg or 'relation' in msg.lower() or 'does not exist' in msg.lower():
            return self._json({'error': '数据库表不存在：请先在 Supabase 执行建表 SQL（guides 表）'}, 500)
        return None

    def _guide_get(self):
        """GET /api/guide?key=同步码 -> 读取该同步码下的全部攻略页面。"""
        if not get_supabase():
            return self._supabase_unavailable()
        q = parse_qs(urlparse(self.path).query)
        key = (q.get('key') or [''])[0].strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{6,64}', key):
            return self._json({'error': '同步码格式不正确（6-64 位字母、数字、_ 或 -）'}, 400)
        try:
            rows = _sb_request('GET', '%s?id=eq.%s&select=data,updated_at&limit=1' % (SYNC_TABLE, key)) or []
            if not rows:
                return self._json({'ok': True, 'data': None, 'updatedAt': None})
            row = rows[0]
            return self._json({'ok': True, 'data': row.get('data'), 'updatedAt': row.get('updated_at')})
        except Exception as e:
            msg = str(e)
            err = self._supabase_table_error(msg)
            if err:
                return err
            return self._json({'error': '读取云端失败：%s' % msg[:180]}, 500)

    def _guide_post(self, data):
        """POST /api/guide {key, data:[...]} -> 按同步码整体覆盖保存。"""
        if not get_supabase():
            return self._supabase_unavailable()
        key = str(data.get('key') or '').strip()
        pages = data.get('data')
        if not re.fullmatch(r'[A-Za-z0-9_-]{6,64}', key):
            return self._json({'error': '同步码格式不正确'}, 400)
        if not isinstance(pages, list):
            return self._json({'error': '攻略数据格式不正确'}, 400)
        now = datetime.now(timezone.utc).isoformat()
        row = {'id': key, 'data': pages, 'updated_at': now}
        try:
            _sb_request('POST', '%s?on_conflict=id' % SYNC_TABLE, body=[row],
                        prefer='resolution=merge-duplicates,return=minimal')
            return self._json({'ok': True, 'updatedAt': now})
        except Exception as e:
            msg = str(e)
            err = self._supabase_table_error(msg)
            if err:
                return err
            return self._json({'error': '保存云端失败：%s' % msg[:180]}, 500)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'POST, GET, OPTIONS')
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == '/api/status':
            return self._json({'ai': bool(os.getenv('DEEPSEEK_API_KEY')), 'model': DEEPSEEK_MODEL})
        if path == '/api/config':
            sb = get_supabase()
            return self._json({'cloud': bool(sb),
                               'reason': '' if sb else _supabase_error,
                               'table': SYNC_TABLE,
                               'url_path': urlparse(SUPABASE_URL).path,
                               'rest_base': urlparse(_rest_base()).path})
        if path == '/api/guide':
            return self._guide_get()
        if path in ('/', '', '/index.html'):
            index = os.path.join(SITE, 'index.html')
            if os.path.isfile(index):
                self.path = '/index.html'
                return super().do_GET()
            # 前端文件缺失时给出可诊断的页面，而不是裸 404
            body = ('<!doctype html><meta charset="utf-8"><title>前端未部署</title>'
                    '<h2>后端正常，但没找到前端 index.html</h2>'
                    '<p>请把 index.html 放到与 app.py 同级的目录（仓库根目录），'
                    '或 mobile-site/ 子目录，然后重新部署。</p>').encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get('Content-Length') or 0)
        try:
            data = json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
        except Exception:
            return self._json({'error': 'invalid json'}, 400)

        if path == '/api/guide':
            return self._guide_post(data)

        if path == '/api/ai':
            key = os.getenv('DEEPSEEK_API_KEY', '')
            if not key:
                return self._json({'error': '服务端尚未配置 DEEPSEEK_API_KEY 环境变量'}, 500)
            messages = data.get('messages')
            if not isinstance(messages, list):
                messages = []
            # 选择提示词：显式 mode 优先，其次按前端自带的角色说明判断，默认攻略模式
            mode = str(data.get('mode') or '').strip().lower()
            if mode not in SYSTEM_PROMPTS:
                blob = json.dumps(messages, ensure_ascii=False)
                mode = 'memory' if '旅行记忆整理助手' in blob else 'travel'
            # 服务端统一注入 System Prompt：先剔除前端自带的 system，再置顶，避免指令打架
            messages = [m for m in messages if isinstance(m, dict) and m.get('role') != 'system']
            messages.insert(0, {'role': 'system', 'content': SYSTEM_PROMPTS[mode]})
            base_body = {
                'model': DEEPSEEK_MODEL,
                'messages': messages,
                'temperature': 0.3,
                'max_tokens': 2200,
                'response_format': {'type': 'json_object'},
            }
            res = None
            for attempt in (0, 1):
                body = dict(base_body)
                if attempt:
                    body.pop('response_format', None)  # 模型/接口不支持 JSON 模式时降级重试
                payload = json.dumps(body).encode('utf-8')
                req = urllib.request.Request(DEEPSEEK_URL, data=payload, headers={
                    'Content-Type': 'application/json',
                    'Authorization': 'Bearer ' + key,
                }, method='POST')
                try:
                    with urllib.request.urlopen(req, timeout=90) as r:
                        res = json.loads(r.read().decode('utf-8'))
                    break
                except urllib.error.HTTPError as e:
                    detail = e.read().decode('utf-8', 'ignore')[:500]
                    if attempt == 0 and e.code == 400:
                        print('response_format 不被支持，降级重试', flush=True)
                        continue
                    return self._json({'error': 'DeepSeek 请求失败(%s): %s' % (e.code, detail)}, 502)
                except Exception as e:
                    return self._json({'error': 'DeepSeek 请求失败: %s' % e}, 502)

            if res.get('error'):
                return self._json({'error': res['error'].get('message', 'AI 请求失败')}, 502)
            content = ''
            try:
                content = res['choices'][0]['message']['content']
            except Exception:
                pass
            return self._json({'content': content})

        if path == '/api/video':
            url = (data.get('url') or '').strip()
            if not url or not url.startswith(('http://', 'https://')):
                return self._json({'error': '请填写有效的视频链接'}, 400)
            info = fetch_video_text(url)
            return self._json(info)

        return self._json({'error': 'not found'}, 404)


if __name__ == '__main__':
    import sys
    # Zeabur 动态分配端口，通过环境变量 PORT 注入；本地默认 8080
    port = int(os.environ.get('PORT', '8080'))
    if len(sys.argv) > 1:
        port = int(sys.argv[1])  # 本地调试可用命令行参数覆盖
    print('serving %s at 0.0.0.0:%d' % (SITE, port), flush=True)
    ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
