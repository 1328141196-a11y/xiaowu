# 兼容 Zeabur 默认启动命令 python main.py
from app import *  # noqa: F401,F403
from app import Handler, SITE
import os
from http.server import ThreadingHTTPServer

if __name__ == '__main__':
    port = int(os.environ.get('PORT', '8080'))
    print('serving %s at 0.0.0.0:%d (main.py)' % (SITE, port), flush=True)
    ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
