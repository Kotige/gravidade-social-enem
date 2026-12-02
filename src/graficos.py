"""Chart helpers for the exploratory analysis (Etapa 3), built on matplotlib.

Visual identity shared with the portfolio:
    background #f8f7fa, text #26252b
    main #58628a (dark #414a6c), sage #6f8a6b, ochre #c08a3e (highlight only)
    IBM Plex Serif for titles, IBM Plex Sans for text, IBM Plex Mono for numbers

The functions never write titles, captions or interpretation on their own:
every text shown on a figure comes from a parameter.

Usage:
    from src import graficos as gr
    gr.aplicar_tema()
    fig, ax = gr.serie_temporal(df, "ano", "media_nota_mt", "rede",
                                titulo="...", marcar_quebra=True)
    gr.salvar(fig, "nome_do_grafico")

The chart palette is an extension of the brand palette, adjusted for
contrast and color vision deficiency: same hues where possible, with
chroma and lightness changed so the colors stay distinguishable on a
chart. The exact brand colors remain available in CORES for non-data
elements.

Color choices (checked with an OKLab/CVD validator against the #f8f7fa
background, simulating protanopia and deuteranopia, all pairs compared):
    - CORES_REDE: the brand hues of "principal" and "salvia" with chroma
      raised to 0.105 (the exact brand colors read as gray in a chart and
      sit too close to each other), plus a wine third hue far from the
      ochre. Worst pair: CVD dE 10.4, normal-vision dE 15.5, all >= 3:1.
    - cores_sequenciais(n): one indigo hue (brand hue 273 deg), OKLCH
      lightness 0.74 -> 0.29. Monotone, light end >= 2:1 on the background,
      adjacent lightness steps >= 0.06 for n <= 8.
    - CORES["nao_sei"]: neutral gray (#86858d, 3.4:1) for categories
      outside the ordered levels (FORA_DA_SEQUENCIA, e.g. "nao_sei").
      They never take a ramp step, always come after the ordered levels,
      sit apart from them in bar charts (extra gap) and use a dashed line
      in densities and time series, so they are not read as one more level.
    - Map ramp (_cores_mapa, used by mapa_municipios): same hue, OKLCH
      lightness 0.95 -> 0.29, chroma near zero at the light end, so the
      lightest class sits close to the background and the full lightness
      range encodes the value (small differences stay visible).
    - CORES["sem_dados"]: light neutral (#dedce3) with a diagonal hatch
      for municipalities without a value in maps; the hatch keeps it from
      being read as a class of the map ramp.
"""

from __future__ import annotations

import functools
import json
import math
import re
import warnings
from collections.abc import Mapping, Sequence
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib import font_manager
from matplotlib.ticker import (
    FixedLocator,
    Formatter,
    FuncFormatter,
    LogLocator,
    MaxNLocator,
    NullFormatter,
    NullLocator,
)
from matplotlib.transforms import Bbox

ROOT = Path(__file__).resolve().parents[1]
FIGURES_DIR = ROOT / "reports" / "figures"
# Simplified IBGE mesh built by scripts/geo_mg.py (see docs/fontes.md).
MALHA_MG = ROOT / "data" / "geo" / "mg_municipios_2025.geojson"

# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------

CORES = {
    "fundo": "#f8f7fa",
    "texto": "#26252b",
    "texto_secundario": "#5f5e68",  # 6.1:1 on fundo
    "grade": "#e4e2e8",
    "eixo": "#b9b7c0",
    "principal": "#58628a",
    "principal_escuro": "#414a6c",
    "salvia": "#6f8a6b",
    "ocre": "#c08a3e",
    "neutro": "#a3a1ab",  # non-highlighted series when a highlight is used
    "nao_sei": "#86858d",  # categories outside the ordered levels, 3.4:1
    "sem_dados": "#dedce3",  # map areas without a value; lighter than the ramp
}

# Categories that are not a level of an ordered scale (e.g. "don't know"
# in schooling). They get CORES["nao_sei"] and are kept apart from the levels.
FORA_DA_SEQUENCIA = ("nao_sei",)

# Extra space (in bar slots) between ordered levels and FORA_DA_SEQUENCIA.
_ESPACO_FORA = 0.5

DESTAQUE = CORES["ocre"]

# Fixed order: federal, estadual_municipal, privada. Color follows the
# entity, so a chart with only two networks keeps these same colors.
CORES_REDE = {
    "federal": "#505e9f",
    "estadual_municipal": "#5b9054",
    "privada": "#984260",
}

# Generic categorical order for groups that are not networks.
CATEGORICA = list(CORES_REDE.values())

FONTE_TITULO = "IBM Plex Serif"
FONTE_TEXTO = "IBM Plex Sans"
FONTE_NUMERO = "IBM Plex Mono"

# Sequential ramp parameters (OKLCH).
_SEQ_L = (0.74, 0.29)
# Maps only: the light end almost reaches the background (L 0.976), so the
# whole lightness range carries the value and small differences show.
_SEQ_L_MAPA = (0.95, 0.29)
_SEQ_HUE = 273.0
_SEQ_MAX_PASSOS = 8

# Break in the questionnaire/series between these two years (see D002, D006).
QUEBRA_PADRAO = (2023, 2024)

_PLEX_FILE = re.compile(r"^IBMPlex(Sans|Serif|Mono)-[A-Za-z]+\.(ttf|otf)$")


# ---------------------------------------------------------------------------
# Number formatting (pt-BR: 1.234,5)
# ---------------------------------------------------------------------------


def formatar_numero(valor: float, casas: int = 0) -> str:
    """Format a number with pt-BR separators (thousands '.', decimal ',')."""
    if valor is None or (isinstance(valor, float) and math.isnan(valor)):
        return ""
    texto = f"{valor:,.{casas}f}"
    return texto.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


class _FormatadorPtBr(Formatter):
    """Tick formatter with pt-BR separators.

    With casas=None the number of decimals follows the tick spacing, so
    ticks 0.002, 0.004 or 0.475, 0.500 are never rounded into duplicates.
    """

    def __init__(self, casas: int | None = None, sufixo: str = ""):
        self.casas = casas
        self.sufixo = sufixo

    def _casas_auto(self) -> int:
        locs = np.asarray(self.locs, dtype=float)
        if locs.size < 2:
            return 0
        passo = np.min(np.abs(np.diff(locs)))
        if passo <= 0:
            return 0
        casas = max(0, -math.floor(math.log10(passo) + 1e-9))
        # Extra decimal for steps like 0.25 or 0.025.
        if not math.isclose(round(passo, casas), passo, rel_tol=1e-6):
            casas += 1
        return casas

    def __call__(self, x, pos=None):
        casas = self.casas if self.casas is not None else self._casas_auto()
        return formatar_numero(x, casas) + self.sufixo


def _formatador_eixo(casas: int | None = None) -> Formatter:
    return _FormatadorPtBr(casas)


# ---------------------------------------------------------------------------
# Colors
# ---------------------------------------------------------------------------


def _oklch_para_hex(L: float, C: float, h: float) -> str:
    a = C * math.cos(math.radians(h))
    b = C * math.sin(math.radians(h))
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_**3, m_**3, s_**3
    rgb = (
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076152176 * s,
    )

    def _to_srgb(c: float) -> int:
        c = min(1.0, max(0.0, c))
        c = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
        return round(c * 255)

    return "#" + "".join(f"{_to_srgb(c):02x}" for c in rgb)


def cores_sequenciais(n: int) -> list[str]:
    """Return n colors of the sequential ramp, light (first) to dark (last).

    Use for ordered bands (income, schooling). Above 8 steps adjacent colors
    get too close to tell apart; a warning is issued.
    """
    if n < 1:
        raise ValueError("n must be >= 1")
    if n > _SEQ_MAX_PASSOS:
        warnings.warn(
            f"{n} sequential steps: adjacent colors fall below the minimum "
            f"lightness gap (validated up to {_SEQ_MAX_PASSOS}). Consider "
            "grouping the bands.",
            stacklevel=2,
        )
    if n == 1:
        return [CORES["principal"]]
    return _rampa(n, _SEQ_L)


def _rampa(n: int, luminancias: tuple[float, float], croma0: float = 0.06) -> list[str]:
    """n OKLCH steps of the sequential hue between two lightness values."""
    l0, l1 = luminancias
    cores = []
    for i in range(n):
        t = i / (n - 1)
        L = l0 - (l0 - l1) * t
        # Chroma grows from the light end (near-white stays near-neutral).
        C = croma0 + (0.06 - croma0) * t + 0.03 * math.sin(math.pi * t)
        cores.append(_oklch_para_hex(L, C, _SEQ_HUE))
    return cores


def _cores_mapa(n: int) -> list[str]:
    """Map ramp: light end close to CORES["fundo"], dark end as the ramp."""
    if n < 2:
        raise ValueError("n must be >= 2")
    return _rampa(n, _SEQ_L_MAPA, croma0=0.015)


def _cores_grupos(
    grupos: Sequence,
    cores: Mapping | Sequence | None,
    sequencial: bool,
    destaque=None,
) -> dict:
    """Resolve one color per group, keeping color tied to the entity."""
    grupos = list(grupos)
    if destaque is not None:
        return {g: (DESTAQUE if g == destaque else CORES["neutro"]) for g in grupos}
    if isinstance(cores, Mapping):
        faltando = [g for g in grupos if g not in cores]
        if faltando:
            raise ValueError(f"no color given for groups: {faltando}")
        return {g: cores[g] for g in grupos}
    if cores is not None:
        cores = list(cores)
        if len(cores) < len(grupos):
            raise ValueError("fewer colors than groups")
        return dict(zip(grupos, cores))
    fora = {g: CORES["nao_sei"] for g in grupos if _fora(g)}
    niveis = [g for g in grupos if not _fora(g)]
    if sequencial:
        return {**dict(zip(niveis, cores_sequenciais(len(niveis)))), **fora} if niveis else fora
    if all(g in CORES_REDE for g in niveis):
        return {**{g: CORES_REDE[g] for g in niveis}, **fora}
    if len(niveis) > len(CATEGORICA):
        raise ValueError(
            f"{len(niveis)} groups but only {len(CATEGORICA)} categorical colors "
            "are validated; pass `cores`, use sequencial=True for ordered bands, "
            "or reduce the number of groups."
        )
    return {**dict(zip(niveis, CATEGORICA)), **fora}


def _fora(grupo) -> bool:
    """True for categories outside the ordered levels (e.g. 'nao_sei')."""
    return grupo in FORA_DA_SEQUENCIA


def _estilo(grupo) -> str | tuple:
    """Dashed line for FORA_DA_SEQUENCIA, solid otherwise."""
    return (0, (4, 2)) if _fora(grupo) else "solid"


def _fora_para_o_fim(grupos: Sequence) -> list:
    """Keep the order of the levels and move FORA_DA_SEQUENCIA to the end."""
    grupos = list(grupos)
    return [g for g in grupos if not _fora(g)] + [g for g in grupos if _fora(g)]


def _ordem_grupos(serie: pd.Series, ordem: Sequence | None) -> list:
    """Order groups; FORA_DA_SEQUENCIA always goes last."""
    presentes = list(pd.unique(serie.dropna()))
    if ordem is None:
        if all(g in CORES_REDE for g in presentes):
            resultado = [g for g in CORES_REDE if g in presentes]
        elif isinstance(serie.dtype, pd.CategoricalDtype):
            resultado = [g for g in serie.cat.categories if g in presentes]
        else:
            resultado = sorted(presentes)
    else:
        resultado = [g for g in ordem if g in presentes]
    return _fora_para_o_fim(resultado)


