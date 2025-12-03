FROM python:3.9-slim

WORKDIR /app

RUN pip install --no-cache-dir \
    wyoming \
    nvidia-riva-client \
    setuptools

COPY wyoming_riva.py /app/

ENTRYPOINT ["python3", "/app/wyoming_riva.py"]
