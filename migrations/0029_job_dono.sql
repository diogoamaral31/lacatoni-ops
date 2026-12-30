-- PE-601: cada reserva de um job tem um dono. Quem perdeu o lease já não conclui, falha, renova nem adia o job (fencing).
ALTER TABLE job ADD COLUMN dono uuid;
