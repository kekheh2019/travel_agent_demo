# 给别人服务器部署

这台电脑如果 Docker 起不来，就到一台能用 Docker 的 Linux 机器上打包。给对方时只给镜像，不给源码。

整体分三步：

1. 你自己先把代码放到 GitHub
2. 在一台 Linux 机器上打成镜像，并导出
3. 把镜像文件交给对方，对方在自己的服务器上启动

## 一、你这边先准备镜像

找一台已经安装 Docker 的 Linux 机器。可以是你自己的服务器，不要直接在对方服务器上放源码。

```bash
# 1. 安装 Docker 后，确认能用
docker --version

# 2. 取出代码。这里用你自己的 GitHub 仓库
git clone git@github.com:kekheh2019/travel_agent_demo.git
cd travel_agent_demo

# 3. 打包镜像。这一步会生成不带 .py 源码的运行包
docker build -t travel-agent-demo:latest .

# 4. 导出成一个文件，后面只把这个文件给对方
docker save -o travel-agent-demo.tar travel-agent-demo:latest
```

打好后，你手里会有 `travel-agent-demo.tar`。把这个文件发给对方即可。

## 二、对方服务器怎么部署

对方服务器需要：

- Linux
- 已安装 Docker
- 自己的百炼 API Key
- 你给的 `travel-agent-demo.tar`

把镜像文件放到服务器后执行：

```bash
# 1. 导入镜像
docker load -i travel-agent-demo.tar

# 2. 启动。把 API Key 换成对方自己的
docker run -d --name travel-agent-demo -p 8000:8000 \
  -e LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1 \
  -e LLM_API_KEY=对方自己的API Key \
  -e LLM_MODEL=qwen-plus \
  -v travel_agent_data:/app/data \
  --restart unless-stopped \
  travel-agent-demo:latest
```

然后浏览器打开：

```text
http://对方服务器IP:8000
```

如果打不开，先检查服务器防火墙或安全组有没有放开 8000 端口。

## 三、注意

- 给对方时只给 `travel-agent-demo.tar`
- 不要把项目源码、`.env`、GitHub 仓库权限一起给对方
- Key 由对方自己填，不要写进镜像
- 建议保留 `travel_agent_data` 这个数据卷，这样重启后对话还在

## 镜像里有什么

- 没有 `.py` 源码文件
- Python 业务逻辑已经打成可运行程序
- 网页必须发给浏览器，所以打开网站后仍能看到页面脚本
