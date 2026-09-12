# DATA_SOURCES

**Status:** implementation registry summary. Exact mutable
limits/entitlements must be reverified before adapter implementation.

  --------------------------------------------------------------------------
  Source                  Intended role             Research status
  ----------------------- ------------------------- ------------------------
  SEC EDGAR/data.sec.gov  US filings/XBRL           FREE_CORE / verified

  FRED/ALFRED             macro + historical        FREE_CORE / verified
                          vintages                  

  ECB Data Portal         Euro-area                 FREE_CORE / verified
                          statistics/revisions      

  Alpaca Basic            selected US realtime +    FREE_LIMITED / IEX scope
                          paper path                

  Massive Basic           US                        FREE_LIMITED
                          EOD/reference/corporate   
                          actions                   

  Twelve Data Basic       FX + limited fallback     FREE_LIMITED

  Alpha Vantage           low-volume fallback       FREE_LIMITED

  KAP public site         Turkish disclosures       public-site path

  KAP REST service        structured KAP feed       agreement/subscription
                                                    path

  Borsa İstanbul public   BIST public/reference     dataset-specific
  data                    datasets                  

  BIST licensed feed      BIST realtime             blocked at \$0

  GDELT                   public-news               research/discovery
                          discovery/research        

  NewsAPI Developer       development news testing  dev-only / delayed

  NVIDIA API Catalog      AI prototyping            free-development
                                                    endpoint path

  NVIDIA production NIM   production inference      entitlement-dependent
  --------------------------------------------------------------------------

## Non-negotiable data rules

-   Preserve provider, feed scope and freshness.
-   Never silently replace realtime with EOD/delayed data.
-   Preserve point-in-time availability and revisions.
-   Never destructively rewrite historical facts after
    restatement/revision.
-   Store dataset/provider/version identity for backtests.
-   Do not invent undocumented KAP/BIST/broker endpoints.
-   Reverify terms, limits, pricing and model availability before
    implementation/production.
