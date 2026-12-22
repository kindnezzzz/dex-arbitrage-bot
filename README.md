# Multi-chain DEX Arbitrage Bot

Automated flash-loan arbitrage across Base and Arbitrum: two-DEX and
triangular strategies, multiple flash-loan providers (Aave V3, Balancer
Vault, Uniswap V2 flash swaps), multiple borrowing assets (USDC, USDT,
WETH), automatic provider and asset selection, fork-based simulation, and an
administrative dashboard.

**Simulation first.** The bot ships in simulation mode. Live execution is
double-gated (`EXECUTION_MODE=live` plus `LIVE_EXECUTION_AUTHORIZED=true`)
and is only enabled after simulation results justify it and an administrator
explicitly activates it.

## Status

| Phase | Scope | Status |
|---|---|---|
| 1 | Network and protocol research (Base vs Arbitrum) | Done |
| 2 | Core infrastructure: FastAPI, PostgreSQL schema, Redis, workers, health checks | This repo |
| 3 | Provider and asset registries with live liquidity/fee checks | Next |
| 4 | DEX market scanner (RPC + WebSocket, pool discovery) | Planned |
| 5 | Two-DEX arbitrage detection | Planned |
| 6 | Triangular arbitrage detection | Planned |
| 7 | Profit and risk engine | Planned |
| 8 | Solidity execution contracts | Planned |
| 9 | Fork-based simulation | Planned |
| 10 | Admin dashboard UI | Planned |
| 11 | Render deployment + uptime monitoring | Planned |
| 12 | Live validation (simulation-gated) | Planned |

## Layout

```
backend/
  api/          FastAPI app: health, status, dashboard, admin controls
  config/       Environment settings + per-network registries
  database/     SQLAlchemy models (PostgreSQL), session, repository
  scanner/      Market scanner worker (Phase 4)
  arbitrage/    Route finder, two-DEX, triangular, ranker (Phases 5-6)
  providers/    Flash-loan provider adapters + selection (Phase 3)
  risk/         Profit calculator, risk manager (Phase 7)
  simulation/   Fork-based simulator (Phase 9)
  execution/    Transaction submission worker (Phase 9+)
contracts/      Solidity interfaces now; executor + adapters in Phase 8
```

## Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # fill in your own values
uvicorn backend.api.main:app --reload
pytest
```

## Deployment (Render)

`render.yaml` declares the full stack: API web service, scanner worker,
execution worker, PostgreSQL and Redis. Connect this GitHub repo as a Render
blueprint and Render provisions everything. Environment variables carry all
secrets; nothing sensitive is committed.

**Persistence**: all trading records live in PostgreSQL, so restarts and
redeploys never lose transaction, profit, simulation or settings history.

**Monitoring**: `/api/health` is the uptime-check endpoint. Workers write
heartbeat rows, and health reports each worker's age so a stuck worker is
visible even when the web service itself responds.

## Security rules

- Private keys, tokens and database URLs never enter git. Use `.env`
  (ignored) or Render environment variables.
- The execution wallet is dedicated and holds restricted funds.
- Every administrative endpoint requires the `X-Admin-Token` header; with no
  token configured, administration is disabled outright.
- No limit is ever loosened automatically to force a trade. A failed or
  reverted transaction is recorded with its reason and gas cost.
