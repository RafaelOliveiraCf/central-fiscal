-- tipo 'desconhecido' tem 12 caracteres; coluna era VARCHAR(10)

ALTER TABLE certificados_cache ALTER COLUMN tipo TYPE VARCHAR(20);