def _rotulo(grupo, rotulos: Mapping | None) -> str:
    if rotulos and grupo in rotulos:
        return str(rotulos[grupo])
    return str(grupo)


# ---------------------------------------------------------------------------
# Theme
# ---------------------------------------------------------------------------


def _registrar_fontes(pastas: Sequence[str | Path] | None = None) -> list[str]:
    """Add IBM Plex (Serif, Sans, Mono) files to matplotlib's font manager.

    matplotlib's font cache may predate the font install, so the files are
    registered explicitly. Returns the families missing after registration.
    """
    arquivos = font_manager.findSystemFonts(fontpaths=pastas)
    if pastas is None:
        arquivos += font_manager.findSystemFonts()
    for arquivo in set(arquivos):
        if _PLEX_FILE.match(Path(arquivo).name):
            try:
                font_manager.fontManager.addfont(arquivo)
            except (OSError, RuntimeError):
                continue
    nomes = {f.name for f in font_manager.fontManager.ttflist}
    return [f for f in (FONTE_TITULO, FONTE_TEXTO, FONTE_NUMERO) if f not in nomes]


def aplicar_tema(pastas_fontes: Sequence[str | Path] | None = None) -> None:
    """Configure matplotlib with the project's visual identity."""
    faltando = _registrar_fontes(pastas_fontes)
    if faltando:
        warnings.warn(
            f"fonts not found: {faltando}; matplotlib will fall back to its "
            "default. Install IBM Plex or pass `pastas_fontes`.",
            stacklevel=2,
        )

    mpl.rcParams.update(
        {
            "figure.facecolor": CORES["fundo"],
            "figure.figsize": (8, 4.8),
            "figure.dpi": 110,
            "savefig.facecolor": CORES["fundo"],
            "savefig.dpi": 200,
            "savefig.bbox": "tight",
            "savefig.pad_inches": 0.25,
            "axes.facecolor": CORES["fundo"],
            "axes.edgecolor": CORES["eixo"],
            "axes.linewidth": 0.8,
            "axes.labelcolor": CORES["texto_secundario"],
            "axes.labelsize": 10,
            "axes.titlesize": 14,
            "axes.titlelocation": "left",
            "axes.titlecolor": CORES["texto"],
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "axes.grid.axis": "y",
            "axes.axisbelow": True,
            "axes.prop_cycle": mpl.cycler(color=CATEGORICA),
            "grid.color": CORES["grade"],
            "grid.linewidth": 0.8,
            "font.family": "sans-serif",
            "font.sans-serif": [FONTE_TEXTO, "DejaVu Sans"],
            "font.serif": [FONTE_TITULO, "DejaVu Serif"],
            "font.monospace": [FONTE_NUMERO, "DejaVu Sans Mono"],
            "font.size": 10,
            "text.color": CORES["texto"],
            "xtick.color": CORES["eixo"],
            "ytick.color": CORES["eixo"],
            "xtick.labelcolor": CORES["texto_secundario"],
            "ytick.labelcolor": CORES["texto_secundario"],
            "xtick.labelsize": 9,
            "ytick.labelsize": 9,
            "xtick.major.size": 3,
            "ytick.major.size": 0,
            "legend.frameon": False,
            "legend.fontsize": 9,
            "legend.labelcolor": CORES["texto"],
            "lines.linewidth": 2,
            "lines.markersize": 6,
            "lines.solid_capstyle": "round",
            "patch.linewidth": 0,
        }
    )


# ---------------------------------------------------------------------------
# Shared layout helpers
# ---------------------------------------------------------------------------


def _novo_ax(ax, figsize):
    if ax is not None:
        return ax.figure, ax
    fig, ax = plt.subplots(figsize=figsize)
    return fig, ax


_ALTURA_LEGENDA = 20  # points reserved above the axes for the legend row
_ALTURA_SUBTITULO = 18  # points reserved for the subtitle line


def _textos(
    ax,
    titulo: str | None,
    subtitulo: str | None,
    rotulo_x: str | None,
    rotulo_y: str | None,
    nota: str | None,
) -> None:
    """Place caller-provided texts. Nothing is written when a text is None.

    Stacked above the axes, bottom to top: legend row (if any), subtitle,
    title. Call after _legenda.
    """
    base = 4 + (_ALTURA_LEGENDA if ax.get_legend() is not None else 0)
    if subtitulo:
        ax.annotate(
            subtitulo,
            xy=(0, 1),
            xycoords="axes fraction",
            xytext=(0, base),
            textcoords="offset points",
            ha="left",
            va="bottom",
            fontsize=10,
            color=CORES["texto_secundario"],
            annotation_clip=False,
        )
        base += _ALTURA_SUBTITULO
    if titulo:
        ax.set_title(
            titulo,
            fontfamily=FONTE_TITULO,
            fontweight="semibold",
            loc="left",
            pad=base + 4,
        )
    if rotulo_x is not None:
        ax.set_xlabel(rotulo_x)
    if rotulo_y is not None:
        ax.set_ylabel(rotulo_y)
    if nota:
        # Anchored below the x axis (ticks + label), aligned with the axes'
        # left edge. Anchoring to the figure edge does not work: with
        # bbox_inches="tight" the figure box is recomputed to include the
        # note, so a note placed relative to that box always falls outside it.
        ax.annotate(
            nota,
            xy=(0, 0),
            xycoords=_ancora_nota(ax),
            xytext=(0, -8),
            textcoords="offset points",
            ha="left",
            va="top",
            fontsize=8,
            color=CORES["texto_secundario"],
            annotation_clip=False,
        )


def _ancora_nota(ax):
    """Bbox (display coords) from the axes' left edge to the bottom of the x axis."""
    def _bbox(renderer):
        eixo_x = ax.xaxis.get_tightbbox(renderer)
        y0 = ax.bbox.y0 if eixo_x is None else min(ax.bbox.y0, eixo_x.y0)
        return Bbox.from_extents(ax.bbox.x0, y0, ax.bbox.x1, ax.bbox.y1)

    return _bbox


def _numeros_mono(ax, eixos: str = "xy") -> None:
    """Render numeric tick labels in IBM Plex Mono."""
    for eixo in eixos:
        ax.tick_params(axis=eixo, labelfontfamily=FONTE_NUMERO)


def _legenda(ax, n_series: int, mostrar: bool = True) -> None:
    """One-row legend just above the axes, left aligned (>= 2 series)."""
    if mostrar and n_series >= 2:
        ax.legend(
            loc="lower left",
            bbox_to_anchor=(0, 1),
            ncol=n_series,
            handlelength=1.6,
            columnspacing=1.4,
            borderaxespad=0.3,
            borderpad=0,
        )


# ---------------------------------------------------------------------------
# Distributions
# ---------------------------------------------------------------------------


def _kde_binned(valores: np.ndarray, grade: np.ndarray, suavizacao: float) -> np.ndarray:
    """Gaussian KDE via binning + convolution (fast for millions of rows)."""
    n = valores.size
    desvio = valores.std(ddof=1)
    iqr = np.subtract(*np.percentile(valores, [75, 25]))
    escala = min(desvio, iqr / 1.34) if iqr > 0 else desvio
    if escala <= 0 or n < 2:
        return np.zeros_like(grade)
    banda = 0.9 * escala * n ** (-0.2) * suavizacao  # Silverman's rule
    passo = grade[1] - grade[0]
    bordas = np.concatenate([grade - passo / 2, [grade[-1] + passo / 2]])
    contagem, _ = np.histogram(valores, bins=bordas)
    meia = int(np.ceil(4 * banda / passo))
    x = np.arange(-meia, meia + 1) * passo
    nucleo = np.exp(-0.5 * (x / banda) ** 2)
    nucleo /= nucleo.sum()
    dens = np.convolve(contagem, nucleo, mode="same")
    return dens / (n * passo)


def distribuicoes(
    df: pd.DataFrame,
    coluna_valor: str,
    coluna_grupo: str | None = None,
    *,
    tipo: str = "densidade",
    escala: str = "densidade",
    bins: int | Sequence[float] = 40,
    suavizacao: float = 1.0,
    intervalo: tuple[float, float] | None = None,
    ordem: Sequence | None = None,
    rotulos: Mapping | None = None,
    cores: Mapping | Sequence | None = None,
    sequencial: bool = False,
    destaque=None,
    mostrar_n: bool = False,
    preencher: bool = True,
    legenda: bool = True,
    titulo: str | None = None,
    subtitulo: str | None = None,
    rotulo_x: str | None = None,
    rotulo_y: str | None = None,
    nota: str | None = None,
    ax=None,
    figsize: tuple[float, float] = (8, 4.8),
):
    """Overlaid densities or histograms of `coluna_valor`, one per group.

    tipo: "densidade" (Gaussian KDE, Silverman bandwidth times `suavizacao`)
        or "histograma" (step outlines, shared bins).
    escala: for histograms, "densidade" (area 1 per group) or "contagem".
        Densities are always normalized to area 1 per group.
    intervalo: (min, max) of the x range; defaults to the data range.
    mostrar_n: append the group's n to its legend label.
    legenda: show the legend (>= 2 groups); False hides it.
    Rows with missing values are dropped. Returns (fig, ax).
    """
    if tipo not in {"densidade", "histograma"}:
        raise ValueError("tipo must be 'densidade' or 'histograma'")
    if escala not in {"densidade", "contagem"}:
        raise ValueError("escala must be 'densidade' or 'contagem'")

    fig, ax = _novo_ax(ax, figsize)
    dados = df[[coluna_valor] + ([coluna_grupo] if coluna_grupo else [])].dropna()

    if coluna_grupo:
        grupos = _ordem_grupos(dados[coluna_grupo], ordem)
    else:
        grupos = [None]
    paleta = (
        _cores_grupos(grupos, cores, sequencial, destaque)
        if coluna_grupo
        else {None: CORES["principal"]}
    )

    valores_todos = dados[coluna_valor].to_numpy(dtype=float)
    lo, hi = intervalo if intervalo else (valores_todos.min(), valores_todos.max())
    if isinstance(bins, int):
        bordas = np.linspace(lo, hi, bins + 1)
    else:
        bordas = np.asarray(bins, dtype=float)
    grade = np.linspace(lo, hi, 512)

    # Highlighted group drawn last so it sits on top.
    ordem_desenho = sorted(grupos, key=lambda g: g == destaque) if destaque else grupos

    for g in ordem_desenho:
        sub = dados if g is None else dados[dados[coluna_grupo] == g]
        v = sub[coluna_valor].to_numpy(dtype=float)
        if v.size == 0:
            continue
        cor = paleta[g]
        rotulo = None
        if g is not None:
            rotulo = _rotulo(g, rotulos)
            if mostrar_n:
                rotulo += f" (n = {formatar_numero(v.size)})"
        largura = 2.6 if (destaque is not None and g == destaque) else 2

        if tipo == "densidade":
            y = _kde_binned(v, grade, suavizacao)
            if preencher:
                ax.fill_between(grade, y, color=cor, alpha=0.12, linewidth=0)
            ax.plot(grade, y, color=cor, linewidth=largura, label=rotulo, linestyle=_estilo(g))
        else:
            contagem, _ = np.histogram(v, bins=bordas, density=(escala == "densidade"))
            if preencher:
                ax.stairs(contagem, bordas, fill=True, color=cor, alpha=0.12)
            ax.stairs(contagem, bordas, color=cor, linewidth=largura, label=rotulo, linestyle=_estilo(g))

    ax.set_xlim(lo, hi)
    ax.set_ylim(bottom=0)
    ax.xaxis.set_major_formatter(_formatador_eixo())
    ax.yaxis.set_major_formatter(_formatador_eixo())
    _numeros_mono(ax)
    _legenda(ax, len(grupos) if coluna_grupo else 1, legenda)
    _textos(ax, titulo, subtitulo, rotulo_x, rotulo_y, nota)
    return fig, ax


