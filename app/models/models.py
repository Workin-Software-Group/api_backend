import uuid
import enum 
from datetime import datetime
from sqlalchemy import (
    Column, String, Boolean, Text, Integer, Numeric, Date, DateTime,
    ForeignKey, UniqueConstraint, CheckConstraint, Time, JSON, Index, Table, Enum
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.core.database import Base


def gen_uuid():
    return str(uuid.uuid4())


class Usuario(Base):
    __tablename__ = "usuarios"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    nome = Column(String(255), nullable=False)
    email = Column(String(255), unique=True, nullable=False)
    cpf = Column(String(11))
    onboarding_cliente_concluido = Column(Boolean, nullable=False, default=False, server_default="false")
    telefone = Column(String(20))
    senha_hash = Column(Text, nullable=False)
    tipo_usuario = Column(
        String(20),
        CheckConstraint("tipo_usuario IN ('CLIENTE','PRESTADOR','AMBOS')"),
        nullable=False,
    )
    foto_perfil = Column(Text)
    is_admin = Column(Boolean, default=False)
    is_ativo = Column(Boolean, default=True)
    is_verificado = Column(Boolean, default=False)
    is_premium = Column(Boolean, nullable=False, default=False, server_default="false")
    ultimo_login = Column(DateTime)
    reset_token = Column(String(255), nullable=True)
    reset_token_expires = Column(DateTime, nullable=True)
    email_verificado = Column(Boolean, nullable=False, default=False, server_default="false")
    conta_google = Column(Boolean, nullable=False, default=False, server_default="false")
    verification_code = Column(String(255), nullable=True)
    verification_code_expires = Column(DateTime, nullable=True)
    criado_em = Column(DateTime, default=func.now())
    atualizado_em = Column(DateTime, default=func.now(), onupdate=func.now())

    enderecos = relationship("Endereco", back_populates="usuario", cascade="all, delete-orphan")
    prestador = relationship("Prestador", back_populates="usuario", uselist=False)
    notificacoes = relationship("Notificacao", back_populates="usuario", cascade="all, delete-orphan")
    carteira = relationship("Carteira", back_populates="usuario", uselist=False)
    contas_bancarias = relationship("ContaBancaria", back_populates="usuario", cascade="all, delete-orphan")
    verificacoes = relationship("Verificacao", back_populates="usuario")


class Endereco(Base):
    __tablename__ = "enderecos"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id", ondelete="CASCADE"))
    apelido = Column(String(100), nullable=True)
    rua = Column(String(255))
    numero = Column(String(20))
    bairro = Column(String(100))
    cidade = Column(String(100))
    estado = Column(String(50))
    cep = Column(String(20))
    latitude = Column(Numeric)
    longitude = Column(Numeric)
    is_principal = Column(Boolean, default=False, nullable=False)
    raio_atuacao_km = Column(Integer, nullable=False, default=10, server_default="10")
    criado_em = Column(DateTime, default=func.now())

    usuario = relationship("Usuario", back_populates="enderecos")
    solicitacoes = relationship("Solicitacao", back_populates="endereco")


prestador_categorias = Table(
    "prestador_categorias",
    Base.metadata,
    Column("prestador_id", UUID(as_uuid=False), ForeignKey("prestadores.id", ondelete="CASCADE"), primary_key=True),
    Column("categoria_id", UUID(as_uuid=False), ForeignKey("categorias.id", ondelete="CASCADE"), primary_key=True),
)


class Prestador(Base):
    __tablename__ = "prestadores"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id", ondelete="CASCADE"), unique=True)
    descricao = Column(Text)
    # Caminho no bucket (não a URL e não o arquivo do aparelho).
    foto_capa = Column(Text)
    avaliacao = Column(Numeric(3, 2), default=0)
    total_avaliacoes = Column(Integer, default=0)
    total_servicos = Column(Integer, default=0)
    taxa_cancelamento = Column(Numeric(5, 2), default=0)
    tempo_resposta_minutos = Column(Integer, default=0)
    is_ativo = Column(Boolean, default=True)
    criado_em = Column(DateTime, default=func.now())

    usuario = relationship("Usuario", back_populates="prestador")
    servicos = relationship("Servico", back_populates="prestador")
    portfolio_midias = relationship("PortfolioMidia", back_populates="prestador")
    disponibilidade = relationship(
        "DisponibilidadePrestador", back_populates="prestador", cascade="all, delete-orphan"
    )
    bloqueios = relationship("BloqueioAgenda", back_populates="prestador", cascade="all, delete-orphan")
    categorias = relationship("Categoria", secondary=prestador_categorias)
    certificados = relationship(
        "Certificado", back_populates="prestador", cascade="all, delete-orphan"
    )


class Categoria(Base):
    __tablename__ = "categorias"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    nome = Column(String(100), nullable=False)
    is_ativo = Column(Boolean, default=True)

    servicos = relationship("Servico", back_populates="categoria")
    solicitacoes = relationship("Solicitacao", back_populates="categoria")
    certificados = relationship("Certificado", back_populates="categoria")


class Servico(Base):
    __tablename__ = "servicos"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    prestador_id = Column(UUID(as_uuid=False), ForeignKey("prestadores.id", ondelete="CASCADE"))
    categoria_id = Column(UUID(as_uuid=False), ForeignKey("categorias.id"))
    titulo = Column(String(255))
    descricao = Column(Text)
    preco_base = Column(Numeric(10, 2))
    is_ativo = Column(Boolean, default=True)
    criado_em = Column(DateTime, default=func.now())

    prestador = relationship("Prestador", back_populates="servicos")
    categoria = relationship("Categoria", back_populates="servicos")


class PortfolioMidia(Base):
    __tablename__ = "portfolio_midias"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    prestador_id = Column(UUID(as_uuid=False), ForeignKey("prestadores.id"))
    tipo = Column(String(20), CheckConstraint("tipo IN ('FOTO','VIDEO')"))
    url = Column(Text)
    descricao = Column(Text)
    criado_em = Column(DateTime, default=func.now())

    prestador = relationship("Prestador", back_populates="portfolio_midias")


class Certificado(Base):
    __tablename__ = "certificados"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    prestador_id = Column(
        UUID(as_uuid=False), ForeignKey("prestadores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    categoria_id = Column(UUID(as_uuid=False), ForeignKey("categorias.id"), nullable=False, index=True)
    # Caminho no bucket privado `kyc`. O link assinado só sai para o dono ou o admin.
    arquivo_url = Column(Text, nullable=False)
    status = Column(
        String(20),
        CheckConstraint("status IN ('PENDENTE','APROVADO','RECUSADO','SUBSTITUIDO')"),
        nullable=False,
        default="PENDENTE",
    )
    motivo_recusa = Column(Text)
    revisado_por = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    revisado_em = Column(DateTime)
    criado_em = Column(DateTime, default=func.now())

    prestador = relationship("Prestador", back_populates="certificados")
    categoria = relationship("Categoria", back_populates="certificados")


class Solicitacao(Base):
    __tablename__ = "solicitacoes"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    cliente_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"))
    categoria_id = Column(UUID(as_uuid=False), ForeignKey("categorias.id"))
    titulo = Column(String(255))
    descricao = Column(Text)
    endereco_id = Column(UUID(as_uuid=False), ForeignKey("enderecos.id"))
    # Preenchido quando o cliente pede direto a um prestador: só ele vê.
    prestador_id = Column(UUID(as_uuid=False), ForeignKey("prestadores.id"), nullable=True)
    urgencia = Column(String(20), CheckConstraint("urgencia IN ('BAIXA','MEDIA','ALTA')"))
    status = Column(
        String(20),
        CheckConstraint("status IN ('ABERTA','EM_NEGOCIACAO','FECHADA','CANCELADA')"),
        default="ABERTA",
    )
    criado_em = Column(DateTime, default=func.now())
    data_atendimento = Column(Date)
    hora_atendimento = Column(Time)

    cliente = relationship("Usuario", foreign_keys=[cliente_id])
    categoria = relationship("Categoria", back_populates="solicitacoes")
    endereco = relationship("Endereco", back_populates="solicitacoes")
    propostas = relationship("Proposta", back_populates="solicitacao")
    fotos = relationship(
        "SolicitacaoFoto",
        order_by="SolicitacaoFoto.criado_em",
        cascade="all, delete-orphan",
    )


class SolicitacaoFoto(Base):
    __tablename__ = "solicitacao_fotos"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    solicitacao_id = Column(
        UUID(as_uuid=False), ForeignKey("solicitacoes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Caminho no bucket `portfolio`.
    url = Column(Text, nullable=False)
    criado_em = Column(DateTime, default=func.now())


class Proposta(Base):
    __tablename__ = "propostas"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    solicitacao_id = Column(UUID(as_uuid=False), ForeignKey("solicitacoes.id"))
    prestador_id = Column(UUID(as_uuid=False), ForeignKey("prestadores.id"))
    proposta_pai_id = Column(UUID(as_uuid=False), ForeignKey("propostas.id"), nullable=True)
    rodada_negociacao = Column(Integer, default=1)
    valor = Column(Numeric(10, 2))
    prazo_dias = Column(Integer)
    mensagem = Column(Text)
    status = Column(
        String(20),
        CheckConstraint("status IN ('ENVIADA','CONTRAPROPOSTA','ACEITA','RECUSADA','CANCELADA')"),
        default="ENVIADA",
    )
    criado_em = Column(DateTime, default=func.now())

    solicitacao = relationship("Solicitacao", back_populates="propostas")
    prestador = relationship("Prestador")
    proposta_pai = relationship("Proposta", remote_side="Proposta.id", foreign_keys=[proposta_pai_id])
    contrapropostas = relationship("Proposta", foreign_keys=[proposta_pai_id], overlaps="proposta_pai")


class OrdemServico(Base):
    __tablename__ = "ordens_servico"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    codigo_os = Column(String(20), unique=True)
    proposta_id = Column(UUID(as_uuid=False), ForeignKey("propostas.id"))
    cliente_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"))
    prestador_id = Column(UUID(as_uuid=False), ForeignKey("prestadores.id"))
    status = Column(
        String(30),
        CheckConstraint(
            "status IN ('AGUARDANDO_AGENDAMENTO','AGUARDANDO_PAGAMENTO','PAGAMENTO_CONFIRMADO','AGENDADO','EM_ANDAMENTO',"
            "'CONCLUIDO','FINALIZADO','CANCELADO','EM_DISPUTA')"
        ),
    )
    valor_final = Column(Numeric(10, 2))
    data_agendada = Column(DateTime)
    data_inicio = Column(DateTime)
    data_fim = Column(DateTime)
    cliente_aprovou = Column(Boolean, default=False)
    # Quando o cliente foi lembrado de pagar antes da data agendada (zera ao remarcar).
    lembrete_pagamento_em = Column(DateTime, nullable=True)
    criado_em = Column(DateTime, default=func.now())

    proposta = relationship("Proposta")
    cliente = relationship("Usuario", foreign_keys=[cliente_id])
    prestador = relationship("Prestador")
    chat = relationship("Chat", back_populates="ordem_servico", uselist=False)
    transacoes = relationship("Transacao", back_populates="ordem_servico")
    avaliacoes = relationship("Avaliacao", back_populates="ordem_servico")
    disputas = relationship("Disputa", back_populates="ordem_servico")


class Chat(Base):
    __tablename__ = "chats"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    ordem_servico_id = Column(UUID(as_uuid=False), ForeignKey("ordens_servico.id"))
    criado_em = Column(DateTime, default=func.now())

    ordem_servico = relationship("OrdemServico", back_populates="chat")
    mensagens = relationship("Mensagem", back_populates="chat", cascade="all, delete-orphan")


class Mensagem(Base):
    __tablename__ = "mensagens"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    chat_id = Column(UUID(as_uuid=False), ForeignKey("chats.id"))
    remetente_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"))
    mensagem = Column(Text)
    visualizada = Column(Boolean, default=False)
    criado_em = Column(DateTime, default=func.now())

    chat = relationship("Chat", back_populates="mensagens")
    remetente = relationship("Usuario", foreign_keys=[remetente_id])


class Avaliacao(Base):
    __tablename__ = "avaliacoes"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    ordem_servico_id = Column(UUID(as_uuid=False), ForeignKey("ordens_servico.id"))
    avaliador_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"))
    avaliado_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"))
    tipo_avaliacao = Column(
        String(30),
        CheckConstraint("tipo_avaliacao IN ('CLIENTE_AVALIA_PRESTADOR','PRESTADOR_AVALIA_CLIENTE')"),
        nullable=False,
    )
    nota = Column(Integer, CheckConstraint("nota BETWEEN 1 AND 5"))
    comentario = Column(Text)
    criado_em = Column(DateTime, default=func.now())

    __table_args__ = (UniqueConstraint("ordem_servico_id", "tipo_avaliacao"),)

    ordem_servico = relationship("OrdemServico", back_populates="avaliacoes")
    avaliador = relationship("Usuario", foreign_keys=[avaliador_id])
    avaliado = relationship("Usuario", foreign_keys=[avaliado_id])


class Transacao(Base):
    __tablename__ = "transacoes"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    ordem_servico_id = Column(UUID(as_uuid=False), ForeignKey("ordens_servico.id"))
    tipo = Column(
        String(30),
        CheckConstraint("tipo IN ('PAGAMENTO','REEMBOLSO','SAQUE','TAXA_PLATAFORMA','CASHBACK','ESTORNO')"),
        nullable=False,
    )
    gateway = Column(String(50))
    gateway_transaction_id = Column(Text)
    valor_total = Column(Numeric(10, 2))
    valor_plataforma = Column(Numeric(10, 2))
    valor_prestador = Column(Numeric(10, 2))
    status = Column(
        String(30),
        CheckConstraint("status IN ('PENDENTE','RETIDO','LIBERADO','REEMBOLSADO','FALHOU')"),
    )
    criado_em = Column(DateTime, default=func.now())

    ordem_servico = relationship("OrdemServico", back_populates="transacoes")


class Carteira(Base):
    __tablename__ = "carteiras"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"))
    saldo = Column(Numeric(10, 2), default=0)
    saldo_bloqueado = Column(Numeric(10, 2), default=0)

    usuario = relationship("Usuario", back_populates="carteira")
    movimentos = relationship("MovimentoCarteira", back_populates="carteira")

    __table_args__ = (
        UniqueConstraint("usuario_id", name="uq_carteiras_usuario"),
        CheckConstraint("saldo >= 0", name="ck_carteiras_saldo_nao_negativo"),
        CheckConstraint("saldo_bloqueado >= 0", name="ck_carteiras_bloqueado_nao_negativo"),
    )


class MovimentoCarteira(Base):
    __tablename__ = "movimentos_carteira"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    carteira_id = Column(UUID(as_uuid=False), ForeignKey("carteiras.id"))
    tipo = Column(String(50))
    valor = Column(Numeric(10, 2))
    saldo_apos = Column(Numeric(10, 2))
    descricao = Column(Text)
    criado_em = Column(DateTime, default=func.now())

    carteira = relationship("Carteira", back_populates="movimentos")


class ContaBancaria(Base):
    __tablename__ = "contas_bancarias"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id", ondelete="CASCADE"))
    banco = Column(String(10), nullable=False)
    agencia = Column(String(10), nullable=False)
    conta = Column(String(20), nullable=False)
    digito = Column(String(5))
    tipo_conta = Column(
        String(20),
        CheckConstraint("tipo_conta IN ('CORRENTE','POUPANCA','PIX')"),
        nullable=False,
    )
    chave_pix = Column(Text)
    titular = Column(String(255), nullable=False)
    cpf_cnpj = Column(String(20), nullable=False)
    is_principal = Column(Boolean, default=False)
    is_verificada = Column(Boolean, default=False)
    is_bloqueada = Column(Boolean, nullable=False, default=False, server_default="false")
    tipo_chave_pix = Column(String(20))
    # Até quando a chave não aceita saque: carência depois de trocar (ver bank_accounts.save_pix_key).
    liberada_em = Column(DateTime)
    removida_em = Column(DateTime)
    criado_em = Column(DateTime, default=func.now())

    usuario = relationship("Usuario", back_populates="contas_bancarias")


class Saque(Base):
    __tablename__ = "saques"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"))
    conta_bancaria_id = Column(UUID(as_uuid=False), ForeignKey("contas_bancarias.id"))
    valor = Column(Numeric(10, 2), nullable=False)
    status = Column(
        String(20),
        CheckConstraint("status IN ('SOLICITADO','EM_PROCESSAMENTO','CONCLUIDO','FALHOU','CANCELADO')"),
        default="SOLICITADO",
    )
    codigo_transferencia = Column(Text)
    motivo_falha = Column(Text)
    solicitado_em = Column(DateTime, default=func.now())
    processado_em = Column(DateTime)

    usuario = relationship("Usuario")
    conta_bancaria = relationship("ContaBancaria")


class DisponibilidadePrestador(Base):
    __tablename__ = "disponibilidade_prestador"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    prestador_id = Column(UUID(as_uuid=False), ForeignKey("prestadores.id"))
    dia_semana = Column(Integer)
    hora_inicio = Column(Time)
    hora_fim = Column(Time)

    prestador = relationship("Prestador", back_populates="disponibilidade")


class BloqueioAgenda(Base):
    __tablename__ = "bloqueios_agenda"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    prestador_id = Column(UUID(as_uuid=False), ForeignKey("prestadores.id"))
    cliente_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    inicio = Column(DateTime)
    fim = Column(DateTime)
    motivo = Column(Text)
    titulo = Column(String(120))
    local = Column(String(250))
    dia_inteiro = Column(Boolean, nullable=False, default=False, server_default="false")

    prestador = relationship("Prestador", back_populates="bloqueios")


class Denuncia(Base):
    __tablename__ = "denuncias"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    denunciante_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=False)
    prestador_id = Column(UUID(as_uuid=False), ForeignKey("prestadores.id"), nullable=False)
    motivo = Column(String(50), nullable=False)
    descricao = Column(Text)
    status = Column(String(20), nullable=False, default="PENDENTE")
    observacao = Column(Text)
    resolvido_por = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    resolvido_em = Column(DateTime)
    criado_em = Column(DateTime, default=func.now())


class RevisaoFoto(Base):
    """Fila de moderação das fotos que o usuário publica (perfil e capa do prestador).

    A foto vale na hora; a revisão é posterior. Recusar remove a foto do perfil e avisa o
    usuário. Uma troca nova antes da revisão marca a anterior como SUBSTITUIDA, para a fila
    mostrar só o que está publicado.
    """
    __tablename__ = "revisoes_foto"
    __table_args__ = (
        CheckConstraint("tipo IN ('PERFIL','CAPA')", name="ck_revisoes_foto_tipo"),
        CheckConstraint(
            "status IN ('PENDENTE','APROVADA','RECUSADA','SUBSTITUIDA')", name="ck_revisoes_foto_status"
        ),
    )
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=False, index=True)
    prestador_id = Column(UUID(as_uuid=False), ForeignKey("prestadores.id"), nullable=True)
    tipo = Column(String(10), nullable=False)
    foto = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="PENDENTE")
    motivo = Column(Text)
    revisado_por = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    revisado_em = Column(DateTime)
    criado_em = Column(DateTime, default=func.now(), index=True)


class Disputa(Base):
    __tablename__ = "disputas"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    ordem_servico_id = Column(UUID(as_uuid=False), ForeignKey("ordens_servico.id"))
    aberto_por = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"))
    motivo = Column(Text)
    status = Column(String(20), CheckConstraint("status IN ('ABERTA','EM_ANALISE','FINALIZADA')"))
    resolucao = Column(String(20))
    percentual_cliente = Column(Numeric(5, 2))
    observacao = Column(Text)
    resolvido_por = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    responsavel_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    criado_em = Column(DateTime, default=func.now())
    resolvido_em = Column(DateTime)

    ordem_servico = relationship("OrdemServico", back_populates="disputas")
    aberto_por_usuario = relationship("Usuario", foreign_keys=[aberto_por])
    resolvido_por_usuario = relationship("Usuario", foreign_keys=[resolvido_por])


class Verificacao(Base):
    __tablename__ = "verificacoes"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id"))
    status = Column(String(20), CheckConstraint("status IN ('PENDENTE','APROVADO','RECUSADO')"))
    documento_url = Column(Text)
    selfie_url = Column(Text)
    motivo_recusa = Column(Text)
    criado_em = Column(DateTime, default=func.now())

    usuario = relationship("Usuario", back_populates="verificacoes")


class Notificacao(Base):
    __tablename__ = "notificacoes"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id", ondelete="CASCADE"))
    titulo = Column(String(255), nullable=False)
    corpo = Column(Text)
    tipo = Column(
        String(50),
        CheckConstraint(
            "tipo IN ('PROPOSTA_RECEBIDA','PROPOSTA_ACEITA','PROPOSTA_RECUSADA','CONTRAPROPOSTA',"
            "'NOVA_MENSAGEM','OS_AGENDADA','OS_EM_ANDAMENTO','OS_CONCLUIDA','PAGAMENTO_RECEBIDO',"
            "'PAGAMENTO_LIBERADO','NOVA_AVALIACAO','DISPUTA_ABERTA','DISPUTA_RESOLVIDA',"
            "'KYC_APROVADO','KYC_RECUSADO','NOVA_SOLICITACAO','SOLICITACAO_CANCELADA','OS_CANCELADA',"
            "'AVISO_ADMIN','CERTIFICADO_APROVADO','CERTIFICADO_RECUSADO')"
        ),
        nullable=False,
    )
    entidade = Column(String(50))
    entidade_id = Column(UUID(as_uuid=False))
    lida = Column(Boolean, default=False)
    enviada_push = Column(Boolean, default=False)
    criado_em = Column(DateTime, default=func.now())

    usuario = relationship("Usuario", back_populates="notificacoes")

    __table_args__ = (Index("idx_notificacoes_usuario", "usuario_id", "lida", "criado_em"),)


class LogAtividade(Base):
    __tablename__ = "logs_atividade"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False))
    entidade = Column(String(50))
    entidade_id = Column(UUID(as_uuid=False))
    acao = Column(String(50))
    dados = Column("metadata", JSON)
    criado_em = Column(DateTime, default=func.now())


