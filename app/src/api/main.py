"""API FastAPI (Fase D/E): infra + contratos de negócio sobre o warehouse local."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.routers import (
    auth,
    clientes,
    contas_pagar_programado_detalhe,
    contas_pagas_detalhe,
    crm,
    custos_administrativos,
    disponibilidade,
    estoque,
    faturamento_detalhe,
    infra,
    kpis,
    lembretes_acoes_prospeccao,
    lembretes_visitas,
    pedidos_romaneio,
    representantes,
    wms,
)
from src.config import get_settings

settings = get_settings()

app = FastAPI(
    title="api-microdata",
    version="0.1.0",
    description=(
        "Substitui a API legada oraculum: le o warehouse Postgres local "
        "(raw/core/marts) e publica agregados pequenos no Neon."
    ),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(infra.router)
app.include_router(auth.router)
app.include_router(clientes.router)
app.include_router(estoque.router)
app.include_router(disponibilidade.router)
app.include_router(crm.router)
app.include_router(pedidos_romaneio.router)
app.include_router(kpis.router)
app.include_router(faturamento_detalhe.router)
app.include_router(custos_administrativos.router)
app.include_router(contas_pagas_detalhe.router)
app.include_router(contas_pagar_programado_detalhe.router)
app.include_router(wms.router)
app.include_router(lembretes_visitas.router)
app.include_router(lembretes_acoes_prospeccao.router)
app.include_router(representantes.router)
