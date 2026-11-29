FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY comun ./comun
COPY river ./river
COPY evolution ./evolution
USER nobody
ENV PYTHONUNBUFFERED=1
