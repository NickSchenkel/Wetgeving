FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data TZ=Europe/Amsterdam
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static

RUN useradd --create-home --uid 1000 wet && mkdir -p /data && chown wet /data
USER wet
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=5m --timeout=10s CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/api/status', timeout=5)" || exit 1
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
