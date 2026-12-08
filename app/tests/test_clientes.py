"""Testes do endpoint /crm/clientes (sem tocar no ERP).

O contrato que estes testes protegem:

- 1 item por cliente (produtos do ultimo faturamento agregados numa string);
- linhas de composicao/cor (`Cod_Produto` vazio) nao entram na lista de produtos;
- produtos repetidos na mesma nota sao deduplicados;
- `ultimo_faturamento`/`valor_total_faturamento` vem da nota mais recente;
- clientes sem faturamento continuam na lista, com os campos nulos;
- `por_pagina = 0` devolve tudo; `> 0` pagina a lista.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from src.api.routers import clientes as modulo


def linha_cliente(**extra):
    base = {
        "codigo_cliente": "00.007.940/0001-02",
        "razao_social": "TALENTU S MOVEIS LTDA",
        "cgc": "00.007.940/0001-02",
        "email": None,
        "ddd1": "(017",
        "fone1": ") 3421-8083",
        "endereco": "AV FERES CURY,221",
        "bairro": "CENTRO",
        "cep": "15500-000",
        "numero": "221",
        "complemento": None,
        "cidade": "VOTUPORANGA",
        "uf": "SP",
        "ddd2": None,
        "fone2": None,
        "whatsapp": None,
        "contato": None,
        "ramo": None,
        "email_fatura": None,
        "insc_estadual": None,
        "inscricao_municipal": None,
        "site": None,
        "tipo_entidade": "C",
        "inativo": "N",
        "bloqueado": "N",
        "data_emissao": None,
        "nr_nota": None,
        "vr_nota": None,
        "cod_produto": None,
        "des_produto": None,
    }
    base.update(extra)
    return base


def fabrica_erp(monkeypatch, linhas):
    chamadas = []

    def fake_query(sql, params=None, read_only=True):
        chamadas.append(sql)
        return linhas

    monkeypatch.setattr(modulo.erp, "query", fake_query)
    return chamadas


def test_uma_linha_por_cliente_com_produtos_agregados(monkeypatch):
    data = datetime(2025, 1, 23)
    linhas = [
        linha_cliente(
            data_emissao=data,
            nr_nota="008881",
            vr_nota=Decimal("7349.1900"),
            cod_produto="000019",
            des_produto="VELUDO JAGUAR",
        ),
        linha_cliente(
            data_emissao=data,
            nr_nota="008881",
            vr_nota=Decimal("7349.1900"),
            cod_produto="000015",
            des_produto="VELUDINHO",
        ),
        # mesma nota, produto repetido -> deduplicar
        linha_cliente(
            data_emissao=data,
            nr_nota="008881",
            vr_nota=Decimal("7349.1900"),
            cod_produto="000019",
            des_produto="VELUDO JAGUAR",
        ),
        # composicao/cor (Cod_Produto vazio) -> ignorar
        linha_cliente(
            data_emissao=data,
            nr_nota="008881",
            vr_nota=Decimal("7349.1900"),
            cod_produto="",
            des_produto="100% POLIESTER",
        ),
    ]
    fabrica_erp(monkeypatch, linhas)

    resposta = modulo.listar_clientes(busca=None, pagina=1, por_pagina=0, usuario=None)

    assert resposta["paginacao"]["total"] == 1
    itens = resposta["itens"]
    assert len(itens) == 1
    item = itens[0]
    assert item["produtos_ultimo_faturamento"] == "000019-VELUDO JAGUAR, 000015-VELUDINHO"
    assert item["ultimo_faturamento"] == data
    assert item["valor_total_faturamento"] == pytest.approx(7349.19)
    assert item["cnpj"] == "00.007.940/0001-02"
    assert item["nome"] == "TALENTU S MOVEIS LTDA"


def test_cliente_sem_faturamento_permanece_na_lista(monkeypatch):
    fabrica_erp(monkeypatch, [linha_cliente()])

    resposta = modulo.listar_clientes(busca=None, pagina=1, por_pagina=0, usuario=None)

    assert len(resposta["itens"]) == 1
    item = resposta["itens"][0]
    assert item["ultimo_faturamento"] is None
    assert item["valor_total_faturamento"] is None
    assert item["produtos_ultimo_faturamento"] is None


def test_clientes_distintos_nao_se_misturam(monkeypatch):
    data_a = datetime(2025, 1, 23)
    data_b = datetime(2026, 8, 20)
    linhas = [
        linha_cliente(
            data_emissao=data_a,
            nr_nota="008881",
            vr_nota=Decimal("100.00"),
            cod_produto="000019",
            des_produto="VELUDO JAGUAR",
        ),
        linha_cliente(
            codigo_cliente="00.224.268/0001-07",
            cgc="00.224.268/0001-07",
            razao_social="OUTRO CLIENTE",
            data_emissao=data_b,
            nr_nota="012310",
            vr_nota=Decimal("200.00"),
            cod_produto="000014",
            des_produto="VELUDO CONFORT",
        ),
    ]
    fabrica_erp(monkeypatch, linhas)

    resposta = modulo.listar_clientes(busca=None, pagina=1, por_pagina=0, usuario=None)
    por_cnpj = {i["cnpj"]: i for i in resposta["itens"]}

    assert len(por_cnpj) == 2
    assert por_cnpj["00.007.940/0001-02"]["produtos_ultimo_faturamento"] == "000019-VELUDO JAGUAR"
    assert por_cnpj["00.224.268/0001-07"]["produtos_ultimo_faturamento"] == "000014-VELUDO CONFORT"
    assert por_cnpj["00.224.268/0001-07"]["valor_total_faturamento"] == pytest.approx(200.0)


def test_por_pagina_zero_devolve_tudo_e_paginacao_corta(monkeypatch):
    linhas = [
        linha_cliente(codigo_cliente=f"00.000.00{i}/0001-02", cgc=f"00.000.00{i}/0001-02")
        for i in range(3)
    ]
    fabrica_erp(monkeypatch, linhas)

    tudo = modulo.listar_clientes(busca=None, pagina=1, por_pagina=0, usuario=None)
    assert tudo["paginacao"]["total"] == 3
    assert len(tudo["itens"]) == 3

    pagina_2 = modulo.listar_clientes(busca=None, pagina=2, por_pagina=2, usuario=None)
    assert pagina_2["paginacao"]["total"] == 3
    assert pagina_2["paginacao"]["total_paginas"] == 2
    assert len(pagina_2["itens"]) == 1


def test_campos_de_cadastro_sao_mapeados(monkeypatch):
    fabrica_erp(
        monkeypatch,
        [
            linha_cliente(
                email="compras@talentu.com.br",
                email_fatura="S",
                ddd2="(017",
                fone2=") 99999-0000",
                whatsapp="17988887777",
                contato="JOAO DA SILVA",
                ramo="MOVEIS",
                bairro="CENTRO",
                cep="15500-000",
                numero="221",
                complemento="SALA 2",
                insc_estadual="123456789",
                inscricao_municipal="98765",
                site="www.talentu.com.br",
            )
        ],
    )

    item = modulo.listar_clientes(busca=None, pagina=1, por_pagina=0, usuario=None)["itens"][0]

    assert item["email_nf"] == "compras@talentu.com.br"
    assert item["celular"] == "017 99999-0000"
    assert item["contato"] == "JOAO DA SILVA"
    assert item["segmento"] == "MOVEIS"
    assert item["bairro"] == "CENTRO"
    assert item["cep"] == "15500-000"
    assert item["numero"] == "221"
    assert item["complemento"] == "SALA 2"
    assert item["inscricao_estadual"] == "123456789"
    assert item["inscricao_municipal"] == "98765"
    assert item["site"] == "www.talentu.com.br"


def test_celular_cai_no_whatsapp_e_email_nf_respeita_a_flag(monkeypatch):
    fabrica_erp(
        monkeypatch,
        [
            linha_cliente(
                email="contato@talentu.com.br",
                email_fatura="N",
                whatsapp="17977776666",
            )
        ],
    )

    item = modulo.listar_clientes(busca=None, pagina=1, por_pagina=0, usuario=None)["itens"][0]

    assert item["email_nf"] is None
    assert item["celular"] == "17977776666"


def test_busca_vai_para_o_where_com_parametros(monkeypatch):
    chamadas = fabrica_erp(monkeypatch, [])

    modulo.listar_clientes(busca="TALENTU", pagina=1, por_pagina=0, usuario=None)

    assert "c.Razao_Nome_Cliente like ?" in chamadas[0]