# ---------------------------------------------------------------------------
# Time series
# ---------------------------------------------------------------------------


def serie_temporal(
    df: pd.DataFrame,
    x: str,
    y: str,
    grupo: str | None = None,
    *,
    marcar_quebra: bool = False,
    quebra_entre: tuple[float, float] = QUEBRA_PADRAO,
    rotulo_quebra: str | None = None,
    conectar_quebra: bool = True,
    rotulo_direto: bool = True,
    marcadores: bool = True,
    ordem: Sequence | None = None,
    rotulos: Mapping | None = None,
    cores: Mapping | Sequence | None = None,
    sequencial: bool = False,
    destaque=None,
    casas_y: int | None = None,
    y_zero: bool = False,
    legenda: bool = True,
    titulo: str | None = None,
    subtitulo: str | None = None,
    rotulo_x: str | None = None,
    rotulo_y: str | None = None,
    nota: str | None = None,
    ax=None,
    figsize: tuple[float, float] = (8, 4.8),
):
    """Lines of `y` over `x` (years), one per group.

    marcar_quebra: draw a dashed vertical line halfway between the two years
        in `quebra_entre` (default 2023 and 2024). `rotulo_quebra` is the
        text written next to it (none by default).
    conectar_quebra: if False, lines are not drawn across the break.
    rotulo_direto: write the group label at the end of each line (applies
        to up to 4 groups).
    legenda: show the legend (>= 2 groups); False hides it, e.g. when the
        direct labels already identify the groups.
    destaque: one group drawn in ochre; the others turn neutral gray.
    Expects one row per (x, grupo); rows are sorted by x. Returns (fig, ax).
    """
    fig, ax = _novo_ax(ax, figsize)
    cols = [x, y] + ([grupo] if grupo else [])
    dados = df[cols].dropna(subset=[x, y]).sort_values(x)

    grupos = _ordem_grupos(dados[grupo], ordem) if grupo else [None]
    paleta = (
        _cores_grupos(grupos, cores, sequencial, destaque)
        if grupo
        else {None: CORES["principal"]}
    )
    if grupo:
        dup = dados.duplicated(subset=[x, grupo])
    else:
        dup = dados.duplicated(subset=[x])
    if dup.any():
        raise ValueError(f"more than one row per {x}" + (f" and {grupo}" if grupo else ""))

    meio_quebra = sum(quebra_entre) / 2
    ordem_desenho = sorted(grupos, key=lambda g: g == destaque) if destaque else grupos
    finais = []

    for g in ordem_desenho:
        sub = dados if g is None else dados[dados[grupo] == g]
        if sub.empty:
            continue
        cor = paleta[g]
        rotulo = None if g is None else _rotulo(g, rotulos)
        largura = 2.6 if (destaque is not None and g == destaque) else 2
        z = 3 if (destaque is not None and g == destaque) else 2

        if conectar_quebra or not marcar_quebra:
            partes = [sub]
        else:
            partes = [sub[sub[x] < meio_quebra], sub[sub[x] > meio_quebra]]
        for i, parte in enumerate(partes):
            if parte.empty:
                continue
            ax.plot(
                parte[x],
                parte[y],
                color=cor,
                linewidth=largura,
                marker="o" if marcadores else None,
                markersize=6,
                markeredgecolor=CORES["fundo"],
                markeredgewidth=1.5,
                linestyle=_estilo(g),
                label=rotulo if i == 0 else None,
                zorder=z,
            )
        ultimo = sub.iloc[-1]
        finais.append((ultimo[x], ultimo[y], rotulo))

    if marcar_quebra:
        ax.axvline(
            meio_quebra,
            color=CORES["texto_secundario"],
            linewidth=1,
            linestyle=(0, (4, 3)),
            zorder=1,
        )
        if rotulo_quebra:
            ax.annotate(
                rotulo_quebra,
                xy=(meio_quebra, 1),
                xycoords=ax.get_xaxis_transform(),
                xytext=(4, -2),
                textcoords="offset points",
                ha="left",
                va="top",
                fontsize=8,
                color=CORES["texto_secundario"],
            )

    # x axis: integer years only.
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _p: f"{int(v)}"))
    ax.yaxis.set_major_formatter(_formatador_eixo(casas_y))
    if y_zero:
        ax.set_ylim(bottom=0)
    ax.margins(x=0.04)

    if grupo and rotulo_direto and len(grupos) <= 4 and finais:
        _rotulos_finais(ax, finais)

    _numeros_mono(ax)
    _legenda(ax, len(grupos) if grupo else 1, legenda)
    _textos(ax, titulo, subtitulo, rotulo_x, rotulo_y, nota)
    return fig, ax


def _rotulos_finais(ax, finais: list) -> None:
    """Write group labels to the right of each line end, nudged apart."""
    fig = ax.figure
    fig.canvas.draw()
    y0, y1 = ax.get_ylim()
    altura_px = ax.get_window_extent().height
    minimo = (y1 - y0) * 14 / max(altura_px, 1)  # ~14 px between labels
    itens = sorted(finais, key=lambda t: t[1])
    posicoes = []
    for _x, yv, _r in itens:
        alvo = yv if not posicoes else max(yv, posicoes[-1] + minimo)
        posicoes.append(alvo)
    x_max = max(t[0] for t in itens)
    for (xv, _yv, rotulo), yp in zip(itens, posicoes):
        ax.annotate(
            rotulo,
            xy=(x_max, yp),
            xytext=(8, 0),
            textcoords="offset points",
            va="center",
            ha="left",
            fontsize=9,
            color=CORES["texto"],
            annotation_clip=False,
        )


# ---------------------------------------------------------------------------
# Curves (continuous x)
# ---------------------------------------------------------------------------


def _formatador_fracao(v, _pos=None) -> str:
    """Real values on a log axis: 1/4, 1/2, 1, 2, 4, 8 (no 2^n)."""
    if v <= 0:
        return ""
    if v < 1:
        inverso = 1 / v
        if math.isclose(inverso, round(inverso), rel_tol=1e-9):
            return f"1/{formatar_numero(round(inverso))}"
    elif math.isclose(v, round(v), rel_tol=1e-9):
        return formatar_numero(round(v))
    casas = max(2, -math.floor(math.log10(v) + 1e-9) + 1)
    return formatar_numero(v, casas).rstrip("0").rstrip(",")


def curva(
    df: pd.DataFrame,
    x: str,
    y: str,
    grupo: str | None = None,
    *,
    erro: str | None = None,
    estilo_erro: str = "barras",
    escala_x: str = "linear",
    base_log: float = 2,
    rotulos_x: Sequence[float] | None = None,
    marcadores: bool = True,
    ordem: Sequence | None = None,
    rotulos: Mapping | None = None,
    cores: Mapping | Sequence | None = None,
    sequencial: bool = False,
    destaque=None,
    rotulo_direto: bool = True,
    legenda: bool = False,
    titulo: str | None = None,
    subtitulo: str | None = None,
    rotulo_x: str | None = None,
    rotulo_y: str | None = None,
    nota: str | None = None,
    ax=None,
    figsize: tuple[float, float] | None = None,
):
    """Lines of `y` over a continuous numeric `x`, one per group.

    erro: column with the half-width of the error interval around `y`
        (e.g. 2 standard errors), already computed by the caller.
    estilo_erro: "barras" (one thin vertical bar with caps per point) or "faixa"
        (shaded band along the line).
    escala_x: "linear" or "log". With "log" the axis uses base `base_log`
        and the ticks show real values: 1/4, 1/2, 1, 2, 4 for base 2 (base
        10 keeps plain decimals: 0,1, 1, 10). All x values must be > 0.
    rotulos_x: x values that get a tick and a label (any scale); by
        default the ticks are chosen automatically (powers of `base_log`
        on a log axis).
    rotulo_direto: write the group label at the end of each line (applies
        to up to 4 groups).
    legenda: show the legend (>= 2 groups); its samples use each line's
        color, line style and marker.
    destaque: one group drawn in ochre; the others turn neutral gray.
    Expects one row per (x, grupo); rows are sorted by x. Returns (fig, ax).
    """
    if escala_x not in {"linear", "log"}:
        raise ValueError("escala_x must be 'linear' or 'log'")
    if estilo_erro not in {"barras", "faixa"}:
        raise ValueError("estilo_erro must be 'barras' or 'faixa'")
    if escala_x == "log" and base_log <= 1:
        raise ValueError("base_log must be > 1")

    cols = [x, y] + ([grupo] if grupo else []) + ([erro] if erro else [])
    dados = df[cols].dropna(subset=[x, y]).sort_values(x)
    if not pd.api.types.is_numeric_dtype(dados[x]):
        raise ValueError(f"{x} must be numeric (curva draws a continuous x axis)")
    if escala_x == "log" and (dados[x] <= 0).any():
        raise ValueError(f"escala_x='log' needs {x} > 0")
    if erro and (dados[erro] < 0).any():
        raise ValueError(f"{erro} is a half-width and must be >= 0")
    dup = dados.duplicated(subset=[x, grupo] if grupo else [x])
    if dup.any():
        raise ValueError(f"more than one row per {x}" + (f" and {grupo}" if grupo else ""))

    fig, ax = _novo_ax(ax, figsize or (8, 4.8))
    if escala_x == "log":
        ax.set_xscale("log", base=base_log)

    grupos = _ordem_grupos(dados[grupo], ordem) if grupo else [None]
    paleta = (
        _cores_grupos(grupos, cores, sequencial, destaque)
        if grupo
        else {None: CORES["principal"]}
    )
    ordem_desenho = sorted(grupos, key=lambda g: g == destaque) if destaque else grupos
    finais = []

    # Layers shared by all groups: bands < lines < markers < error bars.
    # Error bars go on top: short bars (about one marker wide) would
    # otherwise be hidden by the marker and split by its background-colored
    # edge, and other groups' lines would cut them, so they read as dashes.
    # The highlighted group gets a small offset inside each layer.
    z_faixa, z_linha, z_marcador, z_barra = 1.5, 2, 2.5, 3

    for g in ordem_desenho:
        sub = dados if g is None else dados[dados[grupo] == g]
        if sub.empty:
            continue
        cor = paleta[g]
        rotulo = None if g is None else _rotulo(g, rotulos)
        em_destaque = destaque is not None and g == destaque
        largura = 2.6 if em_destaque else 2
        dz = 0.1 if em_destaque else 0
        xs = sub[x].to_numpy(dtype=float)
        ys = sub[y].to_numpy(dtype=float)

        if erro:
            meia = sub[erro].to_numpy(dtype=float)
            if estilo_erro == "faixa":
                ax.fill_between(
                    xs, ys - meia, ys + meia, color=cor, alpha=0.15, linewidth=0,
                    zorder=z_faixa + dz,
                )
            else:
                ax.errorbar(
                    xs, ys, yerr=meia, fmt="none", ecolor=cor,
                    elinewidth=1.2, capsize=3, capthick=1.2, zorder=z_barra + dz,
                )

        estilo_marcador = dict(
            marker="o" if marcadores else None,
            markersize=6,
            markeredgecolor=CORES["fundo"],
            markeredgewidth=1.5,
        )
        ax.plot(
            xs, ys, color=cor, linewidth=largura, linestyle=_estilo(g),
            zorder=z_linha + dz,
        )
        if marcadores:
            ax.plot(xs, ys, color=cor, linestyle="none", zorder=z_marcador + dz, **estilo_marcador)
        # Legend proxy: one sample with this group's line and marker.
        ax.plot(
            [], [], color=cor, linewidth=largura, linestyle=_estilo(g), label=rotulo,
            **estilo_marcador,
        )
        finais.append((xs[-1], ys[-1], rotulo))

    if escala_x == "log":
        if rotulos_x is not None:
            ax.xaxis.set_major_locator(FixedLocator(list(rotulos_x)))
        else:
            ax.xaxis.set_major_locator(LogLocator(base=base_log))
        formatador = _formatador_log if base_log == 10 else _formatador_fracao
        ax.xaxis.set_major_formatter(FuncFormatter(formatador))
        ax.xaxis.set_minor_locator(NullLocator())
        ax.xaxis.set_minor_formatter(NullFormatter())
    else:
        if rotulos_x is not None:
            ax.xaxis.set_major_locator(FixedLocator(list(rotulos_x)))
        ax.xaxis.set_major_formatter(_formatador_eixo())
    ax.yaxis.set_major_formatter(_formatador_eixo())
    ax.margins(x=0.04)

    if grupo and rotulo_direto and len(grupos) <= 4 and finais:
        _rotulos_finais(ax, finais)

    _numeros_mono(ax)
    _legenda(ax, len(grupos) if grupo else 1, legenda)
    _textos(ax, titulo, subtitulo, rotulo_x, rotulo_y, nota)
    return fig, ax


