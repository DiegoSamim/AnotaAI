"""Mede o acerto e os tokens do agente (Gemini) em frases de exemplo. Gasta ~30 requisições do Gemini.

Uso, dentro de api-agente (com GEMINI_API_KEY no .env):
    DB_PATH=/caminho/copia-do-banco.db python avaliar_agente.py [nenhum|completo] [arquivo_do_prompt] [saida.json]

Use uma CÓPIA do banco: cada frase cria um rascunho. As frases esperam o cardápio real da lanchonete
(X-Tudo, Suco de Laranja 400mL/500mL, Açaí 300/400/500mL...); com outro cardápio, ajuste CASOS.
Sem argumentos usa GEMINI_CATALOGO (padrão "nenhum") e o prompt.txt. Respeita o limite de 15 req/min.
"""
import asyncio
import json
import logging
import os
import re
import sys
import time

modo = sys.argv[1] if len(sys.argv) > 1 else os.getenv("GEMINI_CATALOGO", "nenhum")
arquivo_prompt = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompt.txt")
saida = sys.argv[3] if len(sys.argv) > 3 else "avaliacao_agente.json"
os.environ["GEMINI_CATALOGO"] = modo
os.environ["SUPABASE_URL"] = os.environ["SUPABASE_SECRET_KEY"] = ""  # não sincroniza com o Supabase

import catalogo  # noqa: E402
import main  # noqa: E402
from fastapi import HTTPException  # noqa: E402

