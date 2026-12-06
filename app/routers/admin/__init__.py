"""Rotas do painel de administração, montadas em /api/v1/admin. Todas exigem get_current_admin."""
from fastapi import APIRouter

from app.routers.admin import (
    certificados, chats, disputes, finance, kyc, moderation, negotiation, orders, system, users, withdrawals,
)

router = APIRouter()

for _module in (
    users, kyc, certificados, negotiation, orders, finance, withdrawals, disputes, chats, moderation, system,
):
    router.include_router(_module.router)
