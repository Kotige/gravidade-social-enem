-- Test 13 (integrity): dim_municipio has the 853 MG municipalities, one
-- row each, 7-digit codes and no NULLs (names and region codes); every
-- MG codigo_municipio_prova in fct_individual has a match in
-- dim_municipio.

WITH contagem AS (
    SELECT
        count(*) AS qtd,
        count(DISTINCT codigo_municipio) AS qtd_distintos,
        count(*) FILTER (
            WHERE codigo_municipio IS NULL
                OR nome_municipio IS NULL
                OR codigo_regiao_intermediaria IS NULL
                OR regiao_intermediaria IS NULL
                OR codigo_regiao_imediata IS NULL
                OR regiao_imediata IS NULL
                OR codigo_mesorregiao IS NULL
                OR mesorregiao IS NULL
                OR codigo_microrregiao IS NULL
        ) AS qtd_com_nulo,
        count(*) FILTER (
            WHERE NOT regexp_full_match(codigo_municipio, '31[0-9]{5}')
        ) AS qtd_codigo_invalido
    FROM dim_municipio
)

SELECT
    'dim_municipio' AS problema,
    NULL AS codigo_municipio_prova,
    qtd,
    qtd_distintos,
    qtd_com_nulo,
    qtd_codigo_invalido
FROM contagem
WHERE qtd <> 853
    OR qtd_distintos <> 853
    OR qtd_com_nulo > 0
    OR qtd_codigo_invalido > 0

UNION ALL

SELECT
    'sem_correspondencia',
    f.codigo_municipio_prova,
    count(*),
    NULL,
    NULL,
    NULL
FROM fct_individual AS f
LEFT JOIN dim_municipio AS d ON f.codigo_municipio_prova = d.codigo_municipio
WHERE f.sigla_estado_prova = 'MG'
    AND d.codigo_municipio IS NULL
GROUP BY f.codigo_municipio_prova;
