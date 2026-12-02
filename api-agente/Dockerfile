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

COPY main.py rotas.py schemas.py catalogo.py pedidos.py db.py seed.py schema.sql transcricao.py prompt.txt ./

# Banco SQLite em /data. Monte um volume nesse caminho para os pedidos sobreviverem ao container.
ENV DB_PATH=/data/anotaai.db
RUN useradd --system --no-create-home app && mkdir /data && chown app /data
USER app
VOLUME /data

EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
