-- dim_municipio: the 853 MG municipalities with their IBGE regions.
-- Source: data/geo/mg_municipios_regioes.json (IBGE localities API, flat
-- view; see docs/fontes.md). Current regional division (2017): regiao
-- intermediaria and regiao imediata; former division: mesorregiao and
-- microrregiao (code only). All codes are IBGE codes as VARCHAR;
-- codigo_municipio has 7 digits, the same type as codigo_municipio_prova
-- and codigo_municipio_escola in fct_individual.

CREATE OR REPLACE TABLE dim_municipio AS
SELECT
    CAST("municipio-id" AS VARCHAR) AS codigo_municipio,
    "municipio-nome" AS nome_municipio,
    CAST("regiao-intermediaria-id" AS VARCHAR) AS codigo_regiao_intermediaria,
    "regiao-intermediaria-nome" AS regiao_intermediaria,
    CAST("regiao-imediata-id" AS VARCHAR) AS codigo_regiao_imediata,
    "regiao-imediata-nome" AS regiao_imediata,
    CAST("mesorregiao-id" AS VARCHAR) AS codigo_mesorregiao,
    "mesorregiao-nome" AS mesorregiao,
    CAST("microrregiao-id" AS VARCHAR) AS codigo_microrregiao
FROM read_json(
    'data/geo/mg_municipios_regioes.json',
    columns = {
        'municipio-id': 'BIGINT',
        'municipio-nome': 'VARCHAR',
        'microrregiao-id': 'BIGINT',
        'mesorregiao-id': 'BIGINT',
        'mesorregiao-nome': 'VARCHAR',
        'regiao-imediata-id': 'BIGINT',
        'regiao-imediata-nome': 'VARCHAR',
        'regiao-intermediaria-id': 'BIGINT',
        'regiao-intermediaria-nome': 'VARCHAR',
        'UF-sigla': 'VARCHAR'
    }
)
WHERE "UF-sigla" = 'MG'
ORDER BY codigo_municipio;
