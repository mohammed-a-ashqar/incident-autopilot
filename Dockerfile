FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY autopilot ./autopilot
COPY config.yaml .
EXPOSE 9095
CMD ["uvicorn", "autopilot.app:app", "--host", "0.0.0.0", "--port", "9095"]
