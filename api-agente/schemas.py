from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

class Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    transcricao: str = Field(min_length=1, max_length=3000)

class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    nome: str = Field(min_length=1)
    quantidade: float | None
    unidade: str | None
    variacao: str | None
    # Produto do catálogo. A API preenche ou confere; o agente só aponta um id da lista que recebeu.
    id_produto: int | None = None

    @field_validator("quantidade", mode="before")
    @classmethod
    def validar_quantidade(cls, value):
        if isinstance(value, bool) or (value is not None and not isinstance(value, (int, float))):
            raise ValueError("Quantidade deve ser numérica.")
        return value

    @model_validator(mode="after")
    def validar_item(self):
        if self.quantidade is not None and not (0 < self.quantidade < float("inf")):
            raise ValueError("Quantidade deve ser positiva e finita.")
        if self.unidade == "" or self.variacao == "":
            raise ValueError("Unidade e variação devem ter texto ou ser nulas.")
        return self

FormaPagamento = Literal["dinheiro", "pix", "debito", "credito"]


class Interpretacao(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    acao: Literal["registrar_pedido", "enviar_reposicao", "pedir_esclarecimento"]
    itens: list[Item]
    pergunta: str | None
    # Só em pedido, e só quando dito no áudio. Sem menção: forma nula e pagamento pendente.
    forma_pagamento: FormaPagamento | None = None
    pago: bool = False

    @model_validator(mode="after")
    def validar_acao(self):
        if self.acao != "registrar_pedido":
            self.forma_pagamento, self.pago = None, False
        if self.acao == "pedir_esclarecimento":
            if self.itens or not self.pergunta:
                raise ValueError("Esclarecimento exige pergunta e lista vazia.")
        else:
            if not self.itens or self.pergunta is not None:
                raise ValueError("Ação exige itens e pergunta nula.")
            if self.acao == "registrar_pedido":
                if any(item.quantidade is None or not item.quantidade.is_integer() for item in self.itens):
                    raise ValueError("Quantidade de pedido deve ser inteira e positiva.")
        return self

class Execucao(Interpretacao):
    # Texto ouvido, guardado junto do pedido para auditoria.
    transcricao: str | None = Field(default=None, max_length=3000)

    @model_validator(mode="after")
    def validar_executavel(self):
        if self.acao == "pedir_esclarecimento":
            raise ValueError("Esclarecimento não pode ser executado.")
        return self


class Resposta(Interpretacao):
    status: Literal["interpretado", "precisa_esclarecimento"]


class LinhaPedido(BaseModel):
    id_produto: int
    nome: str
    quantidade: int
    valor_unitario_centavos: int
    valor_total_centavos: int


class Executado(Interpretacao):
    status: Literal["executado"]
    comando_id: str
    referencia: str | None
    # Preenchidos só em pedido, a partir do banco.
    status_pagamento: Literal["pendente", "pago", "cancelado"] | None = None
    total_centavos: int | None = None
    linhas: list[LinhaPedido] = []


class ComandoAudio(BaseModel):
    transcricao: str
    # None quando o agente está desativado (AGENTE_ATIVO=false), só com a transcrição.
    resultado: Resposta | Executado | None = None
