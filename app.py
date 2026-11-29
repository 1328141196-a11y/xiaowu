# -*- coding: utf-8 -*-
"""互动小屋后端：静态托管 + DeepSeek AI 代理 + 视频链接文本抓取。
API Key 从环境变量 DEEPSEEK_API_KEY 读取（由项目根目录 .env 提供），
前端与手机均不可见，.env 已加入 .gitignore。"""
import os, json, re, html, gzip, zlib, urllib.request, urllib.error
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse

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

        if path == '/api/ai':
            key = os.getenv('DEEPSEEK_API_KEY', '')
            if not key:
                return self._json({'error': '服务端尚未配置 DEEPSEEK_API_KEY 环境变量'}, 500)
            messages = data.get('messages') or []
            payload = json.dumps({
                'model': DEEPSEEK_MODEL, 'messages': messages, 'temperature': 0.3
            }).encode('utf-8')
            req = urllib.request.Request(DEEPSEEK_URL, data=payload, headers={
                'Content-Type': 'application/json',
                'Authorization': 'Bearer ' + key,
            }, method='POST')
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    res = json.loads(r.read().decode('utf-8'))
            except urllib.error.HTTPError as e:
                detail = e.read().decode('utf-8', 'ignore')[:500]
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
