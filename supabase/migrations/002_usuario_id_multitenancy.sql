-- Multi-tenant: cada usuário vê apenas suas empresas, KPIs e certificados

ALTER TABLE empresas ADD COLUMN IF NOT EXISTS usuario_id INTEGER REFERENCES usuarios(id);
ALTER TABLE certificados_cache ADD COLUMN IF NOT EXISTS usuario_id INTEGER REFERENCES usuarios(id);
ALTER TABLE configuracao_panambi ADD COLUMN IF NOT EXISTS usuario_id INTEGER REFERENCES usuarios(id);

-- Backfill: dados existentes pertencem ao admin inicial (Rafael)
UPDATE empresas
SET usuario_id = (SELECT id FROM usuarios WHERE login = 'Rafael' LIMIT 1)
WHERE usuario_id IS NULL;

UPDATE certificados_cache
SET usuario_id = (SELECT id FROM usuarios WHERE login = 'Rafael' LIMIT 1)
WHERE usuario_id IS NULL;

UPDATE configuracao_panambi
SET usuario_id = (SELECT id FROM usuarios WHERE login = 'Rafael' LIMIT 1)
WHERE usuario_id IS NULL AND id = 1;

-- Empresas: CNPJ único por usuário (não global)
ALTER TABLE empresas DROP CONSTRAINT IF EXISTS empresas_cnpj_key;
DROP INDEX IF EXISTS empresas_cnpj_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_empresas_usuario_cnpj ON empresas (usuario_id, cnpj);

-- Certificados: thumbprint único por usuário
ALTER TABLE certificados_cache DROP CONSTRAINT IF EXISTS certificados_cache_thumbprint_key;
DROP INDEX IF EXISTS certificados_cache_thumbprint_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_certificados_usuario_thumbprint
  ON certificados_cache (usuario_id, thumbprint);

-- Panambi: uma configuração por usuário
CREATE UNIQUE INDEX IF NOT EXISTS uq_configuracao_panambi_usuario
  ON configuracao_panambi (usuario_id);

CREATE INDEX IF NOT EXISTS ix_empresas_usuario_id ON empresas (usuario_id);
CREATE INDEX IF NOT EXISTS ix_certificados_cache_usuario_id ON certificados_cache (usuario_id);
CREATE INDEX IF NOT EXISTS ix_configuracao_panambi_usuario_id ON configuracao_panambi (usuario_id);
