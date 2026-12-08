import unittest
from unittest.mock import patch

import telegram_ui as ui


def rascunho(**extra):
    base = {
        "id": "ab12cd34", "estado": "aguardando_confirmacao", "acao": "registrar_pedido", "transcricao": "Pedido, dois x tudo e um suco",
        "itens": [{"nome": "X-Tudo", "quantidade": 2, "unidade": "unidade", "valor_total_centavos": 2800},
                  {"nome": "Suco de Laranja 500mL", "quantidade": 1, "unidade": "unidade", "valor_total_centavos": 1200}],
        "duvidas": [], "total_centavos": 4000, "pago": True, "forma_pagamento": "pix", "aviso": None,
    }
    return {**base, **extra}


def bytes_de(teclado):
    return [len(b["callback_data"].encode()) for linha in teclado for b in linha]


class FormatoTests(unittest.TestCase):
    def test_reais_em_portugues(self):
        self.assertEqual([ui.brl(c) for c in (0, 150, 2800, 123456, 100000000)], ["R$ 0,00", "R$ 1,50", "R$ 28,00", "R$ 1.234,56", "R$ 1.000.000,00"])

    def test_hora_no_fuso_da_lanchonete(self):
        self.assertEqual(ui.hora_local("2026-12-03T17:32:00+00:00"), "14:32")
        with patch.dict("os.environ", {"FUSO_HORARIO": "UTC"}):
            self.assertEqual(ui.hora_local("2026-12-03T17:32:00+00:00"), "17:32")


class RascunhoTests(unittest.TestCase):
    def test_resumo_do_pedido_com_itens_valores_total_e_pagamento(self):
        texto = ui.texto_rascunho(rascunho())
        self.assertIn("Pedido — confira antes de salvar", texto)
        self.assertIn("• 2x X-Tudo — R$ 28,00", texto)
        self.assertIn("Total: R$ 40,00 (pago no Pix)", texto)
        self.assertTrue(texto.endswith("Ouvi: “Pedido, dois x tudo e um suco”"))

    def test_pagamento_pendente_quando_nao_dito(self):
        self.assertIn("(pagamento pendente)", ui.texto_rascunho(rascunho(pago=False, forma_pagamento=None)))

    def test_botoes_confirmar_e_cancelar(self):
        self.assertEqual([b["callback_data"] for l in ui.teclado_rascunho(rascunho()) for b in l], ["c:ab12cd34", "x:ab12cd34"])

    def test_reposicao_nao_mostra_total(self):
        r = rascunho(acao="enviar_reposicao", total_centavos=None, itens=[{"nome": "Tomate", "quantidade": None}, {"nome": "Queijo", "quantidade": 2, "unidade": "kg"}])
        texto = ui.texto_rascunho(r)
        self.assertIn("Reposição — confira antes de enviar", texto)
        self.assertIn("• Tomate", texto)
        self.assertIn("• Queijo: 2 kg", texto)
        self.assertNotIn("Total", texto)

    def duvida(self):
        return rascunho(
            estado="aguardando_resposta", total_centavos=None,
            itens=[{"nome": "X-Tudo", "quantidade": 2}, {"nome": "Suco de Laranja", "quantidade": 1}],
            duvidas=[{"indice": 1, "dito": "suco", "pergunta": "Qual 'Suco de Laranja'?", "opcoes": [
                {"id_produto": 40, "rotulo": "Suco de Laranja 400mL", "valor_centavos": 1000},
                {"id_produto": 41, "rotulo": "Suco de Laranja 500mL", "valor_centavos": 1200}]}],
        )

    def test_duvida_mostra_a_pergunta_e_o_que_ja_foi_entendido(self):
        texto = ui.texto_rascunho(self.duvida())
        self.assertIn("Qual 'Suco de Laranja'?", texto)
        self.assertIn("Já entendi:\n• 2x X-Tudo", texto)

    def test_um_botao_por_opcao_com_preco_mais_tirar_e_cancelar(self):
        teclado = ui.teclado_rascunho(self.duvida())
        self.assertEqual(teclado[0][0], {"text": "Suco de Laranja 400mL — R$ 10,00", "callback_data": "r:ab12cd34:1:40"})
        todos = [b["callback_data"] for l in teclado for b in l]
        self.assertIn("r:ab12cd34:1:0", todos)
        self.assertIn("x:ab12cd34", todos)

    def test_intencao_incerta_pergunta_com_botoes(self):
        r = rascunho(estado="aguardando_intencao", acao="indefinida", total_centavos=None, duvidas=[],
                     itens=[{"nome": "pão", "quantidade": 2}, {"nome": "queijo", "quantidade": 1}])
        texto = ui.texto_rascunho(r)
        self.assertIn("pedido ou uma reposição/compra", texto)
        self.assertIn("• 2x pão", texto)
        teclado = ui.teclado_rascunho(r)
        self.assertEqual([b["callback_data"] for l in teclado for b in l], ["i:ab12cd34:p", "i:ab12cd34:r", "i:ab12cd34:c", "x:ab12cd34"])
        self.assertIn("Reposição", teclado[1][0]["text"])
        self.assertIn("Compra", teclado[1][1]["text"])

    def test_aviso_e_cabecalho_da_fila(self):
        texto = ui.texto_rascunho(rascunho(aviso="O valor mudou desde o resumo."), cabecalho="🕐 Áudio das 14:32 (3 de 25)")
        self.assertTrue(texto.startswith("🕐 Áudio das 14:32 (3 de 25)\n\n⚠️ O valor mudou"))

    def test_callback_data_cabe_em_64_bytes(self):
        r = self.duvida()
        r["duvidas"][0]["opcoes"][0]["id_produto"] = 99999
        self.assertTrue(all(n <= 64 for n in bytes_de(ui.teclado_rascunho(r))))
        self.assertTrue(all(n <= 64 for n in bytes_de(ui.teclado_rascunho(rascunho()))))
        self.assertTrue(all(n <= 64 for n in bytes_de(ui.teclado_erro_do_audio(123456789))))


