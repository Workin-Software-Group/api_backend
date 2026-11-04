# Pix em produção: roteiro de homologação e virada

Integração: **API de Orders** do Mercado Pago (`/v1/orders`). A aplicação no painel precisa ser do tipo
"API de Orders" (a API de Payments está sendo descontinuada para aplicações novas).

## 1. Aplicação no Mercado Pago (painel, feito por uma pessoa)

No [painel de desenvolvedores](https://www.mercadopago.com.br/developers/panel/app), logado na conta que vai
receber os pagamentos (de preferência PJ):

- [ ] Criar aplicação: Checkout Transparente, tipo de API **API de Orders**.
- [ ] Copiar as **credenciais de teste** para o `.env` local (homologação, passo 2).
- [ ] Cadastrar uma chave Pix na conta (sem chave o Mercado Pago não gera QR Code).
- [ ] Ativar as **credenciais de produção** (vão para o `.env` do servidor no passo 5).
- [ ] Em **Webhooks**: URL `https://api.appworkin.com.br/api/v1/payments/webhook`, evento **Order (Mercado Pago)**.
      Copiar a **assinatura secreta** para `MERCADOPAGO_WEBHOOK_SECRET`.

## 2. Homologação automática (máquina de dev, credenciais de TESTE)

```bash
MERCADOPAGO_ACCESS_TOKEN=... DATABASE_URL=postgresql+asyncpg://u:p@localhost/db   python scripts/homologar_mercadopago.py
```

O script aborta se a order criada não for de sandbox. Confere: criação do Pix (QR, copia e cola,
expiração), idempotência na criação (mesma order ou 409 + recuperação por external_reference),
consulta, cancelamento, erro não retentável para id inexistente, aprovação (pagador "APRO", aprovado
automaticamente no sandbox) e estorno parcial e total com idempotência.

## 3. Homologação ponta a ponta (servidor de homologação com HTTPS)

- [ ] `.env`: credenciais de teste, `MERCADOPAGO_WEBHOOK_SECRET`, `BACKEND_URL=https://…`, `ENVIRONMENT=staging`.
- [ ] Subir os containers e rodar as migrations como no passo 5 (seção "Deploy no servidor").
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
      webhook `https://api.appworkin.com.br/api/v1/payments/webhook` (evento Order).
- [ ] `.env` de produção:
      `ENVIRONMENT=production`, `MERCADOPAGO_ACCESS_TOKEN` / `MERCADOPAGO_PUBLIC_KEY` de produção,
      `MERCADOPAGO_WEBHOOK_SECRET`, `BACKEND_URL=https://api.appworkin.com.br`,
      `PAYMENT_SIMULATION_ENABLED=false`; remover `PLATFORM_FEE_PERCENT`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`.
- [ ] Deploy: seguir a seção "Deploy no servidor" abaixo.
- [ ] Publicar o app com a tela de Pix.
- [ ] Primeiro pagamento real de valor baixo (ex.: OS de R$ 1,00) do começo ao fim: Pix pago, OS confirmada,
      aprovação, crédito na carteira do prestador; depois um cancelamento com estorno.
- [ ] Acompanhar `payments` com `status = 'APPROVED' AND NOT capturado` (deve ficar sempre vazio
      ou ir para `REFUNDED` sozinho) e `logs_atividade` com `acao IN ('PAGAMENTO_DIVERGENTE', 'PAGAMENTO_ESTORNADO_EXTERNAMENTE')`.

## Deploy no servidor

Em `~/app`, depois de atualizar o código (`git pull origin main` em `~/app/backend`):

```bash
docker compose up -d --build --force-recreate backend worker beat && docker compose restart nginx
```

- `--build` é obrigatório: sem ele os containers sobem com o código antigo. `backend`, `worker` e `beat`
  precisam estar sempre na mesma versão.
- `restart nginx`: o `backend` recriado ganha outro IP, e o Nginx continuaria usando o antigo (que pode
  passar a ser o do `ai-service`, derrubando a API).

Migrations: a imagem não contém `alembic/versions/` (está no `.dockerignore`), então
`docker compose exec backend alembic upgrade head` falha com "Can't locate revision". Rode com a pasta montada:

```bash
docker compose run --rm --no-deps -v "$PWD/backend/alembic/versions:/app/alembic/versions:ro" backend alembic upgrade head
```
