# Cost

## Now: $0
The service runs on a laptop with `kind`. GitHub Actions, GHCR and Dependabot are free for a public repository. The model comes from the Hugging Face Hub (free, public). Nothing is rented.

## If it had to serve real users

Sizing comes from the native cross-check in `docs/scaling.md`: one 10-core machine serves about 14 requests/s of 64 tokens with no errors (50 concurrent connections, p95 3.8 s, first-token p95 under 0.25 s) and tops out near 900 tokens/s.

Assumptions (replace with your own): an "active user" sends one 64-token request every 30 s, so one machine carries about 14 x 30 = 420 active users; load is spread evenly; no headroom beyond what the table says; price of $0.04 per vCPU-hour for general-purpose cloud VMs, about $0.40 per hour or $290 per month for a 10-core machine. Check your provider's current price, and note that reserved, spot and ARM instances are often much cheaper.

| traffic | active users | 10-core machines | cores | about per month |
|---|---|---|---|---|
| 1x (what one machine holds) | 420 | 1 | 10 | $290 |
| 10x | 4,200 | 10 | 100 | $2,900 |
| 100x | 42,000 | 100 | 1,000 | $29,000 |

Tokens per dollar at this price: 900 tokens/s x 3600 s = 3.2 million tokens per hour per $0.40, about 8 million tokens per dollar.

What changes the answer:
- Shorter or longer answers move it directly: tokens per second is the limit, not requests.
- Add 30% or more headroom for scale-up time. Scaling from 1 to 4 pods took about 4 minutes in the test, and a burst shorter than that is only absorbed by the 503s.
- Docker Desktop on the Mac cost between half and two thirds of the native throughput in our two measurements (`docs/scaling.md`), and a shared node costs more. Re-measure on the real instance type before buying.
- Monitoring (Prometheus, Loki, Grafana) needs its own memory; the stack used here is not sized for 100 machines.
- A GPU is not needed for a 51M-parameter model, and would probably cost more per token.
