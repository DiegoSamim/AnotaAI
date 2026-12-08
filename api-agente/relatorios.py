"""Relatório do dia: o que foi vendido, como foi pago, o que mais saiu e o que ainda pede atenção.

O dia é o dia local da lanchonete (FUSO_HORARIO). Os horários ficam no banco em UTC, então o dia vira
um intervalo [início, fim) em UTC. Pedido cancelado não entra nos valores.
Todas as funções recebem a conexão do banco (db.conexao) e rodam fora do loop do asyncio.
"""
import difflib
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from catalogo import normalizar

FORMAS = ("dinheiro", "pix", "debito", "credito")
LIMITE_DO_RANKING = 5
_ESTADOS_ABERTOS = ("aguardando_intencao", "aguardando_resposta", "aguardando_confirmacao")


def fuso() -> ZoneInfo:
    return ZoneInfo(os.getenv("FUSO_HORARIO", "America/Sao_Paulo"))


def hoje() -> date:
    return datetime.now(fuso()).date()


def dia_do_instante(iso: str) -> date:
    """'2026-12-06T02:30:00+00:00' -> 2026-12-05 (no fuso da lanchonete)."""
    return datetime.fromisoformat(iso).astimezone(fuso()).date()


def intervalo(dia: date) -> tuple[str, str]:
    """[início, fim) do dia local, em UTC, no mesmo formato gravado no banco."""
    def utc(d: date) -> str:
        return datetime.combine(d, time.min, tzinfo=fuso()).astimezone(timezone.utc).isoformat(timespec="seconds")
    return utc(dia), utc(dia + timedelta(days=1))


_DATA = re.compile(r"^(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2,4}))?$")


def interpretar_dia(texto: str, referencia: date | None = None) -> date | None:
    """'hoje', 'ontem', 'anteontem', '2026-12-05', '05/12' ou '05/12/2026'. Vazio vale hoje. Outra coisa: None."""
    referencia = referencia or hoje()
    t = normalizar(texto) if not re.search(r"\d", texto) else texto.strip().lower()
    if t in ("", "hoje", "do dia", "de hoje", "do dia de hoje"):
        return referencia
    if t in ("ontem", "de ontem"):
        return referencia - timedelta(days=1)
    if t in ("anteontem", "de anteontem"):
        return referencia - timedelta(days=2)
    try:
        return date.fromisoformat(t)
    except ValueError:
        pass
    achado = _DATA.match(t)
    if achado:
        dia, mes, ano = int(achado.group(1)), int(achado.group(2)), achado.group(3)
        ano = (2000 + int(ano) if ano and len(ano) == 2 else int(ano)) if ano else referencia.year
        try:
            return date(ano, mes, dia)
        except ValueError:
            return None
    return None


def detectar_por_voz(transcricao: str) -> date | None:
    """Áudio curto que pede o relatório ("Relatório", "resumo do dia", "relatório de ontem"): devolve o dia.

    Só vale se for um pedido curto e a palavra vier no começo; no meio de um pedido ("... o resumo do ...") não decide nada.
    Quem começa com "pedido" ou "reposição" é outra coisa e segue o fluxo normal."""
    palavras = normalizar(transcricao).split()
    if not palavras or len(palavras) > 8:
        return None
    primeiras = [p for p in palavras[:3]]
    if palavras[0] in ("pedido", "pedidos", "reposicao", "compra", "compras", "repor", "comprar"):
        return None
    if not any(p in ("relatorio", "resumo") or difflib.get_close_matches(p, ("relatorio", "resumo"), n=1, cutoff=0.8) for p in primeiras):
        return None
    if "anteontem" in palavras:
        return hoje() - timedelta(days=2)
    if "ontem" in palavras:
        return hoje() - timedelta(days=1)
    return hoje()


def _um(con, sql: str, params: tuple = ()):
    return con.execute(sql, params).fetchone()


