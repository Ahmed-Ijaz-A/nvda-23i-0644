# Purpose: single pinned Python image for app, training and tests.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
COPY mock_market ./mock_market
COPY tests ./tests
COPY scripts/replay_score.py ./scripts/replay_score.py
CMD ["uvicorn", "src.serving.app:app", "--host", "0.0.0.0", "--port", "8000"]