main.PROMPT = open(arquivo_prompt, encoding="utf-8").read()
if len(sys.argv) > 4 and sys.argv[4] == "raciocinio_off":  # experimento: desliga o raciocínio do modelo
    from google.genai import types
    original = types.GenerateContentConfig

    def com_raciocinio_desligado(**kw):
        kw["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        return original(**kw)
    main.types.GenerateContentConfig = com_raciocinio_desligado

tokens = []


class Captura(logging.Handler):
    def emit(self, r):
        m = re.search(r"entrada=(\d+) saída=(\d+) raciocínio=(\w+)", r.getMessage())
        if m:
            tokens.append((int(m[1]), int(m[2]), 0 if m[3] == "None" else int(m[3])))


logging.getLogger("main").addHandler(Captura())

# (frase, resultado esperado). P: pedido, R: reposição. Item resolvido: "2x Nome". Dúvida: "1x ?[opção|opção]".
CASOS = [
    ("Pedido, dois x-tudo e um café", "P 2x X-Tudo; 1x Café"),
    ("Pedido, um x tudo e um café com leite, pago no pix", "P 1x X-Tudo; 1x Café com Leite |pix"),
    ("um misto quente e dois pastéis", "P 1x Misto Quente; 2x Pastel"),
    ("Pedido, três coxinhas", "P 3x Coxinha"),
    ("Pedido, um suco de laranja", "P 1x ?[Suco de Laranja 400mL|Suco de Laranja 500mL]"),
    ("Pedido, dois sucos de laranja de quinhentos", "P 2x Suco de Laranja 500mL"),
    ("Pedido, uma vitamina de morango 400", "P 1x Vitamina de Morango 400mL"),
    ("Pedido, um açaí de trezentos", "P 1x Açaí 300mL"),
    ("Pedido, um açaí", "P 1x ?[Açaí 300mL|Açaí 400mL|Açaí 500mL]"),
    ("Pedido, frango com queijo", "P 1x ?[Sanduíche de Frango e Queijo|Tapioca de Frango com Queijo]"),
    ("Pedido, uma tapioca de frango com queijo", "P 1x Tapioca de Frango com Queijo"),
    ("Pedido, um sanduíche de carne seca e queijo", "P 1x Sanduíche de Carne Seca e Queijo"),
    ("Pedido, mista dois", "P 1x Tapioca Mista 2"),
    ("Pedido, um x bacon e um x egg", "P 1x X-Bacon; 1x X-Egg"),
    ("Pedido, dois x duplo", "P 2x X-Duplo"),
    ("Pedido, um kibe", "P 1x ?[]"),
    ("Pedido, um brigadeiro e uma fatia de pudim", "P 1x Brigadeiro; 1x Fatia de Pudim"),
    ("Pedido, um café, pago no dinheiro", "P 1x Café |dinheiro"),
    ("Pedido, uma soda italiana de blueberry", "P 1x Soda Italiana de Blueberry 500mL"),
    ("Reposição de tomate e queijo", "R queijo; tomate"),
    ("Reposição de dois pacotes de pão e três quilos de carne", "R 2 pao; 3 carne"),
    ("Acabou o café e o leite", "R cafe; leite"),
    ("Pedido, acabou o tomate", "ESCLARECIMENTO"),
    ("Registra aquele pedido de sempre", "ESCLARECIMENTO"),
    ("Pedido, três pastéis", "P 3x Pastel"),
    ("Pedido, dois café com leite e um pão na chapa", "P 2x Café com Leite; 1x Pão na Chapa"),
    ("Pedido, uma coca cola", "P 1x ?[]"),
    ("Pedido, salgado", "P 1x Salgado"),
    ("Pedido, um suco de limão quatrocentos e um suco detox", "P 1x Suco de Limão 400mL; 1x Suco Detox 500mL"),
    ("Pedido, um x tudo sem tomate", "P 1x X-Tudo"),
    # sem a palavra inicial: a IA decide, ou pergunta com botões (INTENCAO?)
    ("dois x tudo e um café com leite", "P 2x X-Tudo; 1x Café com Leite"),
    ("um suco de laranja de quinhentos e uma coxinha", "P 1x Suco de Laranja 500mL; 1x Coxinha"),
    ("três pacotes de pão e dois quilos de queijo", "R 3 pao; 2 queijo"),
    ("preciso comprar café e leite", "R cafe; leite"),
    ("dois pães e um queijo", "INTENCAO?"),
    # compra já feita, com o total ou o valor de cada item
    ("Comprei banana, maçã e laranja, deu oitenta reais", "C banana; laranja; maçã |total 80"),
    ("Compra, uma caixa de refrigerante por cento e vinte reais e três quilos de tomate por quinze", "C 3 tomate=15; 1 caixa de refrigerante=120"),
    ("Gastei cinquenta reais com café e leite", "C cafe; leite |total 50"),
    ("Reposição de banana e maçã", "R banana; maçã"),
]


def assinatura(r):
    if r.status != "rascunho":
        return "ESCLARECIMENTO"
    if r.acao == "indefinida":
        return "INTENCAO?"
    pedido = r.acao == "registrar_pedido"
    duvidas = {d.indice: d for d in r.duvidas}
    partes = []
    for k, i in enumerate(r.itens):
        if pedido:
            q = f"{i.quantidade:g}x " if i.quantidade is not None else "?x "
            if k in duvidas:
                partes.append(f"{q}?[{'|'.join(sorted(o.rotulo for o in duvidas[k].opcoes))}]")
            else:
                partes.append(q + i.nome)
        else:
            nome = catalogo.normalizar(i.nome)
            valor = f"={i.valor_falado_centavos / 100:g}" if r.acao == "registrar_compra" and i.valor_falado_centavos is not None else ""
            partes.append((f"{i.quantidade:g} " if i.quantidade is not None else "") + nome + valor)
    texto = ("P " if pedido else "C " if r.acao == "registrar_compra" else "R ") + "; ".join(partes if pedido else sorted(partes))
    if r.acao in ("registrar_compra", "enviar_reposicao") and r.total_centavos is not None and not any("=" in p for p in partes):
        texto += f" |total {r.total_centavos / 100:g}"
    if pedido and r.pago and r.forma_pagamento:
        texto += f" |{r.forma_pagamento}"
    return texto


def canonico(esperado):
    # ordena os itens do pedido para comparar sem depender da ordem
    if esperado.startswith("P "):
        corpo, _, pag = esperado[2:].partition(" |")
        itens = sorted(x.strip() for x in corpo.split(";"))
        return "P " + "; ".join(itens) + (f" |{pag}" if pag else "")
    if esperado.startswith("R "):
        return "R " + "; ".join(sorted(x.strip() for x in esperado[2:].split(";")))
    return esperado


async def rodar():
    resultados = []
    for frase, esperado in CASOS:
        obtido, erro = None, None
        for tentativa in range(4):
            try:
                r = await main.criar_rascunho(frase, "web", None)
                obtido = assinatura(r)
                if obtido.startswith("P "):
                    corpo, _, pag = obtido[2:].partition(" |")
                    obtido = "P " + "; ".join(sorted(x.strip() for x in corpo.split(";"))) + (f" |{pag}" if pag else "")
                break
            except HTTPException as e:
                erro = f"{e.status_code}"
                time.sleep(20 if e.status_code in (429, 502, 503, 504) else 1)
        ok = obtido == canonico(esperado)
        resultados.append({"frase": frase, "esperado": canonico(esperado), "obtido": obtido, "erro": erro if obtido is None else None, "ok": ok})
        print(("ok  " if ok else "ERRO") + f" {frase!r}" + ("" if ok else f"\n       esperado: {canonico(esperado)}\n       obtido  : {obtido} {erro or ''}"), flush=True)
        time.sleep(4.5)  # plano gratuito: 15 requisições por minuto
    acertos = sum(r["ok"] for r in resultados)
    entrada = sum(t[0] for t in tokens)
    saida_t = sum(t[1] for t in tokens)
    racio = sum(t[2] for t in tokens)
    n = max(len(tokens), 1)
    print(f"\n[{modo}] acertos {acertos}/{len(CASOS)} | requisições {len(tokens)} | tokens por requisição: entrada {entrada/n:.0f}, saída {saida_t/n:.0f}, raciocínio {racio/n:.0f}, total {(entrada+saida_t+racio)/n:.0f}")
    json.dump({"modo": modo, "acertos": acertos, "total": len(CASOS), "tokens": tokens, "resultados": resultados}, open(saida, "w"), ensure_ascii=False, indent=1)


asyncio.run(rodar())
