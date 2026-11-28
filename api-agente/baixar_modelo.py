"""Baixa o modelo faster-whisper para uma pasta (usado no build do Docker).

Uso: python baixar_modelo.py small /models/small
"""
import sys
import urllib.request
from pathlib import Path

ARQUIVOS = ["config.json", "tokenizer.json", "vocabulary.txt", "model.bin"]


def baixar(tamanho: str, destino: Path) -> None:
    destino.mkdir(parents=True, exist_ok=True)
    base = f"https://huggingface.co/Systran/faster-whisper-{tamanho}/resolve/main"
    for nome in ARQUIVOS:
        with urllib.request.urlopen(f"{base}/{nome}", timeout=120) as resposta:
            esperado = int(resposta.headers.get("Content-Length", 0))
            with open(destino / nome, "wb") as arquivo:
                while bloco := resposta.read(1 << 20):
                    arquivo.write(bloco)
        if esperado and (destino / nome).stat().st_size != esperado:
            raise SystemExit(f"Download incompleto: {nome}")
        print(f"ok {nome}", flush=True)


if __name__ == "__main__":
    baixar(sys.argv[1], Path(sys.argv[2]))
