# Workin API

Backend do marketplace de serviços **Workin** — conecta clientes a prestadores de serviço com fluxo completo de negociação, pagamento em escrow, chat em tempo real e painel administrativo.

**Stack:** FastAPI · Python 3.12 · PostgreSQL (Supabase) · Redis · Docker · Nginx

---

## Sumário

1. [Visão Geral da Arquitetura](#1-visão-geral-da-arquitetura)
2. [Módulos e Endpoints](#2-módulos-e-endpoints)
3. [Fluxos Principais](#3-fluxos-principais)
4. [Pré-requisitos](#4-pré-requisitos)
5. [Configuração do Ambiente](#5-configuração-do-ambiente)
6. [Rodando Localmente (sem Docker)](#6-rodando-localmente-sem-docker)
7. [Rodando com Docker](#7-rodando-com-docker)
8. [Deploy em VPS](#8-deploy-em-vps)
9. [Migrações de Banco (Alembic)](#9-migrações-de-banco-alembic)
10. [Estrutura do Projeto](#10-estrutura-do-projeto)
11. [Padrão de Resposta da API](#11-padrão-de-resposta-da-api)
12. [Autenticação](#12-autenticação)
13. [Segurança](#13-segurança)

---

## 1. Visão Geral da Arquitetura

```
Internet
   │
   ▼
┌─────────────────────────────────────────────────┐
│                 VPS (Ubuntu/Debian)             │
│                                                 │
│  ┌──────────┐     ┌──────────────────────────┐  │
│  │  Nginx   │────▶│  FastAPI (uvicorn)       │  │
│  │ :80/:443 │     │  Container :8000         │  │
│  └──────────┘     └──────────┬───────────────┘  │
│                              │                  │
│                    ┌─────────┴──────────┐        │
│                    │                    │        │
│              ┌─────▼──────┐   ┌────────▼──────┐  │
│              │   Redis    │   │  Cloudflare   │  │
│              │ (cache /   │   │  R2 (mídias)  │  │
│              │ websocket/ │   └───────────────┘  │
│              │ blacklist) │                      │
│              └────────────┘                      │
└──────────────────────┬──────────────────────────┘
                       │ SSL/TLS
                       ▼
              ┌────────────────┐
              │   Supabase     │
              │  PostgreSQL    │
              │  (banco nuvem) │
              └────────────────┘
```

**Por que essa arquitetura?**
- **Supabase** gerencia o banco com backups automáticos, SSL e connection pooling
- **Redis** no VPS serve como cache, blacklist de tokens JWT e pub/sub do WebSocket de chat
- **Nginx** faz proxy reverso, SSL termination e rate limiting antes de chegar na API
- **Cloudflare R2** armazena fotos/vídeos (sem custo de egress, compatível com S3)

---

## 2. Módulos e Endpoints

Base URL: `https://api.workin.com.br/api/v1`

| # | Módulo | Prefixo | Descrição |
|---|--------|---------|-----------|
| 01 | **Auth** | `/auth` | Registro, login, JWT, recuperação de senha |
| 02 | **Usuários** | `/users` | Perfil, senha, tipo de conta |
| 03 | **Endereços** | `/addresses` | CRUD de endereços do usuário |
| 04 | **Prestadores** | `/providers` | Perfil profissional, busca, métricas |
| 05 | **Categorias** | `/categories` | Listagem e gestão (admin) |
| 06 | **Serviços** | `/services` | Catálogo de serviços do prestador |
| 07 | **Portfólio** | `/portfolio` | Fotos e vídeos do prestador |
| 08 | **Solicitações** | `/requests` | Criação e gestão de demandas |
| 09 | **Propostas** | `/proposals` | Envio, negociação, contrapropostas |
| 10 | **Ordens de Serviço** | `/orders` | Ciclo de vida completo da OS |
| 11 | **Chat** | `/chats` + WebSocket | Mensagens em tempo real |
| 12 | **Avaliações** | `/reviews` | Avaliação mútua pós-serviço |
| 13 | **Financeiro** | `/transactions` | Pagamentos, escrow, split |
| 14 | **Carteira** | `/wallet` | Saldo e extrato |
| 15 | **Saques** | `/withdrawals` | Solicitação de saque |
| 16 | **Contas Bancárias** | `/bank-accounts` | Cadastro para recebimentos |
| 17 | **Agenda** | `/schedule` | Disponibilidade e bloqueios |
| 18 | **Disputas** | `/disputes` | Abertura e resolução de conflitos |
| 19 | **KYC** | `/kyc` | Verificação de identidade |
| 20 | **Notificações** | `/notifications` | Histórico e leitura |
| 21 | **Admin** | `/admin` | Painel administrativo |

Documentação interativa disponível em: `https://api.workin.com.br/docs`

---

## 3. Fluxos Principais

### Fluxo do Cliente
```
Cadastro → Criar endereço → Criar solicitação → Receber propostas
→ Negociar (contraproposta) → Aceitar proposta → Pagar
→ Acompanhar execução → Aprovar conclusão → Avaliar prestador
```

### Fluxo do Prestador
```
Cadastro → KYC obrigatório → Criar serviços → Receber solicitações
→ Enviar proposta → Aguardar aceite → Agendar execução
→ Iniciar serviço → Marcar concluído → Receber pagamento → Avaliar cliente
```

### Fluxo Financeiro (Escrow)
```
Prestador agenda a data → cliente paga Pix (Mercado Pago) = valor do serviço + 2,5%
    │
    ▼
Plataforma retém (status: RETIDO)
    │
    ├─ Cliente aprova conclusão ──────▶ Libera ao prestador (LIBERADO)
    ├─ Timeout 5 dias sem aprovação ──▶ Liberação automática
    ├─ Cancelamento antes do serviço ─▶ Reembolso total ao cliente (taxa incluída)
    ├─ Disputa FAVOR_PRESTADOR ───────▶ Libera ao prestador
    └─ Disputa FAVOR_CLIENTE ─────────▶ Reembolso ao cliente (REEMBOLSADO)

Prestador recebe 100% do valor do serviço; a plataforma fica com os 2,5% (menos a tarifa do Mercado Pago).
```

### Fluxo de Negociação de Propostas
```
Prestador envia proposta (rodada 1)
    │
    ├─ Cliente aceita ──────────────▶ OS criada automaticamente
    ├─ Cliente recusa ──────────────▶ Proposta RECUSADA
    └─ Cliente faz contraproposta ──▶ Nova rodada (max 10 rodadas)
           │
           └─ Prestador aceita/recusa/contraproposta...
```

---

## 4. Pré-requisitos

| Ferramenta | Versão mínima | Para que serve |
|-----------|--------------|----------------|
| Python | 3.12+ | Runtime da aplicação |
| Docker | 24+ | Containerização |
| Docker Compose | 2.20+ | Orquestração local |
| Git | qualquer | Controle de versão |

**Contas externas necessárias:**
- [Supabase](https://supabase.com) — banco PostgreSQL (gratuito até 500MB)
- [Cloudflare](https://cloudflare.com) — R2 para armazenamento de mídia (opcional)
- [Mercado Pago](https://www.mercadopago.com.br/developers) — gateway de pagamento (Pix)

---

## 5. Configuração do Ambiente

### 5.1 Variáveis de ambiente

```bash
cp .env.example .env
```

Edite o `.env` com seus valores reais. As principais:

```env
# Supabase — copie de: Dashboard → Project Settings → Database → Connection string
# Use "Session mode" (porta 6543) para produção com pooling
DATABASE_URL=postgresql+asyncpg://postgres.<projeto>:<senha>@aws-0-<regiao>.pooler.supabase.com:6543/postgres

# Redis — senha configurada no docker-compose
REDIS_URL=redis://:sua_senha_redis@redis:6379/0
REDIS_PASSWORD=sua_senha_redis

# JWT — gere com: python -c "import secrets; print(secrets.token_hex(32))"
JWT_SECRET=coloque-um-secret-forte-aqui

# searchIA — endereco acessivel a partir do processo/container do backend
SEARCHIA_BASE_URL=http://localhost:8001
SEARCHIA_TIMEOUT_SECONDS=60
```

### 5.2 Obtendo a URL do Supabase

1. Acesse [supabase.com/dashboard](https://supabase.com/dashboard)
2. Selecione seu projeto
3. Vá em **Project Settings → Database**
4. Em **Connection string**, selecione **URI** e marque **Session mode (porta 6543)**
5. Substitua `[YOUR-PASSWORD]` pela senha do banco
6. Troque `postgresql://` por `postgresql+asyncpg://`

---

## 6. Rodando Localmente (sem Docker)

```bash
# Clone e entre no diretório
git clone <repo> workin-api
cd workin-api

# Crie o ambiente virtual
python -m venv venv
source venv/bin/activate        # Linux/Mac
# ou: venv\Scripts\activate     # Windows

# Instale dependências
pip install -r requirements.txt

# Configure o ambiente
cp .env.example .env
# Edite o .env com suas credenciais

# Rode as migrações
alembic upgrade head

# Inicie a API
uvicorn app.main:app --reload --port 8000
```

Acesse: `http://localhost:8000/docs`

> **Nota:** Para rodar localmente você precisa de um Redis disponível.
> A forma mais fácil é: `docker run -d -p 6379:6379 redis:7-alpine`

---

## 7. Rodando com Docker

### Desenvolvimento (com hot-reload)

```bash
# Sobe API + Redis com hot-reload
docker compose -f docker-compose.dev.yml up --build

# Em background
docker compose -f docker-compose.dev.yml up --build -d
```

A API fica em `http://localhost:8000/docs`

### Produção local (com Nginx)

```bash
# Gere certificados SSL (se tiver domínio)
# ou coloque os arquivos em nginx/certs/fullchain.pem e nginx/certs/privkey.pem

docker compose up --build -d

# Ver logs
docker compose logs -f api

# Parar tudo
docker compose down
```

### Comandos úteis

```bash
# Rodar migração dentro do container
docker compose exec api alembic upgrade head

# Acessar shell do container
docker compose exec api bash

# Ver logs em tempo real
docker compose logs -f

# Reiniciar apenas a API
docker compose restart api

# Rebuild após alterações no código
docker compose up --build -d api
```

---

## 8. Deploy em VPS

### 8.1 Preparar o servidor

```bash
# Conecte via SSH
ssh root@<ip-do-vps>

# Instale Docker e Docker Compose
curl -fsSL https://get.docker.com | sh
apt-get install -y docker-compose-plugin

# Crie usuário não-root para deploy (recomendado)
adduser deploy
usermod -aG docker deploy
```

### 8.2 Fazer deploy

```bash
# No servidor, clone o repositório
git clone <repo> /opt/workin-api
cd /opt/workin-api

# Configure o .env de produção
cp .env.example .env
nano .env   # preencha todas as variáveis

# Configure o nginx com seu domínio
nano nginx/nginx.conf
# Troque "api.workin.com.br" pelo seu domínio real
```

### 8.3 Configurar SSL com Let's Encrypt

```bash
# Instale certbot
apt-get install -y certbot

# Gere o certificado (pare o Nginx antes se já estiver rodando)
certbot certonly --standalone -d api.seudominio.com.br

# Copie os certificados para o diretório do projeto
mkdir -p /opt/workin-api/nginx/certs
cp /etc/letsencrypt/live/api.seudominio.com.br/fullchain.pem /opt/workin-api/nginx/certs/
cp /etc/letsencrypt/live/api.seudominio.com.br/privkey.pem /opt/workin-api/nginx/certs/

# Renovação automática (adicione ao crontab)
crontab -e
# Adicione: 0 3 * * * certbot renew --quiet && docker compose -f /opt/workin-api/docker-compose.yml restart nginx
```

### 8.4 Subir em produção

```bash
cd /opt/workin-api

# Suba os containers
docker compose up --build -d

# Rode as migrações
docker compose exec api alembic upgrade head

# Verifique que está funcionando
curl https://api.seudominio.com.br/health
```

### 8.5 Atualizar após deploy

```bash
cd /opt/workin-api

git pull origin main

# Rebuild e restart apenas da API (zero downtime se usar múltiplos workers)
docker compose up --build -d api

# Se houver novas migrations
docker compose exec api alembic upgrade head
```

---

## 9. Migrações de Banco (Alembic)

O projeto usa **Alembic** para versionar o esquema do banco de dados.

```bash
# Criar nova migration após alterar models
alembic revision --autogenerate -m "descricao da alteracao"

# Aplicar todas as migrations pendentes
alembic upgrade head

# Voltar uma migration
alembic downgrade -1

# Ver histórico de migrations
alembic history

# Ver migration atual do banco
alembic current
```

### Primeira vez (banco zerado no Supabase)

```bash
# Certifique-se que a DATABASE_URL está correta no .env
# Depois rode:
alembic upgrade head
```

Isso cria todas as tabelas automaticamente no Supabase.

> **Atenção:** O Supabase já cria a extensão `uuid-ossp` por padrão. Se não houver, execute no **SQL Editor** do Supabase:
> ```sql
> CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
> CREATE EXTENSION IF NOT EXISTS pgcrypto;
> ```

---

## 10. Estrutura do Projeto

```
workin-api/
├── app/
│   ├── main.py                  # Entrypoint FastAPI, registro de routers
│   ├── core/
│   │   ├── config.py            # Settings (lê variáveis do .env)
│   │   ├── database.py          # Conexão async com PostgreSQL
│   │   ├── security.py          # JWT, bcrypt
│   │   ├── dependencies.py      # get_current_user, get_current_admin, Redis
│   │   └── responses.py         # Helpers success_response / error_response
│   ├── models/
│   │   └── models.py            # Todos os modelos SQLAlchemy (22 tabelas)
│   ├── schemas/
│   │   ├── auth.py              # Login, Register, Token
│   │   ├── users.py             # Perfil, senha
│   │   ├── addresses.py         # Endereços
│   │   ├── providers.py         # Prestadores
│   │   ├── categories.py        # Categorias
│   │   ├── services.py          # Serviços
│   │   ├── portfolio.py         # Portfólio
│   │   ├── requests.py          # Solicitações
│   │   ├── proposals.py         # Propostas
│   │   ├── orders.py            # Ordens de Serviço
│   │   ├── chats.py             # Chat e Mensagens
│   │   ├── reviews.py           # Avaliações
│   │   ├── transactions.py      # Transações financeiras
│   │   ├── wallet.py            # Carteira
│   │   ├── withdrawals.py       # Saques
│   │   ├── bank_accounts.py     # Contas bancárias
│   │   ├── schedule.py          # Agenda
│   │   ├── disputes.py          # Disputas
│   │   ├── kyc.py               # KYC
│   │   ├── notifications.py     # Notificações
│   │   └── admin.py             # Admin
│   └── routers/
│       ├── auth.py              # POST /auth/register, /login, /refresh...
│       ├── users.py             # GET/PUT /users/me, DELETE...
│       ├── addresses.py         # CRUD /addresses
│       ├── providers.py         # GET/PUT /providers/me, GET /providers
│       ├── categories.py        # CRUD /categories
│       ├── services.py          # CRUD /services
│       ├── portfolio.py         # CRUD /portfolio, POST /upload
│       ├── requests.py          # CRUD /requests
│       ├── proposals.py         # CRUD /proposals, negociação
│       ├── orders.py            # CRUD /orders, ciclo de vida
│       ├── chats.py             # REST + WebSocket /chats
│       ├── reviews.py           # POST/GET /reviews
│       ├── transactions.py      # POST /pay, GET /transactions, webhook
│       ├── wallet.py            # GET /wallet, /wallet/statement
│       ├── withdrawals.py       # CRUD /withdrawals
│       ├── bank_accounts.py     # CRUD /bank-accounts
│       ├── schedule.py          # /schedule/availability, /blocks, /slots
│       ├── disputes.py          # CRUD /disputes
│       ├── kyc.py               # /kyc/submit, /status, approve, reject
│       ├── notifications.py     # GET/PATCH/DELETE /notifications
│       └── admin.py             # Painel admin completo
├── alembic/
│   ├── env.py                   # Config do Alembic
│   └── versions/                # Arquivos de migration gerados
├── nginx/
│   └── nginx.conf               # Config Nginx: proxy, SSL, rate limit, WS
├── Dockerfile                   # Build da imagem da API
├── docker-compose.yml           # Produção: API + Redis + Nginx
├── docker-compose.dev.yml       # Desenvolvimento: API + Redis (hot-reload)
├── .dockerignore                # Arquivos excluídos do build Docker
├── .env.example                 # Template de variáveis de ambiente
├── .gitignore                   # Arquivos ignorados pelo Git
├── alembic.ini                  # Configuração do Alembic
├── requirements.txt             # Dependências Python
└── README.md                    # Esta documentação
```

---

## 11. Padrão de Resposta da API

### Sucesso

```json
{
  "data": {
    "id": "uuid",
    "nome": "João Silva"
  },
  "meta": {
    "next_cursor": "2024-01-15T10:30:00",
    "has_more": true
  }
}
```

> `meta` aparece apenas em listagens com paginação.

### Erro

```json
{
  "error": {
    "code": "PROPOSAL_ALREADY_SENT",
    "message": "Você já enviou uma proposta para esta solicitação.",
    "field": "solicitacao_id"
  }
}
```

> `field` aparece apenas em erros de validação de campos específicos.

### Códigos HTTP

| Código | Significado |
|--------|-------------|
| 200 | Operação bem-sucedida |
| 201 | Recurso criado |
| 204 | Sem conteúdo (ex: logout) |
| 400 | Dados inválidos ou regra de negócio violada |
| 401 | Token ausente, inválido ou expirado |
| 403 | Autenticado, mas sem permissão |
| 404 | Recurso não encontrado |
| 409 | Conflito (ex: e-mail duplicado) |
| 422 | Validação de campos falhou |
| 429 | Rate limit excedido |
| 500 | Erro interno do servidor |

### Paginação cursor-based

Todos os endpoints de listagem usam cursor baseado em timestamp:

```
GET /api/v1/requests?limit=20&cursor=2024-01-15T10:30:00
```

Resposta inclui `meta.next_cursor` para a próxima página. Se `null`, não há mais dados.

---

## 12. Autenticação

A API usa **JWT Bearer Token** em todos os endpoints protegidos.

### Fluxo de autenticação

```bash
# 1. Registrar
POST /api/v1/auth/register
{
  "nome": "João Silva",
  "email": "joao@email.com",
  "senha": "MinhaS3nha!",
  "tipo_usuario": "CLIENTE"
}
# Retorna: access_token (1h) + refresh_token (30 dias)

# 2. Usar o token nas requisições
Authorization: Bearer <access_token>

# 3. Renovar quando expirar
POST /api/v1/auth/refresh
{ "refresh_token": "<refresh_token>" }
# Retorna: novo access_token

# 4. Logout (invalida o refresh_token no Redis)
POST /api/v1/auth/logout
{ "refresh_token": "<refresh_token>" }
```

### Tipos de usuário

| Tipo | Pode fazer |
|------|-----------|
| `CLIENTE` | Criar solicitações, contratar, avaliar, abrir disputas |
| `PRESTADOR` | Criar serviços, enviar propostas, receber pagamentos |
| `AMBOS` | Todas as permissões acima |
| `is_admin = true` | Acesso ao painel admin (concedido direto no banco) |

---

## 13. Segurança

- **Senhas:** armazenadas como hash bcrypt (custo 12), nunca em texto plano
- **JWT:** access token expira em 1h, refresh em 30 dias — blacklist no Redis via logout
- **Rate limiting:** configurado no Nginx (10 req/min em auth, 30 req/s geral)
- **CORS:** apenas origens configuradas no `.env`
- **Anti-fraude no chat:** scanner regex bloqueia PIX, dados bancários e links externos
- **KYC obrigatório:** prestadores precisam de identidade verificada para enviar propostas e sacar
- **Escrow:** nenhum valor é liberado ao prestador sem aprovação do cliente (ou timeout de 5 dias)
- **Admin:** promoção a admin apenas via banco — nunca via API pública
- **HTTPS:** obrigatório em produção via Nginx + Let's Encrypt
- **Logs:** toda ação financeira, KYC e mudança de status registrada em `logs_atividade`

---

## Suporte

Dúvidas ou problemas? Abra uma issue no repositório.
