"""Baixa o modelo faster-whisper para uma pasta (usado no build do Docker).

Uso: python baixar_modelo.py large-v3 /models/large-v3

Baixa todos os arquivos do repositório Systran/faster-whisper-<tamanho>, porque a lista muda
entre os modelos (o large-v3 tem vocabulary.json e preprocessor_config.json).
"""
import json
import sys
import urllib.request
from pathlib import Path

IGNORAR = {".gitattributes", "README.md"}


def baixar(tamanho: str, destino: Path) -> None:
    destino.mkdir(parents=True, exist_ok=True)
    repo = f"Systran/faster-whisper-{tamanho}"
    with urllib.request.urlopen(f"https://huggingface.co/api/models/{repo}", timeout=120) as resposta:
        arquivos = [a["rfilename"] for a in json.load(resposta)["siblings"] if a["rfilename"] not in IGNORAR]
    for nome in arquivos:
        with urllib.request.urlopen(f"https://huggingface.co/{repo}/resolve/main/{nome}", timeout=120) as resposta:
            esperado = int(resposta.headers.get("Content-Length", 0))
            with open(destino / nome, "wb") as arquivo:
                while bloco := resposta.read(1 << 20):
                    arquivo.write(bloco)
        if esperado and (destino / nome).stat().st_size != esperado:
            raise SystemExit(f"Download incompleto: {nome}")
        print(f"ok {nome}", flush=True)


if __name__ == "__main__":
    baixar(sys.argv[1], Path(sys.argv[2]))