# ---------------------------------------------------------------------------
# Bars with n
# ---------------------------------------------------------------------------


def barras_com_n(
    df: pd.DataFrame,
    coluna_categoria: str,
    coluna_valor: str,
    coluna_n: str,
    coluna_grupo: str | None = None,
    *,
    horizontal: bool = False,
    mostrar_valor: bool = True,
    casas_valor: int = 1,
    sufixo_valor: str = "",
    prefixo_n: str | None = None,
    ordem: Sequence | None = None,
    ordem_grupos: Sequence | None = None,
    rotulos: Mapping | None = None,
    rotulos_grupos: Mapping | None = None,
    cores: Mapping | Sequence | None = None,
    sequencial: bool = False,
    destaque=None,
    legenda: bool = True,
    titulo: str | None = None,
    subtitulo: str | None = None,
    rotulo_x: str | None = None,
    rotulo_y: str | None = None,
    nota: str | None = None,
    ax=None,
    figsize: tuple[float, float] = (8, 4.8),
):
    """Bars of `coluna_valor` per category, each labeled with its n.

    Expects pre-aggregated data: one row per category (or per category and
    group), with the value in `coluna_valor` and the count in `coluna_n`.

    Without `coluna_grupo`: one series. Bars use the main color, or the
        sequential ramp across categories with sequencial=True (ordered
        bands), or ochre for the `destaque` category.
    Categories in FORA_DA_SEQUENCIA (e.g. "nao_sei") always go last, in
        gray, separated from the ordered levels by an extra gap.
    With `coluna_grupo`: grouped bars, one color per group (networks get
        CORES_REDE); `destaque` then names a group. legenda=False hides
        the group legend.
    Each bar gets its value (optional) and its n at the bar end; values
    use IBM Plex Mono and pt-BR separators. prefixo_n defaults to "n = ",
    or the compact "n=" for vertical bars with 3+ groups, where labels are
    narrow; with many groups or long n values prefer horizontal=True.
    Returns (fig, ax).
    """
    fig, ax = _novo_ax(ax, figsize)
    cols = [coluna_categoria, coluna_valor, coluna_n] + ([coluna_grupo] if coluna_grupo else [])
    dados = df[cols].dropna(subset=[coluna_categoria, coluna_valor])

    categorias = _ordem_grupos(dados[coluna_categoria], ordem)
    if ordem is None and not isinstance(dados[coluna_categoria].dtype, pd.CategoricalDtype):
        # keep input order
        categorias = _fora_para_o_fim(pd.unique(dados[coluna_categoria]))
    pos = np.arange(len(categorias), dtype=float)
    pos += np.array([_ESPACO_FORA if _fora(c) else 0.0 for c in categorias])

    if coluna_grupo:
        grupos = _ordem_grupos(dados[coluna_grupo], ordem_grupos)
        paleta = _cores_grupos(grupos, cores, sequencial, destaque)
    else:
        grupos = [None]
        if destaque is not None:
            paleta_cat = {
                c: (DESTAQUE if c == destaque else CORES["principal"]) for c in categorias
            }
        elif sequencial or cores is not None:
            paleta_cat = _cores_grupos(categorias, cores, sequencial)
        else:
            paleta_cat = {c: CORES["principal"] for c in categorias}
        paleta_cat.update({c: CORES["nao_sei"] for c in categorias if _fora(c)})

    k = len(grupos)
    if prefixo_n is None:
        prefixo_n = "n=" if (k >= 3 and not horizontal) else "n = "
    largura_total = 0.78
    largura = largura_total / k
    texto_cor = CORES["texto"]
    texto_sec = CORES["texto_secundario"]

    vmax = float(dados[coluna_valor].abs().max()) if len(dados) else 1.0

    for j, g in enumerate(grupos):
        sub = dados if g is None else dados[dados[coluna_grupo] == g]
        sub = sub.set_index(coluna_categoria).reindex(categorias)
        valores = sub[coluna_valor].to_numpy(dtype=float)
        ns = sub[coluna_n].to_numpy(dtype=float)
        desloc = (j - (k - 1) / 2) * largura
        if g is None:
            cor = [paleta_cat[c] for c in categorias]
            rotulo = None
        else:
            cor = paleta[g]
            rotulo = _rotulo(g, rotulos_grupos)

        kwargs = dict(
            color=cor,
            edgecolor=CORES["fundo"],
            linewidth=1.5,  # surface gap between adjacent bars
            label=rotulo,
            zorder=2,
        )
        if horizontal:
            barras = ax.barh(pos + desloc, valores, height=largura, **kwargs)
        else:
            barras = ax.bar(pos + desloc, valores, width=largura, **kwargs)

        for barra, v, n in zip(barras, valores, ns):
            if np.isnan(v):
                continue
            linhas = []
            if mostrar_valor:
                linhas.append((formatar_numero(v, casas_valor) + sufixo_valor, texto_cor))
            if not np.isnan(n):
                linhas.append((prefixo_n + formatar_numero(n), texto_sec))
            _anotar_barra(ax, barra, v, linhas, horizontal, k)

    rot_cat = [_rotulo(c, rotulos) for c in categorias]
    if horizontal:
        ax.set_yticks(pos, rot_cat)
        ax.invert_yaxis()
        ax.grid(axis="y", visible=False)
        ax.grid(axis="x", visible=True)
        ax.xaxis.set_major_formatter(_formatador_eixo())
        ax.set_xlim(0, vmax * 1.22)
        _numeros_mono(ax, "x")
        ax.tick_params(axis="y", length=0)
    else:
        ax.set_xticks(pos, rot_cat)
        ax.yaxis.set_major_formatter(_formatador_eixo())
        ax.set_ylim(0, vmax * (1.22 if mostrar_valor else 1.12))
        _numeros_mono(ax, "y")
        ax.tick_params(axis="x", length=0)

    _legenda(ax, k if coluna_grupo else 1, legenda)
    _textos(ax, titulo, subtitulo, rotulo_x, rotulo_y, nota)
    return fig, ax


def _anotar_barra(ax, barra, valor, linhas, horizontal: bool, k: int) -> None:
    """Stack the value and n labels just past the bar end."""
    tamanho = 7.5 if (k > 2 and not horizontal) else 9
    if horizontal:
        x = barra.get_x() + barra.get_width()
        y = barra.get_y() + barra.get_height() / 2
        # Two colors on one line: draw value, then n offset by its width.
        deslocamento = 4
        for t, cor in linhas:
            ann = ax.annotate(
                t,
                xy=(x, y),
                xytext=(deslocamento, 0),
                textcoords="offset points",
                ha="left",
                va="center",
                fontsize=tamanho,
                fontfamily=FONTE_NUMERO,
                color=cor,
            )
            ax.figure.canvas.draw()
            deslocamento += ann.get_window_extent().width * 72 / ax.figure.dpi + 6
    else:
        x = barra.get_x() + barra.get_width() / 2
        y = barra.get_height()
        desloc = 3
        for t, cor in reversed(linhas):
            ax.annotate(
                t,
                xy=(x, y),
                xytext=(0, desloc),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=tamanho,
                fontfamily=FONTE_NUMERO,
                color=cor,
            )
            desloc += tamanho + 2


# ---------------------------------------------------------------------------
# Horizontal charts: points with intervals, bars
# ---------------------------------------------------------------------------


def _formatar_ptbr(formato: str, valor: float) -> str:
    """Apply a str.format pattern, then switch to pt-BR separators."""
    texto = formato.format(valor)
    return texto.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def _como_conjunto(valor) -> set:
    """None -> empty set; a scalar -> {scalar}; a list/tuple/set -> set."""
    if valor is None:
        return set()
    if isinstance(valor, (list, tuple, set, frozenset, np.ndarray, pd.Index, pd.Series)):
        return set(valor)
    return {valor}


def _ordem_categorias(serie: pd.Series, ordem: Sequence | None) -> list:
    """Given order, else categorical order, else input order; FORA_DA_SEQUENCIA last."""
    if ordem is not None or isinstance(serie.dtype, pd.CategoricalDtype):
        return _ordem_grupos(serie, ordem)
    return _fora_para_o_fim(pd.unique(serie.dropna()))


def _posicoes(categorias: Sequence) -> np.ndarray:
    """One slot per category, with an extra gap before FORA_DA_SEQUENCIA."""
    pos = np.arange(len(categorias), dtype=float)
    return pos + np.array([_ESPACO_FORA if _fora(c) else 0.0 for c in categorias])


def _cores_por_categoria(categorias: Sequence, cores, destaque) -> dict:
    """Single-series colors: ochre for `destaque`, main color otherwise."""
    marcadas = _como_conjunto(destaque)
    if marcadas:
        paleta = {c: (DESTAQUE if c in marcadas else CORES["principal"]) for c in categorias}
    elif cores is not None:
        paleta = _cores_grupos(categorias, cores, False)
    else:
        paleta = {c: CORES["principal"] for c in categorias}
    paleta.update({c: CORES["nao_sei"] for c in categorias if _fora(c)})
    return paleta


def _cores_series(grupos: Sequence, cores, sequencial: bool, destaque) -> dict:
    """Group colors; `destaque` (one or more groups) in ochre, the rest neutral."""
    marcados = _como_conjunto(destaque)
    if marcados:
        return {g: (DESTAQUE if g in marcados else CORES["neutro"]) for g in grupos}
    return _cores_grupos(grupos, cores, sequencial)


def _texto_sobre(cor) -> str:
    """Text color (fundo or texto) with the higher contrast on `cor`."""
    def _lum(c) -> float:
        canais = [
            v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
            for v in mpl.colors.to_rgb(c)
        ]
        return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2]

    lc = _lum(cor)
    contraste = {
        alvo: (max(lc, _lum(alvo)) + 0.05) / (min(lc, _lum(alvo)) + 0.05)
        for alvo in (CORES["fundo"], CORES["texto"])
    }
    return max(contraste, key=contraste.get)


def _altura_horizontal(n_categorias: int, k: int) -> float:
    """Default figure height (inches) for one row per category, k series each."""
    por_categoria = 0.42 if k == 1 else 0.16 + 0.2 * k
    return max(3.0, 1.6 + n_categorias * por_categoria)