class Conversation(Base):
    __tablename__ = "conversations"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    session_id = Column(String(255), nullable=False, index=True)
    role = Column(String(20), CheckConstraint("role IN ('user','assistant','system')"), nullable=False)
    content = Column(Text, nullable=False)
    criado_em = Column(DateTime, default=func.now(), index=True)

    __table_args__ = (Index("conversations_session_id_idx", "session_id", "criado_em"),)

class PaymentStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"
    CHARGED_BACK = "charged_back"


class Payment(Base):
    """Cobrança Pix no Mercado Pago. Uma OS pode ter várias tentativas, mas no máximo uma
    pendente e uma capturada (índices parciais na migration d6a1f3c8e2b7)."""
    __tablename__ = "payments"

    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    order_id = Column(UUID(as_uuid=False), ForeignKey("ordens_servico.id"), nullable=False, index=True)
    mp_order_id = Column(String, unique=True, nullable=True, index=True)  # legado (Orders API)
    mp_payment_id = Column(String(40), unique=True, nullable=True)
    # Determinística por OS e tentativa: repetir a chamada ao gateway devolve a mesma cobrança.
    idempotency_key = Column(String(100), unique=True, nullable=True)
    tentativa = Column(Integer, nullable=False, default=1, server_default="1")
    metodo = Column(String(20), nullable=False, default="PIX", server_default="PIX")
    status = Column(Enum(PaymentStatus), default=PaymentStatus.PENDING, nullable=False)
    mp_status = Column(String(30))
    mp_status_detail = Column(String(60))
    valor_servico = Column(Numeric(10, 2))
    taxa_cliente = Column(Numeric(10, 2))
    amount = Column(Numeric(10, 2), nullable=False)  # total cobrado do cliente = serviço + taxa
    tarifa_gateway = Column(Numeric(10, 2))
    valor_reembolsado = Column(Numeric(10, 2), nullable=False, default=0, server_default="0")
    # True só no pagamento que quitou a OS. Aprovado e não capturado = duplicado, deve ser estornado.
    capturado = Column(Boolean, nullable=False, default=False, server_default="false")
    qr_code = Column(Text)
    qr_code_base64 = Column(Text)
    ticket_url = Column(Text)
    expira_em = Column(DateTime)
    aprovado_em = Column(DateTime)
    raw_webhook_payload = Column(String, nullable=True)  # legado
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class WebhookEvent(Base):
    """Registro de cada notificação recebida; a unicidade descarta reenvios do provedor."""
    __tablename__ = "webhook_events"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    provedor = Column(String(30), nullable=False)
    request_id = Column(String(120), nullable=False)
    topico = Column(String(50))
    recurso_id = Column(String(120))
    payload = Column(JSON)
    recebido_em = Column(DateTime, default=func.now(), nullable=False)

    __table_args__ = (UniqueConstraint("provedor", "request_id", name="uq_webhook_events_provedor_request"),)


class DispositivoPush(Base):
    """Token FCM de um aparelho. Único por token: ao trocar de conta no mesmo aparelho, o token muda de dono."""
    __tablename__ = "dispositivos_push"
    id = Column(UUID(as_uuid=False), primary_key=True, default=gen_uuid)
    usuario_id = Column(UUID(as_uuid=False), ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(String(512), nullable=False, unique=True)
    plataforma = Column(String(20))
    atualizado_em = Column(DateTime, default=func.now(), onupdate=func.now())
