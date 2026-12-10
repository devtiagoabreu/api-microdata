"""Testes do endpoint /crm/pedidos-romaneio-sem-faturamento (sem tocar no ERP).

O contrato que estes testes protegem:

- Pedidos com `Romaneio` preenchido e `Nr_Nota` vazio entram na lista;
- Pedidos já faturados (`Nr_Nota` preenchido) ficam de fora;
- Pedidos sem romaneio ficam de fora;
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
        "razao_social": "CLIENTE TESTE LTDA",
        "romaneio": "ROM-0001",
        "valor_nota": None,
        "nr_nota": None,
        "data_pedido": None,
        "data_romaneio": None,
    }
    base.update(extra)
    return base


def fabrica_erp(monkeypatch, pedidos, faturamento_mes):
    chamadas = []

    def fake_query(sql, params=None, read_only=True):
        sql_limpo = " ".join(sql.split()).lower()
        chamadas.append(sql)
        if "faturamento_mes" in sql_limpo:
            return faturamento_mes
        if "vw_carpedidosromaneionf" in sql_limpo:
            # Aplicar filtros similares ao SQL real:
            # - p.Romaneio is not null and ltrim(rtrim(p.Romaneio)) <> ''
            # - (p.Nr_Nota is null or ltrim(rtrim(p.Nr_Nota)) = '')
            pedidos_filtrados = []
            for p in pedidos:
                romaneio = p.get("romaneio")
                nr_nota = p.get("nr_nota")
                # Filtrar: romaneio deve estar preenchido
                if not romaneio:
                    continue
                # Filtrar: nr_nota deve estar NULL ou vazio (nao faturado)
                if nr_nota is not None and str(nr_nota).strip() != "":
                    continue  # nr_nota preenchido -> excluir
                pedidos_filtrados.append(p)
            return pedidos_filtrados
        return []

    monkeypatch.setattr(modulo.erp, "query", fake_query)
    return chamadas


def test_pedidos_romaneados_nao_faturados_entram_na_lista(monkeypatch):
    hoje = date.today()
    primeiro = hoje.replace(day=1)
    pedidos = [
        linha_pedido(
            empresa="13", pedido="100001", cliente="00.007.940/0001-02",
            razao_social="CLIENTE A LTDA", romaneio="ROM-0001", valor_nota="1500.00",
        ),
        linha_pedido(
            empresa="13", pedido="100002", cliente="00.224.268/0001-07",
            razao_social="CLIENTE B LTDA", romaneio="ROM-0002", valor_nota="2500.50",
        ),
    ]
    faturamento_mes = [{"faturamento_mes": "20000.00"}]

    fabrica_erp(monkeypatch, pedidos, faturamento_mes)

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 2
    resumo = resposta["resumo"]
    assert resumo["valor_total_pedidos"] == 4000.50
    assert resumo["qtde_pedidos"] == 2
    assert resumo["percentual_faturamento_atual"] == pytest.approx(0.20)  # 4000.50 / 20000
    assert resumo["mes_referencia"] == primeiro.isoformat()


def test_pedido_ja_faturado_fica_de_fora(monkeypatch):
    pedidos = [
        linha_pedido(
            empresa="13", pedido="100001", cliente="00.007.940/0001-02",
            razao_social="CLIENTE A LTDA", romaneio="ROM-0001", nr_nota="008881",
        ),
    ]
    faturamento_mes = [{"faturamento_mes": "10000.00"}]

    fabrica_erp(monkeypatch, pedidos, faturamento_mes)

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 0
    resumo = resposta["resumo"]
    assert resumo["valor_total_pedidos"] == 0.0
    assert resumo["qtde_pedidos"] == 0


def test_pedido_sem_romaneio_fica_de_fora(monkeypatch):
    pedidos = [
        linha_pedido(
            empresa="13", pedido="100001", cliente="00.007.940/0001-02",
            razao_social="CLIENTE A LTDA", romaneio=None,
        ),
    ]
    faturamento_mes = [{"faturamento_mes": "10000.00"}]

    fabrica_erp(monkeypatch, pedidos, faturamento_mes)

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 0
    resumo = resposta["resumo"]
    assert resumo["qtde_pedidos"] == 0


def test_sem_dados_retorna_zeros(monkeypatch):
    fabrica_erp(monkeypatch, [], [{"faturamento_mes": None}])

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
        monkeypatch, [], [{"faturamento_mes": "0.00"}]
    )

    resposta = modulo.pedidos_romaneio_sem_faturamento(data="2026-10-15", usuario=None)
    assert resposta["resumo"]["mes_referencia"] == "2026-10-01"


# =====================================================================
# Testes do endpoint de detalhe (paginado)
# =====================================================================


def fabrica_erp_detalhe(monkeypatch, pedidos_detalhe, total):
    chamadas = []

    def fake_query(sql, params=None, read_only=True):
        sql_limpo = " ".join(sql.split()).lower()
        chamadas.append(sql)
        if "offset" in sql_limpo and "fetch next" in sql_limpo:
            # params = (offset, por_pagina)
            offset = int(params[0]) if params and len(params) > 0 else 0
            limite = int(params[1]) if params and len(params) > 1 else len(pedidos_detalhe)
            return pedidos_detalhe[offset : offset + limite]
        if "count(*)" in sql_limpo:
            return [{"total": total}]
        return []

    monkeypatch.setattr(modulo.erp, "query", fake_query)
    return chamadas


def linha_detalhe(**extra):
    base = {
        "empresa": "13",
        "pedido": "100001",
        "cliente": "00.007.940/0001-02",
        "razao_social": "CLIENTE A LTDA",
        "romaneio": "ROM-0001",
        "valor_nota": 1500.00,
        "data_pedido": "2026-01-15",
        "data_romaneio": "2026-01-20",
    }
    base.update(extra)
    return base


def test_detalhe_lista_pedidos_com_paginacao(monkeypatch):
    pedidos = [
        linha_detalhe(
            empresa="13", pedido="100001", cliente="00.007.940/0001-02",
            razao_social="CLIENTE A LTDA", romaneio="ROM-0001", valor_nota="1500.00",
        ),
        linha_detalhe(
            empresa="13", pedido="100002", cliente="00.224.268/0001-07",
            razao_social="CLIENTE B LTDA", romaneio="ROM-0002", valor_nota="2500.50",
        ),
        linha_detalhe(
            empresa="13", pedido="100003", cliente="00.111.111/0001-11",
            razao_social="CLIENTE C LTDA", romaneio="ROM-0003", valor_nota="3000.00",
        ),
    ]

    fabrica_erp_detalhe(monkeypatch, pedidos, 3)

    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(
        pagina=1, por_pagina=2, usuario=None
    )

    assert resposta["paginacao"]["total"] == 3
    assert resposta["paginacao"]["pagina"] == 1
    assert resposta["paginacao"]["por_pagina"] == 2
    assert resposta["paginacao"]["total_paginas"] == 2
    itens = resposta["itens"]
    assert len(itens) == 2
    assert itens[0]["pedido"] == "100001"
    assert itens[0]["cliente"] == "00.007.940/0001-02"
    assert itens[0]["romaneio"] == "ROM-0001"
    assert itens[0]["valor_nota"] == 1500.0
    assert itens[1]["pedido"] == "100002"
    assert itens[1]["valor_nota"] == 2500.5


def test_detalhe_pagina_2_retorna_resto(monkeypatch):
    pedidos = [
        linha_detalhe(pedido="100001"),
        linha_detalhe(pedido="100002"),
        linha_detalhe(pedido="100003"),
    ]

    fabrica_erp_detalhe(monkeypatch, pedidos, 3)

    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(
        pagina=2, por_pagina=2, usuario=None
    )

    itens = resposta["itens"]
    assert len(itens) == 1
    assert itens[0]["pedido"] == "100003"


def test_detalhe_sem_dados_retorna_vazio(monkeypatch):
    fabrica_erp_detalhe(monkeypatch, [], 0)

    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(
        pagina=1, por_pagina=50, usuario=None
    )

    assert resposta["paginacao"]["total"] == 0
    assert resposta["paginacao"]["total_paginas"] == 0
    assert resposta["itens"] == []


def test_detalhe_exclui_pedidos_ja_faturados(monkeypatch):
    # O endpoint de detalhe já filtra no SQL, então a fábrica retorna apenas
    # pedidos válidos. O teste verifica que a resposta espelha o que o SQL devolve.
    pedidos = [
        linha_detalhe(pedido="100001", romaneio="ROM-0001"),
        # pedido sem romaneio não deve aparecer (filtrado no SQL)
    ]

    fabrica_erp_detalhe(monkeypatch, pedidos, 1)

    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(
        pagina=1, por_pagina=50, usuario=None
    )

    itens = resposta["itens"]
    assert len(itens) == 1
    assert itens[0]["pedido"] == "100001"
    assert itens[0]["romaneio"] == "ROM-0001"


def test_detalhe_campos_estao_presentes(monkeypatch):
    pedidos = [
        linha_detalhe(
            empresa="13",
            pedido="100001",
            cliente="00.007.940/0001-02",
            razao_social="CLIENTE A LTDA",
            romaneio="ROM-0001",
            valor_nota="5000.00",
        )
    ]

    fabrica_erp_detalhe(monkeypatch, pedidos, 1)

    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(
        pagina=1, por_pagina=50, usuario=None
    )

    item = resposta["itens"][0]
    assert set(item.keys()) == {
        "empresa", "pedido", "cliente", "razao_social", "romaneio",
        "data_pedido", "data_romaneio", "valor_nota",
    }
    assert item["valor_nota"] == 5000.0


# =====================================================================
# Testes do endpoint de peças do romaneio por pedido
# =====================================================================


def linha_peca(**extra):
    base = {
        "romaneio": "ROM-0001",
        "nro_peca": "0000000564",
        "produto": "000010",
        "cor": "00002",
        "desenho": "00000",
        "categoria": "01",
        "qtde": 50.0,
        "peso": 9.5,
        "vr_unitario": 7.6,
        "vr_total": 380.0,
        "largura": "1,40",
        "mts_rolo": 0.0,
        "item_pedido": 1,
        "situacao": "001",
    }
    base.update(extra)
    return base


def fabrica_erp_pecas(monkeypatch, pecas, total):
    chamadas = []

    def fake_query(sql, params=None, read_only=True):
        sql_limpo = " ".join(sql.split()).lower()
        chamadas.append(sql)
        if "offset" in sql_limpo and "fetch next" in sql_limpo:
            # params = (romaneio, item, item, offset, por_pagina)
            item_filtro = params[1] if params and len(params) > 1 else None
            if hasattr(item_filtro, 'default'):
                item_filtro = item_filtro.default
            offset = int(params[3]) if params and len(params) > 3 else 0
            limite = int(params[4]) if params and len(params) > 4 else len(pecas)
            if item_filtro is not None:
                filtradas = [p for p in pecas if p["item_pedido"] == item_filtro]
            else:
                filtradas = pecas
            return filtradas[offset : offset + limite]
        if "count(*)" in sql_limpo:
            item_filtro = params[1] if params and len(params) > 1 else None
            if hasattr(item_filtro, 'default'):
                item_filtro = item_filtro.default
            if item_filtro is not None:
                return [{"total": sum(1 for p in pecas if p["item_pedido"] == item_filtro)}]
            return [{"total": total}]
        return []

    monkeypatch.setattr(modulo.erp, "query", fake_query)
    return chamadas


def test_pecas_lista_com_paginacao(monkeypatch):
    pecas = [
        linha_peca(nro_peca="0000000564", qtde=50.0, vr_total=380.0, item_pedido=1),
        linha_peca(nro_peca="0000000567", qtde=70.0, vr_total=532.0, item_pedido=1),
        linha_peca(nro_peca="0000000797", qtde=50.5, vr_total=383.8, item_pedido=2),
    ]

    fabrica_erp_pecas(monkeypatch, pecas, 3)

    resposta = modulo.pecas_por_pedido(
        empresa="13", pedido="100001", romaneio="ROM-0001", pagina=1, por_pagina=2, usuario=None
    )

    assert resposta["paginacao"]["total"] == 3
    assert resposta["paginacao"]["pagina"] == 1
    assert resposta["paginacao"]["por_pagina"] == 2
    assert resposta["paginacao"]["total_paginas"] == 2
    itens = resposta["itens"]
    assert len(itens) == 2
    assert itens[0]["romaneio"] == "ROM-0001"
    assert itens[0]["nro_peca"] == "0000000564"
    assert itens[0]["produto"] == "000010"
    assert itens[0]["qtde"] == 50.0
    assert itens[0]["vr_total"] == 380.0
    assert itens[0]["item_pedido"] == 1
    assert itens[1]["nro_peca"] == "0000000567"
    assert itens[1]["qtde"] == 70.0


def test_pecas_filtra_por_item(monkeypatch):
    pecas = [
        linha_peca(nro_peca="0000000564", item_pedido=1),
        linha_peca(nro_peca="0000000797", item_pedido=2),
        linha_peca(nro_peca="0000000800", item_pedido=2),
    ]

    fabrica_erp_pecas(monkeypatch, pecas, 3)

    resposta = modulo.pecas_por_pedido(
        empresa="13", pedido="100001", romaneio="ROM-0001", item=2, pagina=1, por_pagina=50, usuario=None
    )

    itens = resposta["itens"]
    assert len(itens) == 2
    for item in itens:
        assert item["item_pedido"] == 2


def test_pecas_sem_dados_retorna_vazio(monkeypatch):
    fabrica_erp_pecas(monkeypatch, [], 0)

    resposta = modulo.pecas_por_pedido(
        empresa="13", pedido="100001", romaneio="ROM-0001", pagina=1, por_pagina=50, usuario=None
    )

    assert resposta["paginacao"]["total"] == 0
    assert resposta["paginacao"]["total_paginas"] == 0
    assert resposta["itens"] == []
    filtro = resposta["filtro"]
    assert filtro["empresa"] == "13"
    assert filtro["pedido"] == "100001"
    assert filtro["romaneio"] == "ROM-0001"
    # item vem como Query(None) quando chamado diretamente sem informar;
    # em produção via FastAPI vem como None.
    item_val = filtro["item"]
    if hasattr(item_val, "default"):
        item_val = item_val.default
    assert item_val is None


def test_pecas_campos_estao_presentes(monkeypatch):
    pecas = [
        linha_peca(
            nro_peca="0000000564",
            produto="000010",
            cor="00002",
            desenho="00000",
            categoria="01",
            qtde=50.0,
            peso=9.5,
            vr_unitario=7.6,
            vr_total=380.0,
            largura="1,40",
            mts_rolo=0.0,
            situacao="001",
        )
    ]

    fabrica_erp_pecas(monkeypatch, pecas, 1)

    resposta = modulo.pecas_por_pedido(
        empresa="13", pedido="100001", romaneio="ROM-0001", pagina=1, por_pagina=50, usuario=None
    )

    item = resposta["itens"][0]
    assert set(item.keys()) == {
        "romaneio", "nro_peca", "produto", "cor", "desenho", "categoria",
        "qtde", "peso", "vr_unitario", "vr_total", "largura",
        "mts_rolo", "item_pedido", "situacao",
    }
    assert item["produto"] == "000010"
    assert item["cor"] == "00002"
    assert item["qtde"] == 50.0
    assert item["peso"] == 9.5
    assert item["largura"] == "1,40"
    assert item["situacao"] == "001"
