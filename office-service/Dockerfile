FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

# LibreOffice 用于 Office→PDF 预览；Noto CJK 保证中文渲染；poppler 把 PDF 转 PNG
RUN apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-writer libreoffice-calc libreoffice-impress \
        fonts-noto-cjk fonts-noto-cjk-extra \
        poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r /app/requirements.txt || \
    pip install -r /app/requirements.txt

COPY app.py /app/app.py

ENV OFFICE_DATA=/data \
    OFFICE_PORT=8098 \
    HOME=/tmp

RUN mkdir -p /data/files /data/preview

EXPOSE 8098
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8098/health',timeout=4)" || exit 1

CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8098"]
