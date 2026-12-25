FROM python:3.14-slim

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app app
COPY target_api target_api
RUN useradd --create-home agent && mkdir -p data workspace && chown -R agent data workspace
USER agent

EXPOSE 8000
# Hosting services choose the port with PORT. Runs live in memory, so there must be only one worker.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
