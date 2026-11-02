-- Limpeza dos dados FINANCEIROS de teste antes de ligar o Pix em produção.
-- Levantamento feito em 2026-11-02 (somente leitura). NÃO apaga usuários, OS, chats nem avaliações.
--
-- O que sai:
--   * transacoes: 16 PAGAMENTO Stripe PENDENTE (nunca cobrados) + 1 PAGAMENTO simulado
--     ("sim-…", OS-2026-00029) que ficou RETIDO mesmo com a OS finalizada;
--   * payments: 2 cobranças pendentes do fluxo antigo (Orders API, pedidos de teste "ORDTST…");
--   * movimentos_carteira: 1 crédito de R$ 85,00 vindo do pagamento simulado;
--   * carteiras: zera o saldo de R$ 85,00 (dinheiro que nunca entrou) e remove 6 carteiras sem usuário.
--
-- Segurança: tudo numa transação; os blocos DO conferem as quantidades esperadas e abortam
-- (ROLLBACK automático) se o banco não estiver exatamente como no levantamento.

BEGIN;

DO $$
BEGIN
  IF (SELECT count(*) FROM transacoes) <> 17
     OR (SELECT count(*) FROM transacoes WHERE gateway = 'STRIPE' AND status = 'PENDENTE') <> 16
     OR (SELECT count(*) FROM transacoes WHERE gateway_transaction_id LIKE 'sim-%') <> 1 THEN
    RAISE EXCEPTION 'transacoes diferentes do levantamento: abortado';
  END IF;
  IF (SELECT count(*) FROM payments) <> 2 THEN
    RAISE EXCEPTION 'payments diferentes do levantamento: abortado';
  END IF;
  IF (SELECT count(*) FROM movimentos_carteira) <> 1
     OR (SELECT count(*) FROM saques) <> 0 THEN
    RAISE EXCEPTION 'movimentos/saques diferentes do levantamento: abortado';
  END IF;
  IF (SELECT coalesce(sum(saldo), 0) FROM carteiras) <> 85
     OR (SELECT coalesce(sum(saldo_bloqueado), 0) FROM carteiras) <> 0 THEN
    RAISE EXCEPTION 'saldos diferentes do levantamento: abortado';
  END IF;
END $$;

DELETE FROM transacoes;
DELETE FROM payments;
DELETE FROM movimentos_carteira;
UPDATE carteiras SET saldo = 0, saldo_bloqueado = 0 WHERE saldo <> 0 OR saldo_bloqueado <> 0;
DELETE FROM carteiras WHERE usuario_id IS NULL;

DO $$
BEGIN
  IF (SELECT count(*) FROM transacoes) + (SELECT count(*) FROM payments) + (SELECT count(*) FROM movimentos_carteira) <> 0
     OR (SELECT count(*) FROM carteiras WHERE saldo <> 0 OR saldo_bloqueado <> 0 OR usuario_id IS NULL) <> 0 THEN
    RAISE EXCEPTION 'limpeza incompleta: abortado';
  END IF;
END $$;

COMMIT;
