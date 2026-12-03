import asyncio
import sqlite3
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

import catalogo
import pedidos
from db import conexao
from schemas import FormaPagamento
from catalogo import normalizar

router = APIRouter()


def _consultar(funcao, *args, **kwargs):
    def rodar():
        with conexao() as con:
            return funcao(con, *args, **kwargs)
    return asyncio.to_thread(rodar)


class NovaCategoria(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    nome: str = Field(min_length=1, max_length=60)
    descricao: str | None = None
    tipo: Literal["VENDA", "DESPESA"] = "VENDA"


class NovoProduto(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    nome: str = Field(min_length=1, max_length=80)
    descricao: str | None = None
    valor_centavos: int = Field(ge=0)
    id_categoria: int
    unidade: str = Field(default="unidade", min_length=1)
    vendavel: bool = True
    apelidos: list[str] = []


class AlteracaoProduto(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    nome: str | None = Field(default=None, min_length=1, max_length=80)
    descricao: str | None = None
    valor_centavos: int | None = Field(default=None, ge=0)
    id_categoria: int | None = None
    unidade: str | None = Field(default=None, min_length=1)
    vendavel: bool | None = None
    ativo: bool | None = None
    apelidos: list[str] | None = None


class Pagamento(BaseModel):
    model_config = ConfigDict(extra="forbid")
    forma_pagamento: FormaPagamento | None = None
    status_pagamento: Literal["pendente", "pago", "cancelado"] | None = None


def _gravar_apelidos(con, id_produto: int, apelidos: list[str]):
    con.execute("DELETE FROM produto_apelidos WHERE id_produto = ?", (id_produto,))
    for apelido in apelidos:
        if normalizar(apelido):
            con.execute(
                "INSERT INTO produto_apelidos (id_produto, apelido, apelido_norm) VALUES (?, ?, ?)",
                (id_produto, apelido, normalizar(apelido)),
            )


def _erro_de_integridade(exc: sqlite3.IntegrityError) -> HTTPException:
    return HTTPException(status_code=409, detail="Nome, apelido ou categoria inválidos ou já existentes.")


@router.get("/catalogo/categorias")
async def listar_categorias():
    return await _consultar(catalogo.listar_categorias)


@router.post("/catalogo/categorias", status_code=201)
async def criar_categoria(categoria: NovaCategoria):
    def criar(con):
        cursor = con.execute(
            "INSERT INTO categorias (nome, descricao, tipo) VALUES (?, ?, ?)", (categoria.nome, categoria.descricao, categoria.tipo)
        )
        return {"id_categoria": cursor.lastrowid, **categoria.model_dump()}
    try:
        return await _consultar(criar)
    except sqlite3.IntegrityError as exc:
        raise _erro_de_integridade(exc)


@router.get("/catalogo/produtos")
async def listar_produtos(categoria: int | None = None, q: str | None = None, inativos: bool = False):
    return await _consultar(catalogo.listar_produtos, categoria, q, not inativos)


@router.post("/catalogo/produtos", status_code=201)
async def criar_produto(produto: NovoProduto):
    def criar(con):
        cursor = con.execute(
            "INSERT INTO produtos (nome, descricao, valor_centavos, id_categoria, unidade, vendavel) VALUES (?, ?, ?, ?, ?, ?)",
            (produto.nome, produto.descricao, produto.valor_centavos, produto.id_categoria, produto.unidade, int(produto.vendavel)),
        )
        _gravar_apelidos(con, cursor.lastrowid, produto.apelidos)
        return next(p for p in catalogo.listar_produtos(con, so_ativos=False) if p["id_produto"] == cursor.lastrowid)
    try:
        return await _consultar(criar)
    except sqlite3.IntegrityError as exc:
        raise _erro_de_integridade(exc)


@router.patch("/catalogo/produtos/{id_produto}")
async def alterar_produto(id_produto: int, alteracao: AlteracaoProduto):
    campos = alteracao.model_dump(exclude_unset=True, exclude={"apelidos"})

    def alterar(con):
        if not catalogo.obter_produto(con, id_produto):
            return None
        if campos:
            valores = [int(v) if isinstance(v, bool) else v for v in campos.values()]
            con.execute(f"UPDATE produtos SET {', '.join(f'{c} = ?' for c in campos)} WHERE id_produto = ?", [*valores, id_produto])
        if alteracao.apelidos is not None:
            _gravar_apelidos(con, id_produto, alteracao.apelidos)
        return next(p for p in catalogo.listar_produtos(con, so_ativos=False) if p["id_produto"] == id_produto)
    try:
        resultado = await _consultar(alterar)
    except sqlite3.IntegrityError as exc:
        raise _erro_de_integridade(exc)
    if resultado is None:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    return resultado


@router.get("/pedidos")
async def listar_pedidos(de: str | None = None, ate: str | None = None, status: Literal["pendente", "pago", "cancelado"] | None = None):
    return await _consultar(pedidos.listar, de, ate, status)


@router.get("/pedidos/{id_pedido}")
async def detalhar_pedido(id_pedido: str):
    pedido = await _consultar(pedidos.detalhar, id_pedido)
    if pedido is None:
        raise HTTPException(status_code=404, detail="Pedido não encontrado.")
    return pedido


@router.patch("/pedidos/{id_pedido}/pagamento")
async def atualizar_pagamento(id_pedido: str, pagamento: Pagamento):
    if pagamento.forma_pagamento is None and pagamento.status_pagamento is None:
        raise HTTPException(status_code=422, detail="Informe a forma ou o status do pagamento.")
    if not await _consultar(pedidos.atualizar_pagamento, id_pedido, pagamento.forma_pagamento, pagamento.status_pagamento):
        raise HTTPException(status_code=404, detail="Pedido não encontrado.")
    return await _consultar(pedidos.detalhar, id_pedido)