def _caber_rotulos(ax, anotacoes: list, folga_px: float = 6) -> None:
    """Widen the x limits so annotations placed past a point stay inside the axes.

    Each annotation is anchored at a data x and offset in points; labels with
    ha="left" grow the right limit, ha="right" the left limit. The pixel width
    of a label does not change with the limits, so the needed limit is solved
    directly (two passes, since both limits share the axes width).
    """
    if not anotacoes:
        return
    fig = ax.figure
    for _ in range(2):
        fig.canvas.draw()
        x0, x1 = ax.get_xlim()
        largura_ax = ax.bbox.width
        novo0, novo1 = x0, x1
        for ann in anotacoes:
            if not ann.get_visible():
                continue
            ancora = ann.xy[0]
            px = (
                abs(ann.xyann[0]) * fig.dpi / 72
                + ann.get_window_extent().width
                + folga_px
            )
            fracao = px / largura_ax
            if fracao >= 0.9:
                continue
            if ann.get_horizontalalignment() == "left":
                novo1 = max(novo1, (ancora - fracao * x0) / (1 - fracao))
            else:
                novo0 = min(novo0, (ancora - fracao * x1) / (1 - fracao))
        ax.set_xlim(novo0, novo1)


def _eixo_categorias_y(ax, pos: np.ndarray, rotulos_cat: list) -> None:
    """Categories on y (first on top), numeric grid on x only."""
    ax.set_yticks(pos, rotulos_cat)
    ax.set_ylim(pos.max() + 0.5, pos.min() - 0.5)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", visible=True)
    ax.tick_params(axis="y", length=0)
    ax.xaxis.set_major_formatter(_formatador_eixo())
    _numeros_mono(ax, "x")


def pontos_intervalo(
    df: pd.DataFrame,
    categoria: str,
    valor: str,
    inf: str,
    sup: str,
    grupo: str | None = None,
    *,
    ordem: Sequence | None = None,
    ordem_grupo: Sequence | None = None,
    rotulos: Mapping | None = None,
    rotulos_grupo: Mapping | None = None,
    cores: Mapping | Sequence | None = None,
    sequencial: bool = False,
    destaque=None,
    linha_ref: float | None = None,
    rotulo_valor: bool = False,
    casas: int = 0,
    legenda: bool = True,
    titulo: str | None = None,
    subtitulo: str | None = None,
    rotulo_x: str | None = None,
    rotulo_y: str | None = None,
    nota: str | None = None,
    ax=None,
    figsize: tuple[float, float] | None = None,
):
    """Horizontal dot plot with intervals (e.g. coefficients with their CI).

    One row per category on y (first on top), `valor` on x as a dot, and
    [`inf`, `sup`] as a thin segment behind it. Expects one row per
    category (or per category and group), with inf <= valor <= sup.

    ordem: category order; by default the input order (categorical dtype:
        its categories). FORA_DA_SEQUENCIA categories go last, apart.
    grupo: several series per category, shifted vertically (dodge) so
        they do not overlap, one color each. ordem_grupo sets the order of
        the shift (first group on top) and of the legend. sequencial=True
        takes the group colors from the sequential ramp (ordered groups,
        e.g. model steps).
    destaque: without `grupo`, category(ies) in ochre, the others in the
        main color; with `grupo`, group(s) in ochre, the others neutral.
    linha_ref: x of a discreet vertical reference line (e.g. 0).
    rotulo_valor: write each value, with `casas` decimals and pt-BR
        separators, to the right of its interval.
    legenda: show the legend (>= 2 groups); samples show the segment and dot.
    Returns (fig, ax).
    """
    cols = [categoria, valor, inf, sup] + ([grupo] if grupo else [])
    dados = df[cols].dropna(subset=[categoria, valor])
    if ((dados[inf] > dados[valor]) | (dados[sup] < dados[valor])).any():
        raise ValueError(f"expected {inf} <= {valor} <= {sup} in every row")
    chave = [categoria, grupo] if grupo else [categoria]
    if dados.duplicated(subset=chave).any():
        raise ValueError(f"more than one row per {' and '.join(chave)}")

    categorias = _ordem_categorias(dados[categoria], ordem)
    grupos = _ordem_grupos(dados[grupo], ordem_grupo) if grupo else [None]
    k = len(grupos)
    fig, ax = _novo_ax(ax, figsize or (8, _altura_horizontal(len(categorias), k)))

    if grupo:
        paleta = _cores_series(grupos, cores, sequencial, destaque)
    else:
        paleta_cat = _cores_por_categoria(categorias, cores, destaque)
    pos = _posicoes(categorias)
    passo = 0.64 / k if k > 1 else 0.0
    estilo_marcador = dict(markersize=6.5, markeredgecolor=CORES["fundo"], markeredgewidth=1.2)
    marcados = _como_conjunto(destaque)
    anotacoes = []

    for j, g in enumerate(grupos):
        sub = dados if g is None else dados[dados[grupo] == g]
        sub = sub.set_index(categoria).reindex(categorias)
        xs = sub[valor].to_numpy(dtype=float)
        lo = sub[inf].to_numpy(dtype=float)
        hi = sub[sup].to_numpy(dtype=float)
        ys = pos + (j - (k - 1) / 2) * passo
        cor = [paleta_cat[c] for c in categorias] if g is None else paleta[g]
        z = 3.1 if (g is not None and g in marcados) else 3

        tem = ~np.isnan(xs)
        cor_pts = np.array(cor, dtype=object)[tem].tolist() if g is None else cor
        com_intervalo = tem & ~np.isnan(lo) & ~np.isnan(hi)
        cor_seg = np.array(cor, dtype=object)[com_intervalo].tolist() if g is None else cor
        ax.hlines(ys[com_intervalo], lo[com_intervalo], hi[com_intervalo],
                  colors=cor_seg, linewidth=1.4, zorder=z - 1)
        ax.scatter(
            xs[tem], ys[tem], s=estilo_marcador["markersize"] ** 2, c=cor_pts,
            edgecolors=CORES["fundo"], linewidths=1.2, zorder=z,
        )
        if g is not None:
            # Legend proxy: the segment with the dot, as drawn.
            ax.plot([], [], color=cor, linewidth=1.4, marker="o",
                    label=_rotulo(g, rotulos_grupo), **estilo_marcador)

        if rotulo_valor:
            for v, h, y in zip(xs, hi, ys):
                if np.isnan(v):
                    continue
                anotacoes.append(ax.annotate(
                    formatar_numero(v, casas),
                    xy=(v if np.isnan(h) else h, y),
                    xytext=(5, 0),
                    textcoords="offset points",
                    ha="left",
                    va="center",
                    fontsize=8.5,
                    fontfamily=FONTE_NUMERO,
                    color=CORES["texto_secundario"],
                    annotation_clip=False,
                ))

    if linha_ref is not None:
        ax.axvline(linha_ref, color=CORES["eixo"], linewidth=1.2, zorder=1)

    _eixo_categorias_y(ax, pos, [_rotulo(c, rotulos) for c in categorias])
    _caber_rotulos(ax, anotacoes)
    _legenda(ax, k if grupo else 1, legenda)
    _textos(ax, titulo, subtitulo, rotulo_x, rotulo_y, nota)
    return fig, ax


