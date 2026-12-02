"""Testes do detalhe de Contas a Pagar Programado: titulos em aberto do card."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.api.routers import contas_pagar_programado_detalhe as detalhe
from src.api.routers import kpis

client = TestClient(app)
DATA = "2026-12-02"


def _linha(
    documento: str = "000001",
    parcela: str = "01",
    serie: str = "U   ",
    fornecedor: str = "00055",
    tipo_fornecedor: str = "0",
    razao: str = "FORNECEDOR TESTE                       ",
    empresa: str = "13",
    vencimento: str = "2026-12-10",
    valor: str = "100.00",
    baixas: str = "0",
    saldo: str | None = None,
    referente: str = "REFERENTE TESTE                       ",
) -> dict:
    valor_decimal = Decimal(valor)
    return {
        "Empresa": empresa,
        "Documento": documento,
        "Serie": serie,
        "Parcela": parcela,
        "Emissao": datetime.fromisoformat("2026-11-20"),
        "Vencimento": datetime.fromisoformat(vencimento),
        "Fornecedor": fornecedor,
        "Tipo_Fornec": tipo_fornecedor,
        "Razao_Nome_Cliente": razao,
        "Total_Doc": valor_decimal,
        "Valor_Parcela": valor_decimal,
        "Valor_Baixas": Decimal(baixas),
        "Valor_Saldo": Decimal(saldo) if saldo is not None else valor_decimal - Decimal(baixas),
        "Referente": referente,
    }


def _totais(
    documentos: int = 0,
    valor: str = "0",
    documentos_mes: int = 0,
    valor_mes: str = "0",
) -> dict:
    return {
        "documentos": documentos,
        "valor": Decimal(valor),
        "documentos_mes": documentos_mes,
        "valor_mes": Decimal(valor_mes),
    }


@pytest.fixture(autouse=True)
def sem_auth(monkeypatch):
    monkeypatch.setenv("API_AUTENTICACAO_EXIGIDA", "false")


@pytest.fixture
def erp_mock(monkeypatch):
    def montar(itens=(), totais=None):
        chamadas: list[tuple[str, tuple]] = []

        def query(sql: str, params=None):
            if sql is detalhe.SQL_TOTAIS:
                chamadas.append(("totais", tuple(params or ())))
                return [totais or _totais()]
            if sql is detalhe.SQL_ITENS:
                chamadas.append(("itens", tuple(params or ())))
                return list(itens)
            raise AssertionError("consulta inesperada")

        monkeypatch.setattr(detalhe.erp, "query", query)
        return chamadas

    return montar


class TestRota:
    def test_devolve_totais_do_card_e_os_itens_da_mesma_janela(self, erp_mock):
        chamadas = erp_mock(
            [_linha(documento="A", valor="100"), _linha(documento="B", valor="50")],
            _totais(documentos=2, valor="150", documentos_mes=2, valor_mes="150"),
        )
        corpo = client.get(
            "/contas-pagar-programado-detalhe", params={"data": DATA}
        ).json()

        assert corpo["referencia"]["hoje"] == DATA
        assert corpo["referencia"]["mes"] == "2026-12"
        assert corpo["referencia"]["rotulo"] == "dezembro/2026"
        assert corpo["referencia"]["periodo"] == "01/12/2026 a 31/12/2026"
        assert corpo["totais"] == {
            "documentos": 2,
            "valor": 150.0,
            "documentos_mes": 2,
            "valor_mes": 150.0,
            "documentos_vencidos_mes": 0,
            "valor_vencidos_mes": 0.0,
            "parcelas": 2,
        }
        assert len(corpo["itens"]) == 2
        assert [tipo for tipo, _ in chamadas] == ["totais", "itens"]
        assert chamadas[0][1] == (
            date(2027, 1, 1),
            date(2027, 1, 1),
            date(2026, 12, 1),
            date(2050, 12, 31),
        )
        assert chamadas[1][1] == (date(2026, 12, 1), date(2050, 12, 31))

    def test_usa_exatamente_a_consulta_de_total_do_card(self):
        assert detalhe.SQL_TOTAIS is kpis.SQL_PAGAR_PROGRAMADO

    def test_documento_com_duas_parcelas_conta_uma_vez(self, erp_mock):
        erp_mock(
            [
                _linha(documento="DOC1", parcela="01", valor="100"),
                _linha(documento="DOC1", parcela="02", valor="50"),
            ],
            _totais(documentos=1, valor="150", documentos_mes=1, valor_mes="150"),
        )
        corpo = client.get(
            "/contas-pagar-programado-detalhe", params={"data": DATA}
        ).json()

        assert corpo["totais"]["documentos"] == 1
        assert corpo["totais"]["documentos_mes"] == 1
        assert corpo["totais"]["parcelas"] == 2
        assert sum(item["valor_parcela"] for item in corpo["itens"]) == 150.0

    def test_titulo_parcial_usa_valor_parcela_e_mostra_saldo(self, erp_mock):
        erp_mock(
            [_linha(valor="100", baixas="40", saldo="60")],
            _totais(documentos=1, valor="100", documentos_mes=1, valor_mes="100"),
        )
        corpo = client.get(
            "/contas-pagar-programado-detalhe", params={"data": DATA}
        ).json()

        item = corpo["itens"][0]
        assert item["valor_parcela"] == 100.0
        assert item["valor_baixado"] == 40.0
        assert item["valor_saldo"] == 60.0
        assert corpo["totais"]["valor"] == 100.0

    def test_limpa_espacos_dos_campos_char(self, erp_mock):
        erp_mock([_linha()], _totais(documentos=1, valor="100"))
        corpo = client.get(
            "/contas-pagar-programado-detalhe", params={"data": DATA}
        ).json()
        item = corpo["itens"][0]
        assert item["serie"] == "U"
        assert item["razao_social"] == "FORNECEDOR TESTE"
        assert item["referente"] == "REFERENTE TESTE"
        assert item["emissao"] == "2026-11-20"
        assert item["vencimento"] == "2026-12-10"

    def test_sem_titulos_devolve_listas_vazias(self, erp_mock):
        erp_mock([], _totais())
        corpo = client.get(
            "/contas-pagar-programado-detalhe", params={"data": DATA}
        ).json()

        assert corpo["itens"] == []
        assert corpo["por_fornecedor"] == []
        assert corpo["por_mes"] == []
        assert corpo["por_empresa"] == []
        assert corpo["por_situacao"] == []
        assert corpo["totais"]["parcelas"] == 0


class TestSituacoes:
    def test_classifica_vencido_hoje_no_mes_e_futuro(self, erp_mock):
        erp_mock(
            [
                _linha(documento="A", vencimento="2026-12-01"),
                _linha(documento="B", vencimento="2026-12-02"),
                _linha(documento="C", vencimento="2026-12-20"),
                _linha(documento="D", vencimento="2027-01-15"),
            ],
            _totais(documentos=4, valor="400"),
        )
        corpo = client.get(
            "/contas-pagar-programado-detalhe", params={"data": DATA}
        ).json()
        itens = {item["documento"]: item for item in corpo["itens"]}

        assert itens["A"]["situacao"] == "VENCIDO"
        assert itens["A"]["dias_atraso"] == 1
        assert itens["A"]["dias_a_vencer"] == 0
        assert itens["B"]["situacao"] == "VENCE_HOJE"
        assert itens["C"]["situacao"] == "VENCE_NO_MES"
        assert itens["D"]["situacao"] == "A_VENCER"
        assert itens["D"]["dias_a_vencer"] == 44

    def test_vencidos_do_mes_saem_da_contagem_distinta_de_documentos(self, erp_mock):
        erp_mock(
            [
                _linha(documento="DOC1", parcela="01", vencimento="2026-12-01"),
                _linha(documento="DOC1", parcela="02", vencimento="2026-12-03"),
                _linha(documento="DOC2", vencimento="2026-12-20"),
                _linha(documento="DOC3", vencimento="2027-01-10"),
            ],
            _totais(documentos=3, valor="400", documentos_mes=3, valor_mes="400"),
        )
        corpo = client.get(
            "/contas-pagar-programado-detalhe", params={"data": DATA}
        ).json()

        assert corpo["totais"]["documentos_vencidos_mes"] == 1
        assert corpo["totais"]["valor_vencidos_mes"] == 100.0


class TestAgrupamentos:
    def test_fornecedor_usa_codigo_e_tipo_e_soma_parcelas(self, erp_mock):
        erp_mock(
            [
                _linha(documento="A", fornecedor="1", razao="ALFA", valor="100"),
                _linha(documento="B", fornecedor="1", razao="ALFA", valor="50"),
                _linha(
                    documento="C",
                    fornecedor="1",
                    tipo_fornecedor="1",
                    razao="ALFA",
                    valor="25",
                ),
            ],
            _totais(documentos=3, valor="175"),
        )
        corpo = client.get(
            "/contas-pagar-programado-detalhe", params={"data": DATA}
        ).json()

        assert corpo["por_fornecedor"][0] == {
            "chave": "0:1",
            "fornecedor": "1",
            "tipo_fornecedor": "0",
            "razao_social": "ALFA",
            "parcelas": 2,
            "valor": 150.0,
        }
        assert corpo["por_fornecedor"][1]["chave"] == "1:1"
        assert corpo["por_fornecedor"][1]["valor"] == 25.0

    def test_por_mes_empresa_e_situacao(self, erp_mock):
        erp_mock(
            [
                _linha(documento="A", vencimento="2026-12-01", empresa="13", valor="100"),
                _linha(documento="B", vencimento="2026-12-20", empresa="14", valor="50"),
                _linha(documento="C", vencimento="2027-01-10", empresa="13", valor="25"),
            ],
            _totais(documentos=3, valor="175"),
        )
        corpo = client.get(
            "/contas-pagar-programado-detalhe", params={"data": DATA}
        ).json()

        assert corpo["por_mes"] == [
            {"mes": "2026-12", "rotulo": "dez/2026", "parcelas": 2, "valor": 150.0},
            {"mes": "2027-01", "rotulo": "jan/2027", "parcelas": 1, "valor": 25.0},
        ]
        assert [grupo["empresa"] for grupo in corpo["por_empresa"]] == ["13", "14"]
        assert [grupo["situacao"] for grupo in corpo["por_situacao"]] == [
            "VENCIDO",
            "VENCE_NO_MES",
            "A_VENCER",
        ]


class TestWhitelist:
    def test_as_consultas_passam_pelo_guard_de_leitura(self):
        from src.db.erp import assert_read_only

        assert_read_only(detalhe.SQL_TOTAIS)
        assert_read_only(detalhe.SQL_ITENS)

    def test_as_consultas_so_leem_nas_tabelas_da_base(self):
        for sql in (detalhe.SQL_TOTAIS, detalhe.SQL_ITENS):
            baixo = sql.lower()
            assert "insert" not in baixo
            assert "update " not in baixo
            assert "delete" not in baixo
            assert "truncate" not in baixo