def relatorio_do_dia(con, dia: date) -> dict:
    inicio, fim = intervalo(dia)
    no_dia = "data_hora >= ? AND data_hora < ? AND status_pagamento != 'cancelado'"
    janela = (inicio, fim)

    vendas = _um(con, f"SELECT COALESCE(SUM(valor_total_centavos), 0) AS total, COUNT(DISTINCT id_pedido) AS pedidos, "
                      f"COALESCE(SUM(valor_total_centavos IS NULL), 0) AS sem_valor FROM pedidos WHERE {no_dia}", janela)
    pedidos = vendas["pedidos"]
    pagos = {f: {"total_centavos": 0, "pedidos": 0} for f in FORMAS}
    for linha in con.execute(
        f"SELECT forma_pagamento, COALESCE(SUM(valor_total_centavos), 0) AS total, COUNT(DISTINCT id_pedido) AS pedidos "
        f"FROM pedidos WHERE {no_dia} AND status_pagamento = 'pago' GROUP BY forma_pagamento", janela
    ):
        pagos[linha["forma_pagamento"]] = {"total_centavos": linha["total"], "pedidos": linha["pedidos"]}
    a_receber = _um(con, f"SELECT COALESCE(SUM(valor_total_centavos), 0) AS total, COUNT(DISTINCT id_pedido) AS pedidos "
                         f"FROM pedidos WHERE {no_dia} AND status_pagamento = 'pendente'", janela)
    cancelados = _um(con, "SELECT COUNT(DISTINCT id_pedido) AS pedidos FROM pedidos "
                          "WHERE data_hora >= ? AND data_hora < ? AND status_pagamento = 'cancelado'", janela)["pedidos"]
    de_antes = _um(con, "SELECT COALESCE(SUM(valor_total_centavos), 0) AS total, COUNT(DISTINCT id_pedido) AS pedidos FROM pedidos "
                        "WHERE status_pagamento = 'pago' AND pago_em >= ? AND pago_em < ? AND data_hora < ?", (inicio, fim, inicio))

    ranking = [dict(l) for l in con.execute(
        "SELECT COALESCE(pr.nome, p.nome_livre || ' (avulso)') AS nome, SUM(p.quantidade) AS quantidade, "
        "COALESCE(SUM(p.valor_total_centavos), 0) AS total_centavos FROM pedidos p LEFT JOIN produtos pr USING (id_produto) "
        f"WHERE p.{no_dia} GROUP BY 1 ORDER BY quantidade DESC, total_centavos DESC, nome LIMIT ?", (*janela, LIMITE_DO_RANKING))]

    agora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    marcas = ",".join("?" * len(_ESTADOS_ABERTOS))
    rascunhos_abertos = _um(
        con, f"SELECT COUNT(*) AS n FROM rascunhos WHERE canal = 'telegram' AND estado IN ({marcas}) AND expira_em >= ? "
             "AND COALESCE(origem_em, criado_em) >= ? AND COALESCE(origem_em, criado_em) < ?", (*_ESTADOS_ABERTOS, agora, *janela))["n"]
    nao_resolvidos = _um(con, "SELECT COUNT(*) AS n FROM itens_nao_resolvidos WHERE id_produto_apelido IS NULL "
                              "AND COALESCE(origem_em, criado_em) >= ? AND COALESCE(origem_em, criado_em) < ?", janela)["n"]
    antigos = _um(con, "SELECT COALESCE(SUM(valor_total_centavos), 0) AS total, COUNT(DISTINCT id_pedido) AS pedidos FROM pedidos "
                       "WHERE status_pagamento = 'pendente' AND data_hora < ?", (inicio,))
    sem_valor_pedidos = _um(con, f"SELECT COUNT(DISTINCT id_pedido) AS n FROM pedidos WHERE {no_dia} AND valor_total_centavos IS NULL", janela)["n"]

    compras = _um(
        con, "SELECT COALESCE(SUM(efetivo), 0) AS gasto, COUNT(*) AS compras, COALESCE(SUM(efetivo IS NULL), 0) AS sem_valor FROM ("
             "SELECT CASE WHEN d.total_centavos IS NOT NULL THEN d.total_centavos "
             "ELSE (SELECT SUM(valor_centavos) FROM despesa_itens WHERE id_despesa = d.id) END AS efetivo "
             "FROM despesas d WHERE d.status = 'comprada' AND COALESCE(d.comprada_em, d.data_hora) >= ? AND COALESCE(d.comprada_em, d.data_hora) < ?)", janela)
    reposicoes = _um(con, "SELECT COUNT(*) AS n FROM despesas WHERE status = 'pendente'")["n"]

    return {
        "data": dia.isoformat(),
        "despesas": {"gasto_centavos": compras["gasto"], "compras": compras["compras"], "sem_valor": compras["sem_valor"],
                     "reposicoes_pendentes": reposicoes},
        "vendido_centavos": vendas["total"],
        "pedidos": pedidos,
        "ticket_medio_centavos": vendas["total"] // pedidos if pedidos else 0,
        "pagos": pagos,
        "a_receber": {"total_centavos": a_receber["total"], "pedidos": a_receber["pedidos"]},
        "recebido_de_dias_anteriores": {"total_centavos": de_antes["total"], "pedidos": de_antes["pedidos"]},
        "cancelados": cancelados,
        "mais_vendidos": ranking,
        "atencao": {
            "pedidos_sem_valor": sem_valor_pedidos,
            "rascunhos_abertos": rascunhos_abertos,
            "nao_resolvidos": nao_resolvidos,
            "pagamentos_de_dias_anteriores": {"total_centavos": antigos["total"], "pedidos": antigos["pedidos"]},
        },
    }