def barras_horizontais(
    df: pd.DataFrame,
    categoria: str,
    valor: str,
    grupo: str | None = None,
    *,
    inf: str | None = None,
    sup: str | None = None,
    empilhado: bool = False,
    ordenar: bool = True,
    ordem: Sequence | None = None,
    ordem_grupo: Sequence | None = None,
    rotulos: Mapping | None = None,
    rotulos_grupo: Mapping | None = None,
    cores: Mapping | Sequence | None = None,
    sequencial: bool = False,
    destaque=None,
    rotulo_valor: bool = True,
    rotulo_total: bool = False,
    formato: str = "{:.0f}",
    sufixo: str = "",
    legenda: bool = True,
    titulo: str | None = None,
    subtitulo: str | None = None,
    rotulo_x: str | None = None,
    nota: str | None = None,
    ax=None,
    figsize: tuple[float, float] | None = None,
):
    """Horizontal bars of `valor`, one per category (first on top).

    Expects pre-aggregated data: one row per category (or per category
    and group).

    ordenar: sort categories by value, largest on top (stacked: by the
        total; grouped: by the first group's value). Ignored when `ordem`
        is given. With ordenar=False and no `ordem`, the input order is kept
        (categorical dtype: its categories). FORA_DA_SEQUENCIA categories
        always go last, in gray, apart.
    inf / sup: columns with the minimum and maximum (e.g. range across
        years), drawn as a thin line with caps over the bar. Not available
        with empilhado=True.
    grupo: grouped bars, one color per group (networks get CORES_REDE);
        with empilhado=True, stacked bars (e.g. composition of a total),
        with the value written inside each segment when it fits.
        ordem_grupo sets the order of the groups (grouped: first group on
        top; stacked: first segment on the left) and of the legend.
        sequencial=True takes the group colors from the sequential ramp
        (ordered groups); more than 3 unordered groups need `cores`.
    rotulos / rotulos_grupo: display labels for categories / groups.
    destaque: without `grupo`, category(ies) in ochre, the others in the
        main color; with `grupo`, group(s) in ochre, the others neutral.
    rotulo_valor: write the value at the bar end (stacked: inside the
        segments) using `formato` (str.format pattern) and `sufixo`, with
        pt-BR separators.
    rotulo_total: stacked bars only; write the bar total at its end, with
        the same `formato` and `sufixo`.
    legenda: show the legend (>= 2 groups).
    Returns (fig, ax).
    """
    if (inf is None) != (sup is None):
        raise ValueError("pass both inf and sup, or neither")
    if empilhado and grupo is None:
        raise ValueError("empilhado=True needs grupo")
    if empilhado and inf is not None:
        raise ValueError("inf/sup are not drawn on stacked bars")
    if rotulo_total and not empilhado:
        raise ValueError("rotulo_total applies to stacked bars (empilhado=True)")

    cols = [categoria, valor] + ([grupo] if grupo else []) + ([inf, sup] if inf else [])
    dados = df[cols].dropna(subset=[categoria, valor])
    chave = [categoria, grupo] if grupo else [categoria]
    if dados.duplicated(subset=chave).any():
        raise ValueError(f"more than one row per {' and '.join(chave)}")
    if empilhado and (dados[valor] < 0).any():
        raise ValueError("stacked bars need non-negative values")
    if inf and ((dados[inf] > dados[valor]) | (dados[sup] < dados[valor])).any():
        raise ValueError(f"expected {inf} <= {valor} <= {sup} in every row")

    grupos = _ordem_grupos(dados[grupo], ordem_grupo) if grupo else [None]
    k = len(grupos)

    if ordem is not None or not ordenar:
        categorias = _ordem_categorias(dados[categoria], ordem)
    else:
        if empilhado:
            chave_ordem = dados.groupby(categoria, sort=False)[valor].sum()
        elif grupo:
            primeiro = dados[dados[grupo] == grupos[0]].set_index(categoria)[valor]
            chave_ordem = primeiro.reindex(pd.unique(dados[categoria]))
        else:
            chave_ordem = dados.set_index(categoria)[valor]
        chave_ordem = chave_ordem.sort_values(ascending=False, na_position="last", kind="stable")
        categorias = _fora_para_o_fim(chave_ordem.index)

    if grupo:
        livre = cores is None and not sequencial and not _como_conjunto(destaque)
        if not empilhado and livre:
            niveis = [g for g in grupos if not _fora(g) and g not in CORES_REDE]
            if len(niveis) > len(CATEGORICA):
                raise ValueError(
                    f"{len(niveis)} groups but only {len(CATEGORICA)} categorical "
                    "colors are validated; pass `cores`, use sequencial=True for "
                    "ordered groups, or reduce the number of groups."
                )
        if empilhado and livre and k > len(CATEGORICA):
            raise ValueError(
                f"{k} stacked groups but only {len(CATEGORICA)} categorical colors "
                "are validated; pass `cores`, or sequencial=True for ordered "
                "parts."
            )
        paleta = _cores_series(grupos, cores, sequencial, destaque)
    else:
        paleta_cat = _cores_por_categoria(categorias, cores, destaque)

    fig, ax = _novo_ax(
        ax,
        figsize or (8, _altura_horizontal(len(categorias), 1 if empilhado else k)),
    )
    pos = _posicoes(categorias)
    if grupo and not empilhado:
        altura = 0.78 / k
    else:
        altura = 0.66
    texto_cor = CORES["texto"]
    anotacoes = []  # labels past the bar end
    internos = []  # (annotation, bar) for stacked segments
    extremos = [0.0]
    esquerda = np.zeros(len(categorias))

    for j, g in enumerate(grupos):
        sub = dados if g is None else dados[dados[grupo] == g]
        sub = sub.set_index(categoria).reindex(categorias)
        valores = sub[valor].to_numpy(dtype=float)
        if g is None:
            cor = [paleta_cat[c] for c in categorias]
            rotulo = None
        else:
            cor = paleta[g]
            rotulo = _rotulo(g, rotulos_grupo)
        kwargs = dict(
            color=cor,
            edgecolor=CORES["fundo"],
            linewidth=1.5,  # surface gap between adjacent bars and segments
            label=rotulo,
            zorder=2,
        )

        if empilhado:
            larguras = np.nan_to_num(valores)
            barras = ax.barh(pos, larguras, height=altura, left=esquerda, **kwargs)
            if rotulo_valor:
                for barra, v in zip(barras, valores):
                    if np.isnan(v) or v == 0:
                        continue
                    ann = ax.annotate(
                        _formatar_ptbr(formato, v) + sufixo,
                        xy=(barra.get_x() + barra.get_width() / 2,
                            barra.get_y() + barra.get_height() / 2),
                        ha="center",
                        va="center",
                        fontsize=8.5,
                        fontfamily=FONTE_NUMERO,
                        color=_texto_sobre(cor),
                        zorder=4,
                    )
                    internos.append((ann, barra))
            esquerda = esquerda + larguras
            extremos.append(float(esquerda.max()))
            continue

        ys = pos + (j - (k - 1) / 2) * altura
        barras = ax.barh(ys, valores, height=altura, **kwargs)
        extremos += [float(np.nanmin(valores)), float(np.nanmax(valores))]

        if inf:
            lo = sub[inf].to_numpy(dtype=float)
            hi = sub[sup].to_numpy(dtype=float)
            ok = ~np.isnan(valores) & ~np.isnan(lo) & ~np.isnan(hi)
            if ok.any():
                ax.errorbar(
                    valores[ok], ys[ok],
                    xerr=[valores[ok] - lo[ok], hi[ok] - valores[ok]],
                    fmt="none", ecolor=texto_cor, elinewidth=1.1,
                    capsize=3, capthick=1.1, zorder=3,
                )
                extremos += [float(lo[ok].min()), float(hi[ok].max())]
        else:
            lo = hi = np.full(len(categorias), np.nan)

        if rotulo_valor:
            for v, a, b, y in zip(valores, lo, hi, ys):
                if np.isnan(v):
                    continue
                positivo = v >= 0
                ponta = np.nanmax([v, b]) if positivo else np.nanmin([v, a])
                anotacoes.append(ax.annotate(
                    _formatar_ptbr(formato, v) + sufixo,
                    xy=(ponta, y),
                    xytext=(4 if positivo else -4, 0),
                    textcoords="offset points",
                    ha="left" if positivo else "right",
                    va="center",
                    fontsize=9 if k <= 2 else 8,
                    fontfamily=FONTE_NUMERO,
                    color=texto_cor,
                    annotation_clip=False,
                ))

    if empilhado and rotulo_total:
        com_dados = set(dados[categoria])
        for c, total, y in zip(categorias, esquerda, pos):
            if c not in com_dados:
                continue
            anotacoes.append(ax.annotate(
                _formatar_ptbr(formato, total) + sufixo,
                xy=(total, y),
                xytext=(4, 0),
                textcoords="offset points",
                ha="left",
                va="center",
                fontsize=9,
                fontfamily=FONTE_NUMERO,
                color=texto_cor,
                annotation_clip=False,
            ))

    _eixo_categorias_y(ax, pos, [_rotulo(c, rotulos) for c in categorias])
    menor, maior = min(extremos), max(extremos)
    amplitude = (maior - menor) or 1.0
    ax.set_xlim(
        menor - (0.02 * amplitude if menor < 0 else 0),
        maior + (0.02 * amplitude if maior > 0 else 0),
    )
    _caber_rotulos(ax, anotacoes)

    if internos:
        # Keep a segment label only where it fits inside its segment.
        fig.canvas.draw()
        for ann, barra in internos:
            caixa = ann.get_window_extent()
            segmento = barra.get_window_extent()
            if caixa.width + 6 > segmento.width or caixa.height + 2 > segmento.height:
                ann.set_visible(False)

    _legenda(ax, k if grupo else 1, legenda)
    _textos(ax, titulo, subtitulo, rotulo_x, None, nota)
    return fig, ax


# ---------------------------------------------------------------------------
# Municipality maps
# ---------------------------------------------------------------------------


@functools.lru_cache(maxsize=4)
def _ler_malha(caminho: str) -> tuple[dict[int, list[np.ndarray]], dict[int, str]]:
    """Read a GeoJSON mesh into {code: [rings]} and {code: name}.

    Expects the properties written by scripts/geo_mg.py (codigo_municipio,
    nome_municipio) and Polygon/MultiPolygon geometries in lon/lat.
    """
    with open(caminho, encoding="utf-8") as f:
        dados = json.load(f)
    aneis: dict[int, list[np.ndarray]] = {}
    nomes: dict[int, str] = {}
    for feat in dados["features"]:
        props, geom = feat["properties"], feat["geometry"]
        codigo = int(props["codigo_municipio"])
        poligonos = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
        aneis[codigo] = [np.asarray(anel, dtype=float) for pol in poligonos for anel in pol]
        nomes[codigo] = props.get("nome_municipio", "")
    return aneis, nomes


def carregar_malha(caminho: str | Path | None = None) -> pd.DataFrame:
    """Municipalities in the mesh: codigo_municipio, nome_municipio."""
    caminho = Path(caminho) if caminho else MALHA_MG
    if not caminho.exists():
        raise FileNotFoundError(
            f"{caminho} not found; run scripts/geo_mg.py (see docs/fontes.md)"
        )
    _aneis, nomes = _ler_malha(str(caminho.resolve()))
    return pd.DataFrame(
        {"codigo_municipio": list(nomes), "nome_municipio": list(nomes.values())}
    )


def _path_municipio(aneis: list[np.ndarray]) -> mpl.path.Path:
    """One compound path per municipality (all parts and holes)."""
    return mpl.path.Path.make_compound_path(
        *(mpl.path.Path(a, closed=True) for a in aneis)
    )


def mapa_municipios(
    df: pd.DataFrame,
    coluna_valor: str,
    coluna_codigo: str = "codigo_municipio",
    *,
    coluna_n: str | None = None,
    n_minimo: float | None = None,
    destaque: int | str | None = None,
    faixas: Sequence[float] | None = None,
    vmin: float | None = None,
    vmax: float | None = None,
    casas_legenda: int | None = None,
    sufixo_legenda: str = "",
    rotulo_barra: str | None = None,
    rotulo_sem_dados: str | None = None,
    legenda: bool = True,
    malha: str | Path | None = None,
    titulo: str | None = None,
    subtitulo: str | None = None,
    nota: str | None = None,
    ax=None,
    figsize: tuple[float, float] = (7, 6.4),
):
    """Choropleth of `coluna_valor` over the MG municipalities.

    Data are joined to the mesh by the 7-digit IBGE code in `coluna_codigo`
    (int or str). Expects one row per municipality; duplicated codes raise.
    Codes absent from the mesh raise, so a wrong code format (e.g. 6 digits)
    is not silently drawn as missing.

    Colors: the sequential hue with a map ramp whose light end is close to
    the background (_cores_mapa), light (low) to dark (high).
        faixas=None: continuous scale from vmin to vmax (each defaults to
        the data's min/max). Pass the same vmin/vmax to every map of a
        panel so they share one color scale.
        faixas=[c0, c1, ..., ck]: k discrete classes with edges given by
        the caller (k <= 8 validated steps); values outside [c0, ck] take
        the end classes. The classification method is left to the caller.
    When data fall below/above the scale (vmin/vmax or c0/ck), the color
    bar gets an arrow on that end (extend="min", "max" or "both").
    Municipalities without a value are drawn in CORES["sem_dados"] with a
    diagonal hatch, so they are not read as the lightest class.
    coluna_n + n_minimo: values with n < n_minimo are hidden and drawn like
        municipalities without data (they also leave the color range).
    destaque: IBGE code of one municipality, outlined in ochre.
    rotulo_barra: text above the color bar (e.g. "Nota média em CN
        (pontos)"); rotulo_sem_dados adds a legend swatch for the
        no-data look with this text (none by default).
    legenda=False hides the color scale and the swatch.
    Returns (fig, ax).
    """
    caminho = Path(malha) if malha else MALHA_MG
    if not caminho.exists():
        raise FileNotFoundError(
            f"{caminho} not found; run scripts/geo_mg.py (see docs/fontes.md)"
        )
    aneis, _nomes = _ler_malha(str(caminho.resolve()))

    cols = [coluna_codigo, coluna_valor] + ([coluna_n] if coluna_n else [])
    dados = df[cols].copy()
    if n_minimo is not None and coluna_n is None:
        raise ValueError("n_minimo needs coluna_n")
    dados = dados.dropna(subset=[coluna_codigo])
    dados[coluna_codigo] = pd.to_numeric(dados[coluna_codigo], errors="raise").astype("int64")
    if dados[coluna_codigo].duplicated().any():
        raise ValueError(f"more than one row per {coluna_codigo}")
    fora_malha = sorted(set(dados[coluna_codigo]) - set(aneis))
    if fora_malha:
        raise ValueError(
            f"{len(fora_malha)} codes not in the mesh (expected 7-digit IBGE "
            f"codes of MG), e.g. {fora_malha[:5]}"
        )
    if n_minimo is not None:
        ocultar = dados[coluna_n].isna() | (dados[coluna_n] < n_minimo)
        dados.loc[ocultar, coluna_valor] = np.nan
    valores = dados.set_index(coluna_codigo)[coluna_valor].astype(float)

    codigo_destaque = None
    if destaque is not None:
        codigo_destaque = int(destaque)
        if codigo_destaque not in aneis:
            raise ValueError(f"destaque {destaque} is not in the mesh")

    # Color scale.
    validos = valores.dropna()
    if faixas is not None and (vmin is not None or vmax is not None):
        raise ValueError("use either faixas or vmin/vmax")
    if faixas is not None:
        faixas = list(faixas)
        if len(faixas) < 2 or any(b <= a for a, b in zip(faixas, faixas[1:])):
            raise ValueError("faixas must be increasing, with at least 2 edges")
        n_classes = len(faixas) - 1
        if n_classes > _SEQ_MAX_PASSOS:
            warnings.warn(
                f"{n_classes} classes: adjacent colors fall below the minimum "
                f"lightness gap (validated up to {_SEQ_MAX_PASSOS}).",
                stacklevel=2,
            )
        cores = [CORES["principal"]] if n_classes == 1 else _cores_mapa(n_classes)
        cmap = mpl.colors.ListedColormap(cores)
        norm = mpl.colors.BoundaryNorm(faixas, cmap.N, clip=True)
        lo, hi = faixas[0], faixas[-1]
    else:
        rampa = _cores_mapa(_SEQ_MAX_PASSOS)
        cmap = mpl.colors.LinearSegmentedColormap.from_list("sequencial", rampa)
        if vmin is not None and vmax is not None:
            lo, hi = float(vmin), float(vmax)
        elif len(validos):
            lo = float(validos.min()) if vmin is None else float(vmin)
            hi = float(validos.max()) if vmax is None else float(vmax)
        else:
            lo = 0.0 if vmin is None else float(vmin)
            hi = lo + 1.0 if vmax is None else float(vmax)
        if hi <= lo:
            hi = lo + 1.0
        norm = mpl.colors.Normalize(lo, hi, clip=True)
    # Out-of-range values keep the end colors; the bar shows an arrow there.
    cmap = cmap.with_extremes(under=cmap(0), over=cmap(cmap.N - 1))
    abaixo = len(validos) > 0 and validos.min() < lo
    acima = len(validos) > 0 and validos.max() > hi
    extend = {(True, True): "both", (True, False): "min", (False, True): "max"}.get(
        (abaixo, acima), "neither"
    )

    fig, ax = _novo_ax(ax, figsize)
    codigos = list(aneis)
    com_valor = [c for c in codigos if not np.isnan(valores.get(c, np.nan))]
    sem_valor = [c for c in codigos if np.isnan(valores.get(c, np.nan))]
    if com_valor:
        ax.add_collection(
            mpl.collections.PatchCollection(
                [mpl.patches.PathPatch(_path_municipio(aneis[c])) for c in com_valor],
                facecolor=[cmap(norm(valores[c])) for c in com_valor],
                edgecolor=CORES["fundo"],
                linewidth=0.25,
                zorder=1,
            )
        )
    if sem_valor:
        ax.add_collection(
            mpl.collections.PatchCollection(
                [mpl.patches.PathPatch(_path_municipio(aneis[c])) for c in sem_valor],
                facecolor=CORES["sem_dados"],
                edgecolor=CORES["fundo"],
                hatchcolor=CORES["eixo"],
                hatch=_HACHURA_SEM_DADOS,
                linewidth=0.25,
                zorder=1,
            )
        )
    if codigo_destaque is not None:
        # Light halo under the ochre outline, so it stays visible on dark
        # neighbors and on small municipalities.
        for cor, largura, z in ((CORES["fundo"], 3.4, 3), (DESTAQUE, 1.8, 4)):
            ax.add_patch(
                mpl.patches.PathPatch(
                    _path_municipio(aneis[codigo_destaque]),
                    facecolor="none",
                    edgecolor=cor,
                    linewidth=largura,
                    joinstyle="round",
                    zorder=z,
                )
            )

    todos = np.concatenate([a for lista in aneis.values() for a in lista])
    (x0, y0), (x1, y1) = todos.min(axis=0), todos.max(axis=0)
    mx, my = (x1 - x0) * 0.01, (y1 - y0) * 0.01
    ax.set_xlim(x0 - mx, x1 + mx)
    ax.set_ylim(y0 - my, y1 + my)
    # Equirectangular with the mid-latitude correction: fine at state scale.
    ax.set_aspect(1 / math.cos(math.radians((y0 + y1) / 2)))
    # No ticks at all: hidden tick labels would still push the note down.
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_axis_off()

    if legenda:
        _legenda_mapa(
            ax, cmap, norm, faixas, extend, casas_legenda, sufixo_legenda,
            rotulo_barra, rotulo_sem_dados,
        )
    _textos(ax, titulo, subtitulo, None, None, nota)
    return fig, ax