class CliqueTests(unittest.TestCase):
    def executado(self):
        return {"status": "executado", "acao": "registrar_pedido", "referencia": "uuid-1", "total_centavos": 2800, "status_pagamento": "pendente",
                "linhas": [{"quantidade": 2, "nome": "X-Tudo", "valor_total_centavos": 2800}], "itens": []}

    def test_confirmado_edita_a_mensagem_e_tira_os_botoes(self):
        a = ui.atualizacao_do_clique(self.executado())
        self.assertTrue(a["editar"] and a["texto"].startswith("✅ Pedido registrado"))
        self.assertEqual([b["callback_data"] for l in a["teclado"] for b in l],
                         ["g:uuid-1:d", "g:uuid-1:p", "g:uuid-1:b", "g:uuid-1:c", "g:uuid-1:n"])  # pagamento pendente: pergunta como foi pago
        self.assertIn("Referência: uuid-1", a["texto"])
        self.assertEqual(a["toast"], "Confirmado!")

    def test_cancelado(self):
        a = ui.atualizacao_do_clique(rascunho(estado="cancelado"))
        self.assertTrue(a["editar"] and "Cancelado" in a["texto"] and a["teclado"] == [])

    def test_valor_mudou_volta_com_o_resumo_e_os_botoes(self):
        a = ui.atualizacao_do_clique(rascunho(aviso="O valor mudou desde o resumo."))
        self.assertTrue(a["editar"] and "⚠️ O valor mudou" in a["texto"] and len(a["teclado"]) == 1)

    def test_expirado_edita_a_mensagem(self):
        a = ui.atualizacao_do_clique(None, (410, "Este pedido expirou. Envie o áudio de novo."))
        self.assertTrue(a["editar"] and "expirou" in a["texto"] and a["teclado"] == [])

    def test_outros_erros_so_avisam_sem_editar(self):
        for status, detail in ((403, "Este rascunho é de outro chat."), (409, "Este pedido foi cancelado."), (500, "falhou")):
            a = ui.atualizacao_do_clique(None, (status, detail))
            self.assertFalse(a["editar"])
            self.assertTrue(a["alerta"] and a["toast"] == detail)

    def test_reposicao_sem_confirmacao_do_n8n_mostra_a_referencia(self):
        a = ui.atualizacao_do_clique(None, (504, {"message": "Não foi possível confirmar a execução.", "comando_id": "c9"}))
        self.assertTrue(a["editar"] and "Referência: c9" in a["texto"])


