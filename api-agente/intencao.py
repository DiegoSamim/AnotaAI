"""Intenção dita no começo do áudio: "Pedido, ..." ou "Reposição de ...".

Só vale se a palavra vier nas duas primeiras posições; no meio da frase ("faz o pedido do cliente")
ela não decide nada. Sem a palavra, quem classifica é o Gemini, como antes.

"Reposição" (ou "repor", "comprar") é uma compra ainda não feita (pendente); "compra" ou "comprei" é uma compra
concluída. As duas são despesas, em momentos diferentes.
"""
import difflib
import re

from catalogo import normalizar

PALAVRAS = {
    "pedido": "registrar_pedido",
    "pedidos": "registrar_pedido",
    "reposicao": "enviar_reposicao",
    "repor": "enviar_reposicao",
    "comprar": "enviar_reposicao",
    "compra": "registrar_compra",
    "compras": "registrar_compra",
    "comprei": "registrar_compra",
    "comprado": "registrar_compra",
    "comprada": "registrar_compra",
}
ARTIGOS = {"novo", "nova", "um", "uma"}
_PALAVRA = re.compile(r"^[\W_]*(\w+)[\W_]*(.*)$", re.DOTALL)


def _quase(palavra: str) -> str | None:
    """O Whisper às vezes estraga a primeira letra ("Edido"). Aceita um erro pequeno de grafia."""
    parecidas = difflib.get_close_matches(palavra, PALAVRAS, n=1, cutoff=0.85)
    return PALAVRAS[parecidas[0]] if parecidas else None


def detectar(texto: str) -> tuple[str | None, str]:
    """Devolve (ação, texto sem a palavra inicial). Sem a palavra: (None, texto como veio)."""
    restante = texto
    for _ in range(2):
        achado = _PALAVRA.match(restante)
        if not achado:
            break
        palavra, depois = achado.group(1), achado.group(2)
        acao = PALAVRAS.get(normalizar(palavra)) or _quase(normalizar(palavra))
        if acao:
            return acao, depois.strip() or texto
        if normalizar(palavra) not in ARTIGOS:
            break
        restante = depois
    return None, texto
