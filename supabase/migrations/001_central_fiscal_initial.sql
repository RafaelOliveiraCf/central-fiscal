-- Central Fiscal — schema cloud (Supabase)
-- Projeto: NOTAS FISCAIS (rwiszrdyhekygqldoyfn)

CREATE TABLE IF NOT EXISTS usuarios (
  id SERIAL PRIMARY KEY,
  login VARCHAR(50) NOT NULL UNIQUE,
  nome VARCHAR(120) NOT NULL,
  senha_hash VARCHAR(255) NOT NULL,
  admin BOOLEAN NOT NULL DEFAULT FALSE,
  ativo BOOLEAN NOT NULL DEFAULT TRUE,
  criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  ultimo_acesso TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS empresas (
  id SERIAL PRIMARY KEY,
  cnpj VARCHAR(14) NOT NULL UNIQUE,
  razao_social VARCHAR(255) NOT NULL,
  nome_fantasia VARCHAR(255),
  logradouro VARCHAR(255),
  numero VARCHAR(20),
  complemento VARCHAR(100),
  bairro VARCHAR(100),
  municipio VARCHAR(100),
  uf VARCHAR(2),
  cep VARCHAR(10),
  cnae VARCHAR(20),
  situacao_cadastral VARCHAR(50),
  codigo_municipio VARCHAR(10),
  cadastro_economico VARCHAR(20),
  nfse_serie VARCHAR(10) DEFAULT '1',
  inscricao_estadual VARCHAR(20),
  situacao_inscricao_estadual VARCHAR(40),
  certificado_thumbprint VARCHAR(64),
  certificado_status VARCHAR(20) NOT NULL DEFAULT 'nao_encontrado',
  certificado_validade TIMESTAMPTZ,
  contador_thumbprint VARCHAR(64),
  nfe_nacional_sync_em TIMESTAMPTZ,
  nfe_nacional_liberada_em TIMESTAMPTZ,
  api_fonte VARCHAR(30),
  observacoes TEXT,
  ativo BOOLEAN NOT NULL DEFAULT TRUE,
  criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_empresas_cnpj ON empresas (cnpj);

CREATE TABLE IF NOT EXISTS certificados_cache (
  id SERIAL PRIMARY KEY,
  thumbprint VARCHAR(64) NOT NULL UNIQUE,
  subject VARCHAR(500) NOT NULL,
  cnpj_cpf VARCHAR(14),
  tipo VARCHAR(10) NOT NULL,
  papel VARCHAR(20) NOT NULL DEFAULT 'empresa',
  e_contador BOOLEAN NOT NULL DEFAULT FALSE,
  valido_de TIMESTAMPTZ,
  valido_ate TIMESTAMPTZ,
  vencido BOOLEAN NOT NULL DEFAULT FALSE,
  atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_certificados_cache_thumbprint ON certificados_cache (thumbprint);
CREATE INDEX IF NOT EXISTS ix_certificados_cache_cnpj_cpf ON certificados_cache (cnpj_cpf);

CREATE TABLE IF NOT EXISTS configuracao_panambi (
  id INTEGER PRIMARY KEY DEFAULT 1,
  username VARCHAR(120) NOT NULL DEFAULT '',
  password VARCHAR(255) NOT NULL DEFAULT '',
  cadastro VARCHAR(50) NOT NULL DEFAULT '',
  serie VARCHAR(10) NOT NULL DEFAULT '1',
  atualizado_em TIMESTAMPTZ
);

-- Usuário admin inicial: Rafael / admin (bcrypt)
INSERT INTO usuarios (login, nome, senha_hash, admin, ativo)
VALUES (
  'Rafael',
  'Rafael',
  '$2b$12$93mIeudT1vtMKnyhNHKiv.Zr0J.JZAwXC31931RbtNma2BsfX5aLK',
  TRUE,
  TRUE
)
ON CONFLICT (login) DO NOTHING;

ALTER TABLE usuarios ENABLE ROW LEVEL SECURITY;
ALTER TABLE empresas ENABLE ROW LEVEL SECURITY;
ALTER TABLE certificados_cache ENABLE ROW LEVEL SECURITY;
ALTER TABLE configuracao_panambi ENABLE ROW LEVEL SECURITY;

CREATE POLICY backend_only_usuarios ON usuarios FOR ALL TO authenticated, anon USING (false);
CREATE POLICY backend_only_empresas ON empresas FOR ALL TO authenticated, anon USING (false);
CREATE POLICY backend_only_certificados ON certificados_cache FOR ALL TO authenticated, anon USING (false);
CREATE POLICY backend_only_panambi ON configuracao_panambi FOR ALL TO authenticated, anon USING (false);
