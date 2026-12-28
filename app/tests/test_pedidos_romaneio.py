"""Testes do endpoint /crm/pedidos-romaneio-sem-faturamento (sem tocar no ERP).

O contrato que estes testes protege:

- Consulta nas tabelas base (Car_Romaneio + Car_Itens_Romaneio), nunca na view VW_CarPedidosRomaneioNF;
- Cabecalho separado (`Car_Romaneio.Status = 'S'`): status 'N' fica de fora;
- Itens de venda/faturamento (`Car_Itens_Romaneio.Tipo in ('V', 'F')`);
- Romaneio com pedido preenchido (transferencias internas sem pedido ficam de fora);
- Sem NF de saida (`Fat_Pedido.Nr_Nota` vazio/NULL via Empresa_NF/Pedido_NF);
- Agrupamento por (empresa, pedido, romaneio) e `qtde_pedidos` distintos no resumo;
- Percentual como fracao com precisao (6 casas), ref. ao faturamento de saida do mes;
- Detalhe traz `metros` e `qtde_rolos`; pecas filtram `Tipo in ('V', 'F')`.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from src.api.routers import pedidos_romaneio as modulo


def linha_item_romaneio(**extra):
    """Uma peca (linha de Car_Itens_Romaneio) com os dados do cabecalho/NF/pedido."""
    base = {
        "empresa": "13",
        "pedido": "100001",
        "cliente": "00.007.940/0001-02",
        "razao_social": "CLIENTE TESTE LTDA",
        "romaneio": "ROM001",
        "status": "S",
        "tipo": "V",
        "qtde": 50.0,
        "vr_total": 380.0,
        "nr_nota": None,
        "data_pedido": date(2026, 12, 7),
        "data_romaneio": datetime(2026, 12, 10, 14, 30),
    }
    base.update(extra)
    return base


def _vazio(valor) -> bool:
    return valor is None or str(valor).strip() == ""


def _filtrar_e_agrupar(itens):
    """Replica o WHERE e o GROUP BY de _BASE_FROM_WHERE no fake."""
    grupos: dict[tuple[str, str, str], dict] = {}
    for p in itens:
        if p.get("status") != "S":
            continue
        if _vazio(p.get("romaneio")) or _vazio(p.get("pedido")):
            continue
        if not _vazio(p.get("nr_nota")):
            continue
        if p.get("tipo") not in ("V", "F"):
            continue

        chave = (str(p["empresa"]).strip(), str(p["pedido"]).strip(), str(p["romaneio"]).strip())
        if chave not in grupos:
            grupos[chave] = {
                "empresa": chave[0],
                "pedido": chave[1],
                "romaneio": chave[2],
                "cliente": p.get("cliente"),
                "razao_social": p.get("razao_social"),
                "data_pedido": p.get("data_pedido"),
                "data_romaneio": p.get("data_romaneio"),
                "qtde_rolos": 0,
                "metragem": Decimal("0"),
                "valor_nota": Decimal("0"),
            }
        g = grupos[chave]
        g["qtde_rolos"] += 1
        g["metragem"] += Decimal(str(p.get("qtde") or 0))
        g["valor_nota"] += Decimal(str(p.get("vr_total") or 0))
        if p.get("data_pedido") is not None:
            atual = g["data_pedido"]
            g["data_pedido"] = p["data_pedido"] if atual is None else min(atual, p["data_pedido"])
        if p.get("data_romaneio") is not None:
            atual = g["data_romaneio"]
            g["data_romaneio"] = p["data_romaneio"] if atual is None else max(atual, p["data_romaneio"])
    return list(grupos.values())


def fabrica_erp(monkeypatch, itens_romaneio, faturamento_mes):
    """Simula erp.query avaliando os filtros do SQL sobre linhas cruas das tabelas."""
    chamadas: list[tuple[str, object]] = []

    def fake_query(sql, params=None, read_only=True):
        sql_limpo = " ".join(sql.split()).lower()
        chamadas.append((sql_limpo, params))

        if "car_itens_romaneio i" in sql_limpo and "from dbo.car_romaneio" not in sql_limpo:
            raise AssertionError("Query inesperada neste teste (use fabrica_erp_pecas para pecas)")

        if "as faturamento_mes" in sql_limpo:
            return faturamento_mes

        grupos = _filtrar_e_agrupar(itens_romaneio)

        if "count(*) as total" in sql_limpo and "offset" not in sql_limpo:
            return [{"total": len(grupos)}]

        if "offset" in sql_limpo and "fetch next" in sql_limpo:
            offset = int(params[0]) if params and len(params) > 0 else 0
            limite = int(params[1]) if params and len(params) > 1 else len(grupos)
            return grupos[offset : offset + limite]

        if "car_itens_romaneio cir" in sql_limpo:
            return grupos

        raise AssertionError(f"SQL nao reconhecido no fake: {sql_limpo}")

    monkeypatch.setattr(modulo.erp, "query", fake_query)
    return chamadas


def linha_detalhe(**extra):
    base = {
        "empresa": "13",
        "pedido": "100001",
        "cliente": "00.007.940/0001-02",
        "razao_social": "CLIENTE A LTDA",
        "romaneio": "ROM001",
        "valor_nota": 1500.00,
        "metragem": 120.5,
        "qtde_rolos": 3,
        "data_pedido": datetime(2026, 1, 15, 0, 0),
        "data_romaneio": datetime(2026, 1, 20, 9, 15),
    }
    base.update(extra)
    return base


# =====================================================================
# SQL (estrutura e origem dos dados)
# =====================================================================


def test_sql_usa_tabelas_base_e_nao_a_view():
    for sql in (
        modulo.SQL_PEDIDOS_ROMANEADOS_NAO_FATURADOS,
        modulo.SQL_PEDIDOS_DETALHE,
        modulo.SQL_PEDIDOS_DETALHE_TOTAL,
    ):
        sql_limpo = " ".join(sql.split()).lower()
        assert "vw_carpedidosromaneionf" not in sql_limpo
        assert "from dbo.car_romaneio cr" in sql_limpo
        assert "inner join dbo.car_itens_romaneio cir" in sql_limpo
        assert "left join dbo.fat_pedido fp on fp.empresa = cr.empresa_nf and fp.pedido = cr.pedido_nf" in sql_limpo
        assert "cr.status = 's'" in sql_limpo
        assert "cir.tipo in ('v', 'f')" in sql_limpo
        assert "ltrim(rtrim(cir.pedido)) <> ''" in sql_limpo
        assert "(fp.nr_nota is null or ltrim(rtrim(fp.nr_nota)) = '')" in sql_limpo


def test_sql_faturamento_mes_filtra_somente_saida():
    sql_limpo = " ".join(modulo.SQL_FATURAMENTO_MES.split()).lower()
    assert "p.flag_emitido = '1'" in sql_limpo
    assert "p.ent_sai = 's'" in sql_limpo
    assert "p.data_emissao >= ?" in sql_limpo
    assert "p.data_emissao < ?" in sql_limpo


def test_sql_pecas_filtra_tipo_e_romaneio_direto():
    for sql in (modulo.SQL_PECAS_POR_PEDIDO, modulo.SQL_PECAS_POR_PEDIDO_TOTAL):
        sql_limpo = " ".join(sql.split()).lower()
        assert "where i.romaneio = ?" in sql_limpo
        assert "and i.tipo in ('v', 'f')" in sql_limpo
        assert "vw_carpedidosromaneionf" not in sql_limpo


# =====================================================================
# Resumo
# =====================================================================


def test_pedidos_romaneados_nao_faturados_entram_na_lista(monkeypatch):
    hoje = date.today()
    primeiro = hoje.replace(day=1)
    itens = [
        # Pedido 100001 no romaneio ROM001: 2 pecas
        linha_item_romaneio(pedido="100001", romaneio="ROM001", qtde=50.0, vr_total=380.0, razao_social="CLIENTE A LTDA"),
        linha_item_romaneio(pedido="100001", romaneio="ROM001", qtde=70.0, vr_total=532.0, razao_social="CLIENTE A LTDA"),
        # Pedido 100002 no romaneio ROM002: 1 peca
        linha_item_romaneio(
            pedido="100002", romaneio="ROM002", cliente="00.224.268/0001-07",
            razao_social="CLIENTE B LTDA", qtde=100.0, vr_total=1500.50,
        ),
    ]
    faturamento_mes = [{"faturamento_mes": "20000.00"}]
    chamadas = fabrica_erp(monkeypatch, itens, faturamento_mes)

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 2
    resumo = resposta["resumo"]
    assert resumo["valor_total_pedidos"] == pytest.approx(2412.50)
    assert resumo["metragem_total"] == pytest.approx(220.0)
    assert resumo["qtde_pedidos"] == 2
    assert resumo["qtde_rolos_romaneados"] == 3
    assert resumo["percentual_faturamento_atual"] == pytest.approx(2412.50 / 20000.0, abs=1e-6)
    assert resumo["mes_referencia"] == primeiro.isoformat()

    # Parametros do faturamento do mes: primeiro dia do mes e primeiro dia do mes seguinte
    chamada_fat = next(c for c in chamadas if "as faturamento_mes" in c[0])
    assert chamada_fat[1] == (primeiro.isoformat(), modulo._mes_referencia(None)[1].isoformat())


def test_mesmo_pedido_em_dois_romaneios_conta_um_pedido_mas_soma_valores(monkeypatch):
    itens = [
        linha_item_romaneio(pedido="100001", romaneio="ROM001", qtde=50.0, vr_total=380.0),
        linha_item_romaneio(pedido="100001", romaneio="ROM001", qtde=50.0, vr_total=380.0),
        linha_item_romaneio(pedido="100001", romaneio="ROM002", qtde=100.0, vr_total=760.0),
    ]
    fabrica_erp(monkeypatch, itens, [{"faturamento_mes": "10000.00"}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    resumo = resposta["resumo"]
    assert resumo["qtde_pedidos"] == 1
    assert resposta["paginacao"]["total"] == 1
    assert resumo["qtde_rolos_romaneados"] == 3
    assert resumo["metragem_total"] == pytest.approx(200.0)
    assert resumo["valor_total_pedidos"] == pytest.approx(1520.0)


def test_romaneio_nao_separado_status_diferente_de_s_fica_de_fora(monkeypatch):
    itens = [
        linha_item_romaneio(pedido="100001", romaneio="ROM001", status="S"),
        linha_item_romaneio(pedido="100002", romaneio="ROM002", status="N"),
        linha_item_romaneio(pedido="100003", romaneio="ROM003", status=None),
    ]
    fabrica_erp(monkeypatch, itens, [{"faturamento_mes": "10000.00"}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["resumo"]["qtde_pedidos"] == 1
    assert resposta["paginacao"]["total"] == 1


def test_romaneio_sem_pedido_transferencia_interna_fica_de_fora(monkeypatch):
    itens = [
        linha_item_romaneio(pedido="", romaneio="017145", qtde=200.0, vr_total=5624.0),
        linha_item_romaneio(pedido="   ", romaneio="017146", qtde=10.0, vr_total=100.0),
        linha_item_romaneio(pedido=None, romaneio="017147"),
        linha_item_romaneio(pedido="00007254", romaneio="017887", vr_total=9577.32, qtde=1319.6),
    ]
    fabrica_erp(monkeypatch, itens, [{"faturamento_mes": "10000.00"}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    resumo = resposta["resumo"]
    assert resumo["qtde_pedidos"] == 1
    assert resumo["valor_total_pedidos"] == 9577.32
    assert resumo["metragem_total"] == 1319.6


def test_item_tipo_fora_de_v_ou_f_fica_de_fora(monkeypatch):
    itens = [
        linha_item_romaneio(pedido="100001", romaneio="ROM001", tipo="V", qtde=10.0, vr_total=100.0),
        linha_item_romaneio(pedido="100001", romaneio="ROM001", tipo="F", qtde=20.0, vr_total=200.0),
        linha_item_romaneio(pedido="100001", romaneio="ROM001", tipo="T", qtde=999.0, vr_total=9999.0),
    ]
    fabrica_erp(monkeypatch, itens, [{"faturamento_mes": "10000.00"}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    resumo = resposta["resumo"]
    assert resumo["qtde_pedidos"] == 1
    assert resumo["qtde_rolos_romaneados"] == 2
    assert resumo["metragem_total"] == 30.0
    assert resumo["valor_total_pedidos"] == 300.0


def test_pedido_ja_faturado_fica_de_fora(monkeypatch):
    itens = [
        linha_item_romaneio(pedido="100001", romaneio="ROM001", nr_nota="008881"),
        linha_item_romaneio(pedido="100002", romaneio="ROM002", nr_nota="  "),
        linha_item_romaneio(pedido="100003", romaneio="ROM003", nr_nota=None),
    ]
    fabrica_erp(monkeypatch, itens, [{"faturamento_mes": "10000.00"}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 2
    assert resposta["resumo"]["qtde_pedidos"] == 2


def test_pedido_sem_romaneio_fica_de_fora(monkeypatch):
    itens = [
        linha_item_romaneio(pedido="100001", romaneio=None),
        linha_item_romaneio(pedido="100001", romaneio=""),
        linha_item_romaneio(pedido="100001", romaneio="   "),
    ]
    fabrica_erp(monkeypatch, itens, [{"faturamento_mes": "10000.00"}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["paginacao"]["total"] == 0
    assert resposta["resumo"]["qtde_pedidos"] == 0


def test_percentual_usa_precisao_de_seis_casas(monkeypatch):
    itens = [linha_item_romaneio(vr_total="123.456", qtde=1)]
    fabrica_erp(monkeypatch, itens, [{"faturamento_mes": "100000.00"}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    # 123.456 / 100000 = 0.00123456 -> arredondado para 6 casas = 0.001235 (nao 0.0!)
    assert resposta["resumo"]["percentual_faturamento_atual"] == 0.001235
    assert resposta["resumo"]["percentual_faturamento_atual"] != 0.0


def test_faturamento_mes_zero_nao_gera_divisao_por_zero(monkeypatch):
    itens = [linha_item_romaneio(vr_total=500.0)]
    fabrica_erp(monkeypatch, itens, [{"faturamento_mes": "0.00"}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data=None, usuario=None)

    assert resposta["resumo"]["percentual_faturamento_atual"] == 0.0
    assert resposta["resumo"]["valor_total_pedidos"] == 500.0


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
    chamadas = fabrica_erp(monkeypatch, [], [{"faturamento_mes": "0.00"}])

    resposta = modulo.pedidos_romaneio_sem_faturamento(data="2026-10-15", usuario=None)
    assert resposta["resumo"]["mes_referencia"] == "2026-10-01"
    chamada_fat = next(c for c in chamadas if "as faturamento_mes" in c[0])
    assert chamada_fat[1] == ("2026-10-01", "2026-11-01")


# =====================================================================
# Detalhe (paginado)
# =====================================================================


def fabrica_erp_detalhe(monkeypatch, pedidos_detalhe, total=None):
    chamadas = []
    total_real = len(pedidos_detalhe) if total is None else total

    def fake_query(sql, params=None, read_only=True):
        sql_limpo = " ".join(sql.split()).lower()
        chamadas.append(sql_limpo)
        assert "vw_carpedidosromaneionf" not in sql_limpo
        if "offset" in sql_limpo and "fetch next" in sql_limpo:
            offset = int(params[0]) if params and len(params) > 0 else 0
            limite = int(params[1]) if params and len(params) > 1 else len(pedidos_detalhe)
            return pedidos_detalhe[offset : offset + limite]
        if "count(*)" in sql_limpo:
            return [{"total": total_real}]
        return []

    monkeypatch.setattr(modulo.erp, "query", fake_query)
    return chamadas


def test_detalhe_lista_pedidos_com_paginacao(monkeypatch):
    pedidos = [
        linha_detalhe(pedido="100001", valor_nota="1500.00", metragem="120.5", qtde_rolos=3),
        linha_detalhe(pedido="100002", valor_nota="2500.50", metragem="250.25", qtde_rolos=5),
        linha_detalhe(pedido="100003", valor_nota="3000.00", metragem="300", qtde_rolos=6),
    ]
    fabrica_erp_detalhe(monkeypatch, pedidos, 3)

    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(pagina=1, por_pagina=2, usuario=None)

    assert resposta["paginacao"] == {"total": 3, "pagina": 1, "por_pagina": 2, "total_paginas": 2}
    itens = resposta["itens"]
    assert len(itens) == 2
    assert itens[0]["pedido"] == "100001"
    assert itens[0]["valor_nota"] == 1500.0
    assert itens[0]["metros"] == 120.5
    assert itens[0]["qtde_rolos"] == 3
    assert itens[0]["data_pedido"] == "2026-01-15"
    assert itens[0]["data_romaneio"] == "2026-01-20"
    assert itens[1]["pedido"] == "100002"
    assert itens[1]["metros"] == 250.25


def test_detalhe_pagina_2_retorna_resto(monkeypatch):
    pedidos = [
        linha_detalhe(pedido="100001"),
        linha_detalhe(pedido="100002"),
        linha_detalhe(pedido="100003"),
    ]
    fabrica_erp_detalhe(monkeypatch, pedidos, 3)

    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(pagina=2, por_pagina=2, usuario=None)

    assert resposta["paginacao"]["pagina"] == 2
    itens = resposta["itens"]
    assert len(itens) == 1
    assert itens[0]["pedido"] == "100003"


def test_detalhe_sem_dados_retorna_vazio(monkeypatch):
    fabrica_erp_detalhe(monkeypatch, [], 0)

    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(pagina=1, por_pagina=50, usuario=None)

    assert resposta["paginacao"]["total"] == 0
    assert resposta["paginacao"]["total_paginas"] == 0
    assert resposta["itens"] == []


def test_detalhe_campos_estao_presentes(monkeypatch):
    pedidos = [
        linha_detalhe(
            empresa="13", pedido="100001", cliente="00.007.940/0001-02",
            razao_social="CLIENTE A LTDA", romaneio="ROM001",
            valor_nota="5000.00", metragem=750.5, qtde_rolos=22,
            data_pedido=date(2026, 12, 7), data_romaneio="2026-12-10 08:00:00",
        )
    ]
    fabrica_erp_detalhe(monkeypatch, pedidos, 1)

    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(pagina=1, por_pagina=50, usuario=None)

    item = resposta["itens"][0]
    assert set(item.keys()) == {
        "empresa", "pedido", "cliente", "razao_social", "romaneio",
        "data_pedido", "data_romaneio", "valor_nota", "metros", "qtde_rolos",
    }
    assert item["valor_nota"] == 5000.0
    assert item["metros"] == 750.5
    assert item["qtde_rolos"] == 22
    assert item["data_pedido"] == "2026-12-07"
    assert item["data_romaneio"] == "2026-12-10"


def test_detalhe_aplica_mesmos_filtros_do_sql(monkeypatch):
    """Integracao do fake com o WHERE real do SQL (agrupamento + filtros)."""
    itens = [
        linha_item_romaneio(pedido="100001", romaneio="ROM001", qtde=40.0, vr_total=300.0),
        linha_item_romaneio(pedido="100001", romaneio="ROM001", qtde=60.0, vr_total=450.0),
        linha_item_romaneio(pedido="100002", romaneio="ROM002", status="N"),
        linha_item_romaneio(pedido="", romaneio="ROM003"),
    ]

    def fake_query(sql, params=None, read_only=True):
        sql_limpo = " ".join(sql.split()).lower()
        grupos = _filtrar_e_agrupar(itens)
        if "count(*) as total" in sql_limpo and "offset" not in sql_limpo:
            return [{"total": len(grupos)}]
        return grupos

    monkeypatch.setattr(modulo.erp, "query", fake_query)
    resposta = modulo.pedidos_romaneio_sem_faturamento_detalhe(pagina=1, por_pagina=50, usuario=None)

    assert resposta["paginacao"]["total"] == 1
    assert len(resposta["itens"]) == 1
    item = resposta["itens"][0]
    assert item["pedido"] == "100001"
    assert item["qtde_rolos"] == 2
    assert item["metros"] == 100.0
    assert item["valor_nota"] == 750.0


# =====================================================================
# Pecas do romaneio por pedido
# =====================================================================


def linha_peca(**extra):
    base = {
        "romaneio": "ROM001",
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


def fabrica_erp_pecas(monkeypatch, pecas):
    chamadas = []

    def fake_query(sql, params=None, read_only=True):
        sql_limpo = " ".join(sql.split()).lower()
        chamadas.append((sql_limpo, params))
        item_filtro = params[1] if params and len(params) > 1 else None
        if hasattr(item_filtro, "default"):
            item_filtro = item_filtro.default
        romaneio_filtro = str(params[0]).strip() if params and params[0] is not None else None
        filtradas = [
            p for p in pecas
            if (romaneio_filtro is None or str(p["romaneio"]).strip() == romaneio_filtro)
            and (item_filtro is None or p["item_pedido"] == item_filtro)
        ]
        if "offset" in sql_limpo and "fetch next" in sql_limpo:
            offset = int(params[3]) if params and len(params) > 3 else 0
            limite = int(params[4]) if params and len(params) > 4 else len(filtradas)
            return filtradas[offset : offset + limite]
        if "count(*)" in sql_limpo:
            return [{"total": len(filtradas)}]
        return []

    monkeypatch.setattr(modulo.erp, "query", fake_query)
    return chamadas


def test_pecas_lista_com_paginacao(monkeypatch):
    pecas = [
        linha_peca(nro_peca="0000000564", qtde=50.0, vr_total=380.0, item_pedido=1),
        linha_peca(nro_peca="0000000567", qtde=70.0, vr_total=532.0, item_pedido=1),
        linha_peca(nro_peca="0000000797", qtde=50.5, vr_total=383.8, item_pedido=2),
    ]
    fabrica_erp_pecas(monkeypatch, pecas)

    resposta = modulo.pecas_por_pedido(
        empresa="13", pedido="100001", romaneio="ROM001", item=None, pagina=1, por_pagina=2, usuario=None
    )

    assert resposta["paginacao"]["total"] == 3
    assert resposta["paginacao"]["pagina"] == 1
    assert resposta["paginacao"]["por_pagina"] == 2
    assert resposta["paginacao"]["total_paginas"] == 2
    itens = resposta["itens"]
    assert len(itens) == 2
    assert itens[0]["romaneio"] == "ROM001"
    assert itens[0]["nro_peca"] == "0000000564"
    assert itens[0]["produto"] == "000010"
    assert itens[0]["qtde"] == 50.0
    assert itens[0]["vr_total"] == 380.0
    assert itens[0]["item_pedido"] == 1
    assert itens[1]["nro_peca"] == "0000000567"
    assert itens[1]["qtde"] == 70.0


def test_pecas_total_reflete_todas_as_paginas_do_romaneio(monkeypatch):
    # Caso real do romaneio 017963: 55 pecas — 50 na pagina 1, 5 na pagina 2,
    # e total sempre 55 (bate com qtde_rolos do detalhe).
    pecas = [linha_peca(nro_peca=f"{i:010d}", romaneio="017963") for i in range(1, 56)]
    chamadas = fabrica_erp_pecas(monkeypatch, pecas)

    p1 = modulo.pecas_por_pedido(
        empresa="13", pedido="00007302", romaneio="017963", item=None, pagina=1, por_pagina=50, usuario=None
    )
    p2 = modulo.pecas_por_pedido(
        empresa="13", pedido="00007302", romaneio="017963", item=None, pagina=2, por_pagina=50, usuario=None
    )

    assert p1["paginacao"]["total"] == 55
    assert len(p1["itens"]) == 50
    assert p1["paginacao"]["total_paginas"] == 2
    assert p2["paginacao"]["total"] == 55
    assert len(p2["itens"]) == 5
    assert all(c[1][0] == "017963" for c in chamadas)


def test_pecas_filtra_por_item(monkeypatch):
    pecas = [
        linha_peca(nro_peca="0000000564", item_pedido=1),
        linha_peca(nro_peca="0000000797", item_pedido=2),
        linha_peca(nro_peca="0000000800", item_pedido=2),
    ]
    fabrica_erp_pecas(monkeypatch, pecas)

    resposta = modulo.pecas_por_pedido(
        empresa="13", pedido="100001", romaneio="ROM001", item=2, pagina=1, por_pagina=50, usuario=None
    )

    itens = resposta["itens"]
    assert len(itens) == 2
    assert resposta["paginacao"]["total"] == 2
    for item in itens:
        assert item["item_pedido"] == 2


def test_pecas_sem_dados_retorna_vazio(monkeypatch):
    fabrica_erp_pecas(monkeypatch, [])

    resposta = modulo.pecas_por_pedido(
        empresa="13", pedido="100001", romaneio="ROM001", item=None, pagina=1, por_pagina=50, usuario=None
    )

    assert resposta["paginacao"]["total"] == 0
    assert resposta["paginacao"]["total_paginas"] == 0
    assert resposta["itens"] == []
    filtro = resposta["filtro"]
    assert filtro["empresa"] == "13"
    assert filtro["pedido"] == "100001"
    assert filtro["romaneio"] == "ROM001"
    assert filtro["item"] is None


def test_pecas_campos_estao_presentes(monkeypatch):
    pecas = [linha_peca()]
    fabrica_erp_pecas(monkeypatch, pecas)

    resposta = modulo.pecas_por_pedido(
        empresa="13", pedido="100001", romaneio="ROM001", item=None, pagina=1, por_pagina=50, usuario=None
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

