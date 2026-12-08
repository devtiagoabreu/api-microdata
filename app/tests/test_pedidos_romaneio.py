"""Testes do endpoint /crm/pedidos-romaneio-sem-faturamento (sem tocar no ERP).

O contrato que estes testes protegem:

- Pedidos com `Romaneio` preenchido e `Nr_Nota` vazio entram na lista;
- Pedidos já faturados (`Nr_Nota` preenchido) ficam de fora;
- Pedidos sem romaneio ficam de fora;
- Metragem total e qtde de rolos somam os itens dos pedidos elegíveis;
- Percentual ref. ao faturamento do mês de referência;
- Sem dados, retorna zeros.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from src.api.routers import pedidos_romaneio as modulo


def linha_pedido(**extra):
    base = {
        "empresa": "13",
        "pedido": "100001",
        "cliente": "00.007.940/0001-02",
        "romaneio": "ROM-0001",
        "valor_nota": None,
        "nr_nota": None,
    }
    base.update(extra)
    return base


def linha_metrica(empresa, pedido, metros, qtde_rolos):
    return {
        "empresa": empresa,
        "pedido": pedido,
        "metros": metros,
        "qtde_rolos": qtde_rolos,
    }


def fabrica_erp(monkeypatch, pedidos, metricas, faturamento_mes):
    chamadas = []

    def fake_query(sql, params=None, read_only=True):
        sql_limpo = " ".join(sql.split()).lower()
        chamadas.append(sql)
        if "faturamento_mes" in sql_limpo:
            return faturamento_mes
        if "fat_pedido p" in sql_limpo and "fat_itens_pedido" not in sql_limpo:
            return pedidos
        if "fat_itens_pedido" in sql_limpo:
            return metricas
        return []

    monkeypatch.setattr(modulo.erp, "query", fake_query)
    return chamadas


def test_pedidos_romaneados_nao_faturados_entram_na_lista(monkeypatch):
    hoje = date.today()
    primeiro = hoje.replace(day=1)
    pedidos = [
        linha_pedido(empresa="13", pedido="100001", romaneio="ROM-0001", valor_nota="1500.00"),
        linha_pedido(empresa="13", pedido="100002", romaneio="ROM-0002", valor_nota="2500.50"),
    ]
    metricas = [
        linha_metrica("13", "100001", 100.5, 3),
        linha_metrica("13", "100002", 200.0, 5),
    ]
    faturamento_mes = [{"faturamento_mes": "20000.00"}]

    fabrica_erp(monkeypatch, pedidos, metricas, faturamento_mes)

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 2
    resumo = resposta["resumo"]
    assert resumo["valor_total_pedidos"] == 4000.50
    assert resumo["metragem_total"] == 300.5
    assert resumo["qtde_pedidos"] == 2
    assert resumo["qtde_rolos_romaneados"] == 8
    assert resumo["percentual_faturamento_atual"] == pytest.approx(20.0)  # 4000.50 / 20000 * 100
    assert resumo["mes_referencia"] == primeiro.isoformat()


def test_pedido_ja_faturado_fica_de_fora(monkeypatch):
    pedidos = [
        linha_pedido(empresa="13", pedido="100001", romaneio="ROM-0001", nr_nota="008881"),
    ]
    metricas = [
        linha_metrica("13", "100001", 100.0, 2),
    ]
    faturamento_mes = [{"faturamento_mes": "10000.00"}]

    fabrica_erp(monkeypatch, pedidos, metricas, faturamento_mes)

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 0
    resumo = resposta["resumo"]
    assert resumo["valor_total_pedidos"] == 0.0
    assert resumo["qtde_pedidos"] == 0


def test_pedido_sem_romaneio_fica_de_fora(monkeypatch):
    pedidos = [
        linha_pedido(empresa="13", pedido="100001", romaneio=None),
    ]
    metricas = []
    faturamento_mes = [{"faturamento_mes": "10000.00"}]

    fabrica_erp(monkeypatch, pedidos, metricas, faturamento_mes)

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 0
    resumo = resposta["resumo"]
    assert resumo["qtde_pedidos"] == 0


def test_sem_dados_retorna_zeros(monkeypatch):
    fabrica_erp(monkeypatch, [], [], [{"faturamento_mes": None}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 0
    resumo = resposta["resumo"]
    assert resumo["valor_total_pedidos"] == 0.0
    assert resumo["metragem_total"] == 0.0
    assert resumo["qtde_pedidos"] == 0
    assert resumo["qtde_rolos_romaneados"] == 0
    assert resumo["percentual_faturamento_atual"] == 0.0


def test_mes_referencia_usa_data_informada(monkeypatch):
    fabrica_erp(
        monkeypatch,
        [], [], [{"faturamento_mes": "0.00"}]
    )

    resposta = modulo.pedidos_romaneio_sem_faturamento(data="2026-10-15", usuario=None)
    assert resposta["resumo"]["mes_referencia"] == "2026-10-01"