# Marks the color-scale inset axes, so painel can hide them like a legend.
_ROTULO_LEGENDA_MAPA = "_legenda_mapa"

# Hatch of the municipalities without data (and of their legend swatch).
_HACHURA_SEM_DADOS = "//////"


def _legenda_mapa(
    ax, cmap, norm, faixas, extend, casas, sufixo, rotulo, rotulo_sem_dados
) -> None:
    """Color scale in the empty lower-left corner of the MG map."""
    cax = ax.inset_axes([0.02, 0.1, 0.34, 0.028])
    cax.set_label(_ROTULO_LEGENDA_MAPA)
    barra = ax.figure.colorbar(
        mpl.cm.ScalarMappable(norm=norm, cmap=cmap),
        cax=cax,
        orientation="horizontal",
        ticks=faixas,
        extend=extend,
        extendfrac=0.06,
        # Discrete classes: equal-width blocks would misplace the edges.
        spacing="proportional",
    )
    barra.outline.set_visible(False)
    cax.grid(False)
    cax.tick_params(axis="x", length=2, color=CORES["eixo"], labelsize=8)
    if faixas is None:
        cax.xaxis.set_major_locator(MaxNLocator(nbins=4))
    cax.xaxis.set_major_formatter(_FormatadorPtBr(casas, sufixo))
    _numeros_mono(cax, "x")
    if rotulo:
        cax.set_title(rotulo, fontsize=9, color=CORES["texto_secundario"], loc="left", pad=4)
    if rotulo_sem_dados:
        sax = ax.inset_axes([0.02, 0.025, 0.028, 0.028])
        sax.set_label(_ROTULO_LEGENDA_MAPA)
        sax.set_facecolor(CORES["sem_dados"])
        sax.add_patch(
            mpl.patches.Rectangle(
                (0, 0), 1, 1,
                transform=sax.transAxes,
                facecolor="none",
                edgecolor="none",
                hatchcolor=CORES["eixo"],
                hatch=_HACHURA_SEM_DADOS,
                linewidth=0,
            )
        )
        sax.set_xticks([])
        sax.set_yticks([])
        sax.grid(False)
        for lado in sax.spines.values():
            lado.set_visible(False)
        sax.annotate(
            rotulo_sem_dados,
            xy=(1, 0.5),
            xycoords="axes fraction",
            xytext=(5, 0),
            textcoords="offset points",
            va="center",
            ha="left",
            fontsize=8,
            color=CORES["texto_secundario"],
            annotation_clip=False,
        )


# ---------------------------------------------------------------------------
# Funnel plot
# ---------------------------------------------------------------------------


def limites_funil(n, media_ref: float, dp_ref: float, z: float):
    """Funnel limits media_ref -/+ z * dp_ref / sqrt(n).

    `n` may be a scalar or array-like (NaN propagates); n <= 0 raises.
    `dp_ref` is the standard deviation of the individual values, so
    dp_ref / sqrt(n) is the standard error of a mean of n of them.
    Returns (inferior, superior): floats for scalar n, arrays otherwise.
    """
    n_arr = np.asarray(n, dtype=float)
    if np.any(n_arr[~np.isnan(n_arr)] <= 0):
        raise ValueError("n must be > 0")
    meia = z * dp_ref / np.sqrt(n_arr)
    inferior, superior = media_ref - meia, media_ref + meia
    if n_arr.ndim == 0:
        return float(inferior), float(superior)
    return inferior, superior


def _rotulo_nivel(z: float) -> str:
    """Two-sided normal coverage of +/- z, e.g. 2 -> '95%', 3.09 -> '99,8%'.

    Decimals are chosen so the tail (100% - coverage) keeps one
    significant digit: 95.45% -> '95%', 99.73% -> '99,7%'.
    """
    cobertura = math.erf(abs(z) / math.sqrt(2)) * 100
    cauda = 100 - cobertura
    if cauda <= 0:
        return "100%"
    casas = max(0, -math.floor(math.log10(cauda)))
    texto = formatar_numero(cobertura, casas)
    if "," in texto:
        texto = texto.rstrip("0").rstrip(",")
    return texto + "%"


_ESTILOS_NIVEIS = [(0, (5, 3)), (0, (1, 2)), (0, (6, 2, 1, 2)), "solid"]

_CORES_FUNIL = {
    "pontos": CORES["principal"],
    "destaque": DESTAQUE,
    "limites": CORES["texto_secundario"],
    "referencia": CORES["texto_secundario"],
}


def _formatador_log(v, _pos=None) -> str:
    """Plain pt-BR numbers on a log axis: 10, 100, 1.000 (no 10^n)."""
    if v <= 0:
        return ""
    casas = 0 if v >= 1 else -math.floor(math.log10(v) + 1e-9)
    return formatar_numero(v, casas)


