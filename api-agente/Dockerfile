FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Embute o modelo Whisper (cerca de 500 MB) para a primeira transcrição não precisar baixar nada.
ARG WHISPER_SIZE=small
ENV WHISPER_MODEL=/models/${WHISPER_SIZE}
COPY baixar_modelo.py .
RUN python baixar_modelo.py ${WHISPER_SIZE} ${WHISPER_MODEL}

COPY main.py schemas.py transcricao.py prompt.txt ./

RUN useradd --system --no-create-home app
USER app

EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
