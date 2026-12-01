FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt requirements.lock ./
# requirements.lock pins every package (direct and indirect) to the versions that were tested.
RUN pip install --no-cache-dir -r requirements.txt -c requirements.lock
COPY app ./app
RUN useradd --create-home --shell /usr/sbin/nologin appuser
USER appuser
EXPOSE 8113
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8113/health', timeout=5).status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8113"]
