-- PE-602: uma caixa de teste, com emails inventados. Só estas podem chegar a um fornecedor de LLM gratuito (Q13).
ALTER TABLE caixa_email ADD COLUMN sintetica boolean NOT NULL DEFAULT false;