def funil(
    df: pd.DataFrame,
    coluna_n: str,
    coluna_media: str,
    *,
    media_ref: float,
    dp_ref: float,
    niveis_z: Sequence[float] = (2, 3),
    escala_x: str = "log",
    n_minimo: float = 1,
    destaque=None,
    coluna_rotulo: str | None = None,
    rotular: Sequence | None = None,
    cores: Mapping | None = None,
    legenda: bool = True,
    titulo: str | None = None,
    subtitulo: str | None = None,
    rotulo_x: str | None = None,
    rotulo_y: str | None = None,
    nota: str | None = None,
    ax=None,
    figsize: tuple[float, float] | None = None,
):
    """Funnel plot: each unit's mean (`coluna_media`) against its size (`coluna_n`).

    media_ref, dp_ref: reference mean and individual-level standard deviation,
        given by the caller. Limits come from limites_funil, one pair of
        curves per value in `niveis_z`, each with its own line style; the
        legend label is the two-sided normal coverage computed from z
        (see _rotulo_nivel). A horizontal line marks media_ref.
    escala_x: "log" (default; ticks as 10, 100, 1.000) or "linear".
    n_minimo: units with n below this value are not drawn.
    destaque: one value or a list of values of `coluna_rotulo`; drawn in
        ochre, larger, on top of the other points, with a direct label.
    rotular: values of `coluna_rotulo` labeled without changing their color.
    cores: optional overrides for the keys "pontos", "destaque", "limites",
        "referencia".
    legenda: show the small legend of the limit levels (inside, upper right).
    Curves do not drive the axis limits: the view follows the points, so
        panels with sharex/sharey stay consistent. Rows with missing n or
        mean are dropped. Returns (fig, ax).
    """
    if escala_x not in {"log", "linear"}:
        raise ValueError("escala_x must be 'log' or 'linear'")
    if not niveis_z:
        raise ValueError("niveis_z must have at least one value")
    paleta = dict(_CORES_FUNIL)
    if cores is not None:
        desconhecidas = set(cores) - set(paleta)
        if desconhecidas:
            raise ValueError(f"unknown keys in cores: {sorted(desconhecidas)}")
        paleta.update(cores)

    def _como_lista(valor) -> list:
        if valor is None:
            return []
        if isinstance(valor, (str, bytes)) or not isinstance(valor, (Sequence, np.ndarray, pd.Index, pd.Series, set)):
            return [valor]
        return list(valor)

    destaques = _como_lista(destaque)
    a_rotular = _como_lista(rotular)
    if (destaques or a_rotular) and coluna_rotulo is None:
        raise ValueError("destaque and rotular need coluna_rotulo")

    cols = [coluna_n, coluna_media] + ([coluna_rotulo] if coluna_rotulo else [])
    dados = df[cols].dropna(subset=[coluna_n, coluna_media])
    if coluna_rotulo:
        presentes = set(dados[coluna_rotulo])
        ausentes = [v for v in destaques + a_rotular if v not in presentes]
        if ausentes:
            raise ValueError(f"values not found in {coluna_rotulo}: {ausentes}")
    visiveis = dados[dados[coluna_n] >= n_minimo]
    if coluna_rotulo:
        ocultos = [v for v in destaques + a_rotular if v not in set(visiveis[coluna_rotulo])]
        if ocultos:
            warnings.warn(
                f"values hidden by n_minimo={n_minimo}: {ocultos}", stacklevel=2
            )

    fig, ax = _novo_ax(ax, figsize)
    if escala_x == "log":
        ax.set_xscale("log")

    e_destaque = (
        visiveis[coluna_rotulo].isin(destaques)
        if coluna_rotulo and destaques
        else pd.Series(False, index=visiveis.index)
    )
    base = visiveis[~e_destaque]
    ax.scatter(
        base[coluna_n],
        base[coluna_media],
        s=10,
        color=paleta["pontos"],
        alpha=0.45,
        linewidths=0,
        zorder=2,
    )
    realce = visiveis[e_destaque]
    if len(realce):
        ax.scatter(
            realce[coluna_n],
            realce[coluna_media],
            s=40,
            color=paleta["destaque"],
            edgecolors=CORES["fundo"],
            linewidths=1,
            zorder=4,
        )

    ax.axhline(media_ref, color=paleta["referencia"], linewidth=1, zorder=1)

    # Curves span well beyond the data so they cover the view of shared
    # axes too. They are added with add_artist, which leaves dataLim alone,
    # so they never drive autoscaling (scalex/scaley=False is not enough:
    # a later shared-axes rescale would still read them from dataLim).
    if len(visiveis):
        n_lo = float(visiveis[coluna_n].min())
        n_hi = float(visiveis[coluna_n].max())
    else:
        n_lo, n_hi = max(float(n_minimo), 1.0), max(float(n_minimo), 1.0) * 10
    n_lo = max(n_lo, 1e-9)
    if escala_x == "log":
        grade = np.geomspace(n_lo / 10, n_hi * 10, 400)
    else:
        grade = np.linspace(n_lo / 10, n_hi * 1.5, 400)
    handles = []
    for i, z in enumerate(niveis_z):
        inferior, superior = limites_funil(grade, media_ref, dp_ref, z)
        estilo = _ESTILOS_NIVEIS[i % len(_ESTILOS_NIVEIS)]
        for j, curva in enumerate((inferior, superior)):
            linha = mpl.lines.Line2D(
                grade,
                curva,
                color=paleta["limites"],
                linewidth=1,
                linestyle=estilo,
                label=_rotulo_nivel(z),
                zorder=1,
            )
            ax.add_artist(linha)
            if j == 0:
                handles.append(linha)

    if escala_x == "log":
        ax.xaxis.set_major_locator(LogLocator(base=10))
        ax.xaxis.set_major_formatter(FuncFormatter(_formatador_log))
        ax.xaxis.set_minor_formatter(NullFormatter())
        # Less than one decade in view: label 1-2-5 steps too.
        if len(visiveis) and n_hi / n_lo < 10:
            ax.xaxis.set_major_locator(LogLocator(base=10, subs=(1, 2, 5)))
    else:
        ax.xaxis.set_major_formatter(_formatador_eixo())
    ax.yaxis.set_major_formatter(_formatador_eixo())
    _numeros_mono(ax)

    # Direct labels: highlighted values first, then the plain ones. Points
    # in the right fifth of the view get the label on their left.
    if coluna_rotulo:
        ax.get_xlim()  # settle the view before reading positions
        para_eixos = ax.transAxes.inverted()
        rotulos = [(v, True) for v in destaques] + [
            (v, False) for v in a_rotular if v not in destaques
        ]
        for valor, realcado in rotulos:
            linhas = visiveis[visiveis[coluna_rotulo] == valor]
            for _idx, linha in linhas.iterrows():
                xy = (linha[coluna_n], linha[coluna_media])
                a_direita = para_eixos.transform(ax.transData.transform(xy))[0] > 0.8
                ax.annotate(
                    str(valor),
                    xy=xy,
                    xytext=(-5 if a_direita else 5, 4),
                    textcoords="offset points",
                    ha="right" if a_direita else "left",
                    va="bottom",
                    fontsize=8.5,
                    color=CORES["texto"] if realcado else CORES["texto_secundario"],
                    fontweight="semibold" if realcado else "normal",
                    zorder=5,
                )

    # Texts first: the legend sits inside the axes, so no row is reserved
    # for it above them.
    _textos(ax, titulo, subtitulo, rotulo_x, rotulo_y, nota)
    if legenda:
        ax.legend(
            handles=handles,
            loc="upper right",
            fontsize=8,
            handlelength=2.4,
            labelcolor=CORES["texto_secundario"],
            borderaxespad=0.4,
        )
    return fig, ax


# ---------------------------------------------------------------------------
# Multi-panel figures
# ---------------------------------------------------------------------------


_MARGEM_FIGURA = 2  # points between the figure texts and the panels (tight_layout adds its own pad)


def _textos_figura(fig, titulo, subtitulo, nota) -> tuple[list, tuple]:
    """Place the figure texts; return (artists, free rect in figure fraction)."""
    renderer = fig.canvas.get_renderer()
    altura = fig.bbox.height
    pt = fig.dpi / 72 / altura  # one point as a fraction of the figure height
    artistas = []
    topo, base = 1.0, 0.0
    if titulo:
        t = fig.suptitle(
            titulo,
            x=0.01,
            ha="left",
            fontfamily=FONTE_TITULO,
            fontweight="semibold",
            fontsize=mpl.rcParams["axes.titlesize"],
            color=CORES["texto"],
        )
        artistas.append(t)
        topo = t.get_window_extent(renderer).y0 / altura
    if subtitulo:
        y = topo - 4 * pt if titulo else 0.98
        t = fig.text(
            0.01,
            y,
            subtitulo,
            ha="left",
            va="top",
            fontsize=10,
            color=CORES["texto_secundario"],
        )
        artistas.append(t)
        topo = t.get_window_extent(renderer).y0 / altura
    if nota:
        t = fig.text(
            0.01,
            0.01,
            nota,
            ha="left",
            va="bottom",
            fontsize=8,
            color=CORES["texto_secundario"],
        )
        artistas.append(t)
        base = t.get_window_extent(renderer).y1 / altura
    if titulo or subtitulo:
        topo -= _MARGEM_FIGURA * pt
    if nota:
        base += _MARGEM_FIGURA * pt
    return artistas, (0.0, base, 1.0, topo)


def textos_figura(
    fig,
    titulo: str | None = None,
    nota: str | None = None,
    subtitulo: str | None = None,
) -> tuple[float, float, float, float]:
    """Figure-level title, subtitle and note for multi-panel figures.

    Same style as the single-axes charts (_textos): title in FONTE_TITULO,
    semibold, axes.titlesize; subtitle at 10 pt and note at 8 pt in
    texto_secundario. Title and subtitle go on the top-left corner, the
    note on the bottom-left corner. Nothing is written when a text is None.
    Returns the rect (left, bottom, right, top, figure fraction) left free
    for the panels, to pass to fig.tight_layout(rect=...). painel does all
    of this, plus the axis labels and legends.
    """
    _artistas, rect = _textos_figura(fig, titulo, subtitulo, nota)
    return rect


def _lista_axes(axes) -> list:
    """Flatten an Axes, a list or an array of Axes; drop removed/hidden ones."""
    if isinstance(axes, mpl.axes.Axes):
        axes = [axes]
    lista = list(np.asarray(axes, dtype=object).ravel())
    return [ax for ax in lista if ax is not None and ax.figure is not None and ax.get_visible()]


def _bordas(lista: list) -> list[tuple[bool, bool]]:
    """(on the bottom edge, on the left edge) for each axes of the grid.

    An axes is on the bottom edge when no other axes of the list sits below
    it in an overlapping column, and on the left edge when none sits to its
    left in an overlapping row. So a missing (removed) cell in the last row
    makes the axes above it a bottom one. Axes outside a grid count as both.
    """
    vagas = []
    for ax in lista:
        ss = ax.get_subplotspec()
        vagas.append(None if ss is None else (ss.rowspan, ss.colspan))

    def _cruza(a: range, b: range) -> bool:
        return a.start < b.stop and b.start < a.stop

    bordas = []
    for i, vaga in enumerate(vagas):
        if vaga is None:
            bordas.append((True, True))
            continue
        linhas, colunas = vaga
        outras = [v for k, v in enumerate(vagas) if k != i and v is not None]
        embaixo = not any(_cruza(c, colunas) and r.start >= linhas.stop for r, c in outras)
        esquerda = not any(_cruza(r, linhas) and c.stop <= colunas.start for r, c in outras)
        bordas.append((embaixo, esquerda))
    return bordas


def painel(
    fig,
    axes,
    *,
    titulo: str | None = None,
    subtitulo: str | None = None,
    nota: str | None = None,
    rotulo_x: str | None = None,
    rotulo_y: str | None = None,
    legenda_so_no_primeiro: bool = True,
):
    """Finish a multi-panel figure with the project's visual identity.

    Call after drawing every panel (each one with ax=) and after any
    manual change to limits; call it last, right before salvar.

    titulo, subtitulo, nota: figure-level texts in the same style as the
        single-axes charts (see textos_figura), aligned with the left edge
        of the leftmost panel. Nothing is written when a text is None.
    rotulo_x / rotulo_y: set on the panels of the bottom row / left column
        and cleared on the others. None leaves the panels' labels as they are.
        Tick labels are shown on the edge panels (also with sharex/sharey).
    legenda_so_no_primeiro: hide the legend (and the color scale of
        mapa_municipios) of every panel but the first one in `axes` order.
        Hidden, not removed, so panel titles keep the same height.
    The panels are laid out with the figure's layout engine (tight_layout
    when there is none) inside the space left by the texts.
    Returns fig.
    """
    lista = _lista_axes(axes)
    if not lista:
        raise ValueError("axes has no visible Axes")

    for ax, (embaixo, esquerda) in zip(lista, _bordas(lista)):
        # Shared axes hide inner tick labels; an edge panel above a removed
        # cell must show them again.
        if embaixo:
            ax.tick_params(axis="x", labelbottom=True)
        if esquerda:
            ax.tick_params(axis="y", labelleft=True)
        if rotulo_x is not None:
            ax.set_xlabel(rotulo_x if embaixo else "")
        if rotulo_y is not None:
            ax.set_ylabel(rotulo_y if esquerda else "")

    if legenda_so_no_primeiro:
        for ax in lista[1:]:
            if ax.get_legend() is not None:
                ax.get_legend().set_visible(False)
            for filho in ax.child_axes:
                if filho.get_label() == _ROTULO_LEGENDA_MAPA:
                    filho.set_visible(False)

    artistas, rect = _textos_figura(fig, titulo, subtitulo, nota)
    motor = fig.get_layout_engine()
    if isinstance(motor, mpl.layout_engine.ConstrainedLayoutEngine):
        motor.set(rect=rect)
    else:
        fig.tight_layout(rect=rect)
    # Settle the final positions (incl. fixed-aspect maps) before aligning.
    fig.draw_without_rendering()
    x0 = min(ax.get_position().x0 for ax in lista)
    for t in artistas:
        t.set_x(x0)
    return fig


# ---------------------------------------------------------------------------
# Saving
# ---------------------------------------------------------------------------


def salvar(fig, nome: str, *, dpi: int = 200, pasta: str | Path | None = None) -> Path:
    """Save `fig` as reports/figures/<nome>.png and return the path."""
    destino = Path(pasta) if pasta else FIGURES_DIR
    destino.mkdir(parents=True, exist_ok=True)
    nome = Path(nome).stem if nome.lower().endswith(".png") else nome
    caminho = destino / f"{nome}.png"
    fig.savefig(caminho, dpi=dpi, facecolor=CORES["fundo"])
    return caminho