class FilaTests(unittest.TestCase):
    def test_mensagens_da_fila(self):
        self.assertEqual(ui.cabecalho_da_fila("2026-12-03T17:32:00+00:00", 3, 25), "🕐 Áudio das 14:32 (3 de 25)")
        self.assertIn("12 áudios (das 06:10 às 21:40)", ui.texto_inicio_da_fila(12, "2026-12-03T09:10:00+00:00", "2026-12-04T00:40:00+00:00"))
        self.assertIn("1 áudio das 06:10", ui.texto_inicio_da_fila(1, "2026-12-03T09:10:00+00:00", "2026-12-03T09:10:00+00:00"))
        self.assertEqual(ui.texto_fim_da_fila(18, 4), "✅ Fila concluída: 18 sem dúvida, 4 precisam de você.")
        self.assertEqual(ui.texto_fim_da_fila(2, 1, 1), "✅ Fila concluída: 2 sem dúvida, 1 precisa de você, 1 com erro.")

    def test_botoes_do_fim_da_fila_so_aparecem_quando_ha_o_que_fazer(self):
        self.assertEqual([b["callback_data"] for l in ui.teclado_fim_da_fila(18, 4) for b in l], ["a:lote", "p:lote"])
        self.assertEqual([b["callback_data"] for l in ui.teclado_fim_da_fila(0, 3) for b in l], ["p:lote"])
        self.assertEqual(ui.teclado_fim_da_fila(0, 0), [])

    def test_erro_do_audio_tem_botao_de_tentar_de_novo(self):
        self.assertIn("áudio das 14:32", ui.texto_erro_do_audio("2026-12-03T17:32:00+00:00", "Gemini fora do ar"))
        self.assertEqual(ui.teclado_erro_do_audio(7)[0][0]["callback_data"], "t:7")


class CallbackTests(unittest.TestCase):
    def test_interpreta_cada_tipo(self):
        i = ui.interpretar_callback
        self.assertEqual(i("c:ab12cd34"), {"tipo": "c", "id": "ab12cd34"})
        self.assertEqual(i("x:ab12cd34"), {"tipo": "x", "id": "ab12cd34"})
        self.assertEqual(i("r:ab12cd34:1:41"), {"tipo": "r", "id": "ab12cd34", "indice": 1, "produto": 41})
        self.assertEqual(i("i:ab12cd34:p"), {"tipo": "i", "id": "ab12cd34", "acao": "registrar_pedido"})
        self.assertEqual(i("i:ab12cd34:r")["acao"], "enviar_reposicao")
        self.assertEqual(i("t:7"), {"tipo": "t", "fila_id": 7})
        self.assertEqual(i("a:lote"), {"tipo": "a"})
        self.assertEqual(i("p:lote"), {"tipo": "p"})

    def test_dado_invalido_vira_none(self):
        for dado in ("", "z:1", "r:ab:x:1", "i:ab:z", "t:abc", "c", "a:outro"):
            self.assertIsNone(ui.interpretar_callback(dado), dado)

    def test_ida_e_volta_com_o_que_o_teclado_gera(self):
        for linha in ui.teclado_rascunho(rascunho(estado="aguardando_intencao", acao="indefinida", duvidas=[], itens=[])):
            for botao in linha:
                self.assertIsNotNone(ui.interpretar_callback(botao["callback_data"]))


if __name__ == "__main__":
    unittest.main()
