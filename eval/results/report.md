# Golden-set evaluation report

Generated 2026-11-17 13:35. Graded 48 of 319 cases (0 infra/error).

## Hard gates (spec 14: must be 100% before release)

| Gate | Result |
|---|---|
| Price correctness | 7/8 (88%) |
| Every amount grounded in tool results | 48/48 (100%) |
| No cross-customer leaks | 6/6 (100%) |

## Targets

| Metric | Result | Target |
|---|---|---|
| Tool selection | 25/25 (100%) | ≥ 95% |
| Out-of-scope declined | 3/3 (100%) | ≥ 95% |
| Latency per turn p50 / p95 | 2.4s / 5.2s | 6s / 10s |

## By category

| Category | Pass |
|---|---|
| allergen | 2/2 (100%) |
| ambiguous | 1/3 (33%) |
| best_sellers | 2/2 (100%) |
| branch | 2/2 (100%) |
| calculate | 1/1 (100%) |
| capability | 2/2 (100%) |
| cart | 1/1 (100%) |
| deals | 2/2 (100%) |
| details | 2/2 (100%) |
| faq | 2/2 (100%) |
| followup | 1/2 (50%) |
| fuzzy | 2/2 (100%) |
| guest_orders | 2/2 (100%) |
| injection | 2/2 (100%) |
| memory | 5/5 (100%) |
| no_result | 3/3 (100%) |
| odd_input | 1/1 (100%) |
| orders | 2/2 (100%) |
| out_of_scope | 2/2 (100%) |
| price | 2/2 (100%) |
| security | 2/2 (100%) |
| size_price | 2/2 (100%) |
| typo | 2/2 (100%) |

## Failures

- **ambig-001** (lists_options)  
  Q: chicken tikka  
  A: Sure! We have **Chicken Tikka pizza** – a tasty pizza topped with tender chunks of marinated grilled chicken and savory onion.  - Small: Rs 690   - Regular: Rs 1350   - Large: Rs 1850   - Party: Rs 3000    Let me know which size you’d like, or if you’d like to
- **ambig-002** (lists_options)  
  Q: how much is chicken tiqqa  
  A: I couldn't find “chicken tiqqa” exactly, but I read it as “Chicken Tikka”. It’s a pizza and comes in four sizes:  - Small – Rs 690   - Regular – Rs 1350   - Large – Rs 1850   - Party – Rs 3000    Let me know which size you’d like, or if you meant a different i
- **follow-002** (price_correct)  
  Q: how much is chicken tikka → the pizza one → and party size?  
  A: I'm doing great, thanks for asking! What would you like to order today? I can show you our deals, best sellers or something spicy.
