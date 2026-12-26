# 交付镜像：最终环境不放 Python 源码，只放打包后的运行程序。
FROM python:3.12-slim AS builder

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt pyinstaller==6.11.1

COPY backend ./backend
COPY frontend ./frontend
COPY run.py .

RUN pyinstaller --noconfirm --clean --onedir --name travel_agent \
    --add-data "frontend:frontend" \
    --add-data "backend/prompts:backend/prompts" \
    --hidden-import uvicorn.logging \
    --hidden-import uvicorn.loops.auto \
    --hidden-import uvicorn.protocols.http.auto \
    --hidden-import uvicorn.protocols.websockets.auto \
    --hidden-import uvicorn.lifespan.on \
    run.py

FROM debian:bookworm-slim

WORKDIR /app
ENV APP_HOST=0.0.0.0
ENV APP_PORT=8000
ENV DATA_DIR=/app/data

COPY --from=builder /app/dist/travel_agent /app
RUN mkdir -p /app/data
EXPOSE 8000
CMD ["/app/travel_agent"]
