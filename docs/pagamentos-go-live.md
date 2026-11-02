# Pix em produção: roteiro de homologação e virada

Backend: branch `feature/pagamentos-fase1-pix`. App: branch `feature/pagamentos-pix` (repo `app_mobile`).
Os dois sobem juntos: o app antigo chama `/transactions/pay`, que não existe mais.

## 1. Conta de teste no Mercado Pago (painel, feito por uma pessoa)

Entrar no [painel de desenvolvedores](https://www.mercadopago.com.br/developers/panel/app) **logado na conta vendedora de teste**
(a do token que está no `.env` local, `TESTUSER…`):

- [ ] Ativar as credenciais da aplicação. Sem isso a API responde `401 Unauthorized use of live credentials`.
- [ ] Na conta de teste, cadastrar uma chave Pix (sem chave o Mercado Pago não gera QR Code).
- [ ] Em **Webhooks**: URL `https://<api-de-homologação>/api/v1/payments/webhook`, evento **Pagamentos**.
      Copiar a **assinatura secreta** para `MERCADOPAGO_WEBHOOK_SECRET`.

## 2. Homologação automática (máquina de dev, credenciais de TESTE)

```bash
MERCADOPAGO_ACCESS_TOKEN=... MERCADOPAGO_PUBLIC_KEY=... DATABASE_URL=postgresql+asyncpg://u:p@localhost/db \
  python scripts/homologar_mercadopago.py
```

O script recusa rodar com conta que não seja de teste. Confere: criação do Pix (QR, copia e cola,
expiração), idempotência na criação, consulta, cancelamento, erro não retentável para id inexistente,
estorno parcial e total com idempotência (cartão de teste "APRO", porque Pix de teste não pode ser pago).

## 3. Homologação ponta a ponta (servidor de homologação com HTTPS)

- [ ] `.env`: credenciais de teste, `MERCADOPAGO_WEBHOOK_SECRET`, `BACKEND_URL=https://…`, `ENVIRONMENT=staging`.
- [ ] `docker compose up -d --build` (sobe `api`, `worker`, `beat`) e `docker compose exec api alembic upgrade head`.
- [ ] No painel, **Simular notificação** do webhook: a API deve responder 200 e registrar em `webhook_events`.
      Uma notificação com assinatura errada deve receber 401.
- [ ] No app (build apontando para a homologação): aceitar uma proposta, o prestador agendar a data,
      o cliente gerar o Pix e conferir QR e copia e cola.
- [ ] Com `PAYMENT_SIMULATION_ENABLED=true` só na homologação: "Simular pagamento" leva a OS a
      `AGENDADO`; chegada, concluído e aceite do cliente creditam 100% ao prestador.
- [ ] Logs do `worker` e do `beat` sem erro; reconciliação a cada 5 min, lembrete/cancelamento de OS sem pagamento a cada 15 min, liberação automática a cada 30 min.

## 4. Limpeza dos dados de teste (banco de produção)

- [ ] Revisar e rodar `scripts/limpeza_dados_teste_pagamentos.sql` no SQL Editor do Supabase.
      Remove só dados financeiros de teste (transações Stripe/simuladas, cobranças antigas, o saldo
      de R$ 85,00 que veio de pagamento simulado e carteiras sem usuário). Aborta sozinho se o banco
      não estiver como no levantamento de 2026-11-02.

## 5. Virada para produção

- [ ] Painel da conta **real** da Workin: ativar credenciais de produção, cadastrar chave Pix,
      webhook `https://api.appworkin.com.br/api/v1/payments/webhook` (evento Pagamentos).
- [ ] `.env` de produção:
      `ENVIRONMENT=production`, `MERCADOPAGO_ACCESS_TOKEN` / `MERCADOPAGO_PUBLIC_KEY` de produção,
      `MERCADOPAGO_WEBHOOK_SECRET`, `BACKEND_URL=https://api.appworkin.com.br`,
      `PAYMENT_SIMULATION_ENABLED=false`; remover `PLATFORM_FEE_PERCENT`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`.
- [ ] Deploy: `docker compose up -d --build` e `docker compose exec api alembic upgrade head`
      (a migration da Fase 0 roda de novo sem efeito; a `d6a1f3c8e2b7` cria as travas de idempotência).
- [ ] Publicar o app com a tela de Pix.
- [ ] Primeiro pagamento real de valor baixo (ex.: OS de R$ 1,00) do começo ao fim: Pix pago, OS confirmada,
      aprovação, crédito na carteira do prestador; depois um cancelamento com estorno.
- [ ] Acompanhar `payments` com `status = 'APPROVED' AND NOT capturado` (deve ficar sempre vazio
      ou ir para `REFUNDED` sozinho) e `logs_atividade` com `acao IN ('PAGAMENTO_DIVERGENTE', 'PAGAMENTO_ESTORNADO_EXTERNAMENTE')`.
