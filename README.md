# 互动小屋 · Zeabur 部署说明

## 目录结构
```
zeabur/
├── app.py               # 后端主文件（Zeabur 默认启动 python app.py）
├── main.py              # 兼容别名（若平台默认找 main.py）
├── Procfile             # web: python app.py
├── requirements.txt     # 无第三方依赖（仅标准库）
├── zbpack.json          # 指定 Python 3.11
├── .gitignore           # 排除 .env 等敏感文件
├── mobile-site/
│   └── index.html       # 前端单文件（图片已内嵌）
└── README.md
```

## 你的四个问题

### 1. 启动端口 ✅ 已改
`app.py` 末尾：
```python
port = int(os.environ.get('PORT', '8080'))
if len(sys.argv) > 1:
    port = int(sys.argv[1])  # 本地调试覆盖
ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
```
- 监听 `0.0.0.0`（Zeabur 要求）
- 端口从环境变量 `PORT` 读取，Zeabur 自动注入，不写死
- 本地未设 PORT 时默认 8080

### 2. 配置文件梳理
- **requirements.txt**：完整。本项目只用 Python 标准库（http.server、urllib、json、re、gzip 等），没有第三方依赖，所以文件里只有注释——Zeabur 用 pip 安装时不会报错，满足构建要求。
- **Dockerfile / .dockerignore**：Zeabur 纯 Python 部署**不需要**，本目录里没有。Zeabur 的 zbpack 会自动识别 requirements.txt 并用 Python 3.11 构建。老的 `hf-space/` 目录里那套 Dockerfile 留给 HF 用，与本部署无关。
- 为兼容 Zeabur 的默认启动方式，提供了 `Procfile`（web: python app.py）、`main.py` 别名、`zbpack.json`（指定 Python 3.11）。

### 3. 安全 ✅
代码全程通过 `os.getenv("DEEPSEEK_API_KEY")` 读取密钥。本目录**没有** `.env`，`.gitignore` 也排除了 `.env` / `*.env` / `config.json`，仓库里绝无明文 Key。
在 Zeabur 后台：**你的服务 → Variables → 新增 `DEEPSEEK_API_KEY` = 你的 sk- 密钥**。

### 4. 前端请求地址 ✅ 不用改
前端 `index.html` 的请求是相对路径：
```js
fetch('/api/ai', ...)      // 不是 http://192.168.1.188:8899/api/ai
fetch('/api/video', ...)
```
页面与 API 由同一个 Zeabur 服务提供（同源），相对路径自动指向 Zeabur 域名，无需修改，也没有跨域问题。

## 部署步骤
1. 把本目录（`zeabur/`）里的**全部内容**作为 Git 仓库根目录推送（不要多套一层 `zeabur/` 目录）。
2. Zeabur 控制台 → 创建 Project → Add Service → Deploy your source code → 选这个仓库。
3. 平台识别为 Python 项目，构建并启动 `python app.py`。
4. 在服务的 **Variables** 里加 `DEEPSEEK_API_KEY`。
5. 访问 Zeabur 给的域名 `https://<服务名>.zeabur.app`，验证 `/api/status` 返回 `{"ai": true, "model": "deepseek-chat"}`。

## 本地运行
```bash
python app.py             # 默认 8080
PORT=9000 python app.py   # 指定端口
python app.py 8899        # 命令行覆盖
```
本地密钥来源：项目根目录 `.env`（父目录）或系统环境变量 `DEEPSEEK_API_KEY`。
