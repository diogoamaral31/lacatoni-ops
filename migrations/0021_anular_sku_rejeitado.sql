-- PE-115: um SKU rejeitado fica anulado e gera-se um novo. Para o novo entrar, a ligação da linha
-- ao antigo sai. `linha_sku` continua sem UPDATE; o DELETE só passa numa versão com um SKU
-- rejeitado. O SKU rejeitado fica na tabela `sku`, com quem rejeitou e porquê.

CREATE FUNCTION linha_sku_guarda() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND EXISTS (
            SELECT 1 FROM proposta_linha minha
            JOIN proposta_linha outra ON outra.versao_id = minha.versao_id
            JOIN linha_sku ls ON ls.linha_id = outra.id
            JOIN sku s ON s.id = ls.sku_id
            WHERE minha.id = OLD.linha_id AND s.validacao = 'rejeitado') THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION '% é só de acréscimo (% recusado)', TG_TABLE_NAME, TG_OP;
END $$;

CREATE OR REPLACE TRIGGER linha_sku_no_update_delete BEFORE UPDATE OR DELETE ON linha_sku
    FOR EACH ROW EXECUTE FUNCTION linha_sku_guarda();

GRANT DELETE ON linha_sku TO lacatoni_app;
