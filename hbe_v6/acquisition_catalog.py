"""Single allowlist of provider products. Not part of the production score registry."""
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class ReferenceDefinition:
    id: str
    name: str
    group: str
    provider: str
    series: str
    unit: str
    basis: str
    source_url: str
    analysis: str
    frequency: str = "daily"


@dataclass(frozen=True, slots=True)
class SourcePolicy:
    attribution: str
    terms_url: str
    cadence: str
    delivery_interval_hours: int
    max_age: int
    book_depth_years: int
    storage: str


PROVIDERS = MappingProxyType({
    "ECB": SourcePolicy("ECB statistics", "https://www.ecb.europa.eu/stats/ecb_statistics/governance_and_quality_framework/html/usage_policy.en.html",
                        "Daily on TARGET business days, normally around 16:00 CET; indicative reference, not a trading rate.",
                        23, 2, 5, "5-year seed + incremental private capture of official observations; attributed summaries."),
    "BOC": SourcePolicy("Bank of Canada", "https://www.bankofcanada.ca/terms/",
                        "Ottawa business days, by 16:30 ET. Indicative daily average; not an executable quote.",
                        23, 2, 5, "5-year seed + incremental private capture of the Bank aggregate only; no underlying vendor data."),
    "BUNDESBANK": SourcePolicy("Deutsche Bundesbank", "https://www.bundesbank.de/en/homepage/terms-of-use-regarding-the-reuse-of-escb-statistics-621210",
                               "Dated German bank-business-day yield; no intraday quote or exact fixing clock assumed.",
                               23, 3, 5, "5-year seed + incremental private capture; original series metadata and attribution retained."),
    "EIA": SourcePolicy("U.S. Energy Information Administration", "https://www.eia.gov/about/copyrights_reuse.php",
                        "Monthly EIA-182 survey, normally released with a lag. Latest values may be revised.",
                        336, 105, 5, "First-party published survey only; 5-year normalized seed plus private captures."),
})

_DEFINITIONS = (
    ReferenceDefinition("EURGBP", "Euro / British pound reference", "FX reference rates", "ECB", "D.GBP.EUR.SP00.A",
                        "GBP per EUR", "Official indicative exchange-rate reference",
                        "https://data.ecb.europa.eu/data/datasets/EXR/EXR.D.GBP.EUR.SP00.A",
                        "European–UK relative currency context. Not a synchronized rate differential."),
    ReferenceDefinition("EURCHF", "Euro / Swiss franc reference", "FX reference rates", "ECB", "D.CHF.EUR.SP00.A",
                        "CHF per EUR", "Official indicative exchange-rate reference",
                        "https://data.ecb.europa.eu/data/datasets/EXR/EXR.D.CHF.EUR.SP00.A",
                        "European currency context alongside the franc, without an inferred safe-haven flow."),
    ReferenceDefinition("EURAUD", "Euro / Australian dollar reference", "FX reference rates", "ECB", "D.AUD.EUR.SP00.A",
                        "AUD per EUR", "Official indicative exchange-rate reference",
                        "https://data.ecb.europa.eu/data/datasets/EXR/EXR.D.AUD.EUR.SP00.A",
                        "European–Australian currency context. It does not isolate commodity demand."),
    ReferenceDefinition("USDCAD", "U.S. dollar / Canadian dollar reference", "FX reference rates", "BOC", "FXUSDCAD",
                        "CAD per USD", "Official indicative daily average",
                        "https://www.bankofcanada.ca/rates/exchange/daily-exchange-rates/",
                        "Canadian currency context alongside U.S. rates and energy, without attributing causation."),
    ReferenceDefinition("DE10Y", "Germany current-issue 10-year yield", "International sovereign yields", "BUNDESBANK",
                        "D.REN.EUR.A630.000000WT1010.A", "% yield", "Current-issue German federal bond yield, not constant maturity",
                        "https://www.bundesbank.de/en/statistics/money-and-capital-markets/interest-rates-and-yields/daily-yields-of-current-federal-securities-772220",
                        "European duration context. Do not treat it as like-for-like with U.S. constant maturity."),
    ReferenceDefinition("USCRUDEFP", "U.S. crude first-purchase survey", "Physical-energy references", "EIA", "F000000__3",
                        "USD per barrel", "Monthly national first-purchase survey at the lease boundary",
                        "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?f=M&n=PET&s=F000000__3",
                        "Lagged physical crude price context. Not WTI, Brent, a futures series, or a live oil signal.", "monthly"),
)
REFERENCE_CATALOG = MappingProxyType({row.id: row for row in _DEFINITIONS})
