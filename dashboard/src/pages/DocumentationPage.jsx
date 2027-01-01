import React, { useState, useEffect } from 'react';
import {
  Box,
  Paper,
  Typography,
  List,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Chip,
  Divider,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Button,
  Drawer,
  Stack,
  Alert,
  TextField,
  InputAdornment,
  IconButton,
  Slider,
  useTheme,
} from '@mui/material';
import MenuBookIcon from '@mui/icons-material/MenuBook';
import HubIcon from '@mui/icons-material/Hub';
import ExitToAppIcon from '@mui/icons-material/ExitToApp';
import PsychologyIcon from '@mui/icons-material/Psychology';
import GavelIcon from '@mui/icons-material/Gavel';
import ReceiptLongIcon from '@mui/icons-material/ReceiptLong';
import DnsIcon from '@mui/icons-material/Dns';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import ScheduleIcon from '@mui/icons-material/Schedule';
import BuildCircleIcon from '@mui/icons-material/BuildCircle';
import MenuOpenIcon from '@mui/icons-material/MenuOpen';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import ArrowForwardIcon from '@mui/icons-material/ArrowForward';
import ArrowDownwardIcon from '@mui/icons-material/ArrowDownward';
import SearchIcon from '@mui/icons-material/Search';
import ClearIcon from '@mui/icons-material/Clear';
import SegmentedTabs from '../components/SegmentedTabs';
import { sneatTokens } from '../theme';

export const DOC_TOPICS = [
  {
    id: 'system-overview',
    title: 'How Everything Works Together',
    shortTitle: 'Overview',
    subtitle: 'Plain-English System Tour',
    badge: 'Start Here',
    badgeColor: 'primary',
    summary:
      'Think of Stock Trader as a small, well-organized trading office where four separate specialists work inside their own rooms. Even if the web dashboard restarts or you close your browser, the trading engine keeps protecting your positions safely behind the scenes.',
    sections: [
      {
        heading: '1. The Four Building Blocks (In Everyday Terms)',
        description:
          'Each part runs in its own isolated Docker container so one problem never drags down the entire system.',
        table: {
          headers: ['Building Block', 'Everyday Analogy', 'What It Does For You'],
          rows: [
            [
              'Screener (L0)',
              'Morning Scout',
              'Scans US stock markets every 300 seconds (5 minutes) to spot promising stocks and passes a short watchlist forward.',
            ],
            [
              'Bridge (L1–L4)',
              'Head Office & Rulebook',
              'Runs the AI analysts, enforces Danial Risk Audit checks (14 mandatory + 2 conditional), tracks fees, manages automated exits, and records every decision.',
            ],
            [
              'OpenD',
              'Armored Courier',
              'The only service allowed to talk directly to Moomoo. It sends approved orders and handles 2FA phone verification privately on internal port 22222.',
            ],
            [
              'Dashboard',
              'Glass Control Room',
              'The web app you see in your browser. It checks your login (Authentik), displays charts and logs, and sends your clicks to Bridge.',
            ],
          ],
        },
      },
      {
        heading: '2. Why Separating Them Keeps You Safe',
        description:
          'The web Dashboard is only a window into the system—it never holds your broker password or executes trades on its own.',
        bullets: [
          {
            label: 'Restart-Safe Monitoring',
            detail:
              'If you refresh the page, update the UI, or restart the Dashboard container, Bridge and OpenD keep running undisturbed. Stop-loss and take-profit guards stay active.',
          },
          {
            label: 'Private Broker Gateway',
            detail:
              'OpenD (stock_moomoo_opend) publishes zero ports to the outside host network. Only internal services (Bridge on port 11111 API / 22222 OTP relay) can reach it.',
          },
          {
            label: 'Shared Filing Cabinet (SQLite)',
            detail:
              'Small, reliable local databases (SQLite files stored in the shared_trading_data volume) remember your settings, daily safety limits, trade history, and data quotas across restarts.',
          },
        ],
      },
      {
        heading: '3. End-to-End Journey: From Idea to Exit',
        description:
          'Every single trade follows the same predictable six-step path—no shortcuts allowed.',
        flowchart: {
          title: 'End-to-End Trading Flow (Click any step or use the Walkthrough)',
          interactiveStepper: true,
          steps: [
            {
              badge: 'L0 Scan',
              color: 'info',
              label: 'Screener (Morning Scout)',
              detail: 'Filters NYSE, NASDAQ & AMEX every 300s within 30-day K-Line quota',
              more: 'Sample trade: Stock trades at $100.00 with +3.2% gain, RVOL 1.85, market cap > $1B, ADV-20 >= 1M. Placed into the MOMENTUM lane.',
              targetTopic: 'agent-pipeline',
              targetLabel: 'Open Pipeline L0–L4',
            },
            {
              badge: 'L1 Research',
              color: 'info',
              label: 'Tariq & Nawwar',
              detail: 'Chart score (S_tech) + News/macro score & buyout trap check (S_sent_norm)',
              more: 'Tariq scores chart strength S_tech = 82.0. Nawwar reads broker news, Yahoo RSS, Finnhub & SEC EDGAR, finds no buyout headline, and scores S_sent_norm = 74.0.',
              targetTopic: 'agent-pipeline',
              targetLabel: 'Open Pipeline L0–L4',
            },
            {
              badge: 'L2 Decide',
              color: 'primary',
              label: 'Haziq (Strategy & Sizing)',
              detail: 'Blends S_total, sizes shares, includes Moomoo fees & Break-Even buffer',
              more: 'SWING: (0.65 × 82.0) + (0.35 × 74.0) = 79.2 (1:3.0 R:R). DAY: (0.80 × 82.0) + (0.20 × 74.0) = 80.4 (1:2.0 R:R). Sizes shares @ $100.00, SL = $97.00 (1.5 × ATR), and computes round-trip fees.',
              targetTopic: 'fee-model',
              targetLabel: 'Open Fee Model',
            },
            {
              badge: 'L3 Gate',
              color: 'warning',
              label: 'Danial Risk Audit',
              detail: 'Pure Python safety rules — blocks risky, duplicate, or out-of-window orders',
              more: 'Runs 14 mandatory + 2 conditional checks (up to 16 total): Risk <= 1.0%, Drawdown <= 5%, PDT, Price >= $5, <= 1% ADV-20, OpenD NY session window (early-close aware), UUIDv4 idempotency, OpenD/Kill Switch, duplicate buy control, max concurrent positions, single-counter cap, post-exit cooldown, Fee-Drag Gate, pause buying, plus conditional combined risk & buying ceiling.',
              targetTopic: 'trading-hard-rules',
              targetLabel: 'Open Danial Risk Audit',
            },
            {
              badge: 'L4 Execute',
              color: 'success',
              label: 'OpenD (Armored Courier)',
              detail: 'Sends paper order (SIMULATE) when OpenD: CONNECTED',
              more: 'Order moves PENDING → SUBMITTED → FILLED on Moomoo SIMULATE via private port 11111 (2FA OTP uses internal port 22222).',
              targetTopic: 'system-architecture',
              targetLabel: 'Open Architecture',
            },
            {
              badge: 'L4 Monitor',
              color: 'secondary',
              label: 'Exit Sentinel',
              detail: 'Watches TP1, Break-Even, Chandelier Trailing, Stop Loss & early risk exits',
              more: 'Every 60s checks live price against SL ($97.00) and TP1 ($106.00). Hits TP1 → sells 5 shares, moves SL to Break-Even, trails last 5 shares with 2.0 × ATR.',
              targetTopic: 'exit-sell-types',
              targetLabel: 'Open TP1 & Exit Guide',
            },
          ],
        },
        table: {
          headers: ['Step', 'Where It Happens', 'Plain-English Summary'],
          rows: [
            ['1. Scan', 'Screener (L0)', 'Filters US stocks (NYSE, NASDAQ, AMEX) into MOMENTUM and SETUP watchlists within your 30-day K-Line data allowance.'],
            ['2. Research', 'Bridge (L1)', 'Tariq checks price charts and Nawwar checks news, earnings, and buyout announcements.'],
            ['3. Decide & Size', 'Bridge (L2)', 'Haziq blends both scores, calculates share count, and includes estimated Moomoo fees before proposing a trade.'],
            ['4. Safety Check', 'Bridge (L3)', 'Danial runs the Danial Risk Audit checks (14 mandatory + 2 conditional). If even one fails, the order is blocked automatically.'],
            ['5. Send Order', 'OpenD (L4)', 'Approved orders go through OpenD in simulation mode (MOOMOO_TRD_ENV=SIMULATE) once status reads OpenD: CONNECTED.'],
            ['6. Watch & Exit', 'Bridge (Exit Sentinel)', 'Watches every open trade for TP1 (50% partial exit + Break-Even + Chandelier Trailing), Mode B full-target exit, Stop Loss, or early risk exits. See Exit & Sell Types for the full TP1 walkthrough.'],
          ],
        },
      },
      {
        heading: '4. What Each Dashboard Page Does',
        description:
          'A quick plain-English map of every tab in the left sidebar so you always know where to look.',
        table: {
          headers: ['Sidebar Page', 'Everyday Purpose'],
          rows: [
            ['Overview & Metrics', 'The home snapshot: Total Equity, open positions count, today’s mode, and system health at a glance.'],
            ['Portfolio Holdings', 'Every stock you currently hold (buy price, live price, TP1/SL targets, cost basis, unrealized P&L) plus Closed Trades History.'],
            ['K-Line Chart Drawer', 'Click any symbol chart icon to view real-time Moomoo candles (1D/15M/5M/1M) with filled BUY (green ↑ below bar) and SELL (red ↓ above bar) markers from /api/agents/orders, aligned to America/New_York time. Defaults to 15M in DAY mode and 1D in SWING mode, starting at 150 candles and progressively loading older bars on left scroll (150 → 350 → 650 → 1000, zero 30-day history quota). Intraday charts distinguish Pre-Market (04:00–09:30 NY, sunrise), Regular Hours (09:30–16:00 NY, sun), After-Hours (16:00–20:00 NY, crescent moon), and Overnight (20:00–04:00 NY, moon & star when present) with continuous shaded bands, dashed vertical session dividers, Moomoo-style top-strip badges, a matching legend, and a hover session badge. The header displays the latest candle close price, daily % change (hidden when unavailable), and a company info button. Use the Trades toggle chip to show/hide markers and hover any marked candle for fill details.'],
            ['Company Info Drawer', 'Click the company info icon on any Watchlist row or in the K-Line Chart Drawer header to view live company profile, sector/themes, market cap, valuation ratios, 52W range, session OHLC/volume, and screener metrics sourced from SQLite sector cache, Finnhub profile2 (24h cache), and Moomoo snapshot (zero 30-day K-Line quota). Missing fields display “—” with explicit source status badges.'],
            ['P/L Analytics', 'Visual profit/loss charts, win rate, fee impact, and complete trade ledger.'],
            ['L0: Screening & Watchlist', 'Shows the stocks the Morning Scout (Screener) found in the MOMENTUM and SETUP lanes.'],
            ['L1–L4: Agent Team Activity', 'Live audit trail of Tariq, Nawwar, Haziq, and Danial deliberations, rationale cards, and paper orders.'],
            ['K-Line Quota', 'Tracks how many of your 100 unique 30-day symbols and real-time slots are used and when they expire.'],
            ['Settings & Gateway', 'Change filters, trading mode (DAY/SWING), buying limits, Pause Buying, Trading On/Off, Telegram Trade Alerts (Bot Token, Chat ID, Entry/Exit toggles, Send Test), Finnhub API key, and OpenD 2FA OTP sign-in.'],
            ['Container Logs', 'Live log viewer for OpenD, Bridge, Screener, and Dashboard so you can inspect errors directly.'],
            ['Documentation', 'This plain-English guide covering every rule, formula, flow, and recovery step.'],
          ],
        },
      },
    ],
  },
  {
    id: 'agent-pipeline',
    title: 'Agent Pipeline (L0–L4)',
    shortTitle: 'Pipeline L0–L4',
    subtitle: 'Market Scan to Trade Decision',
    badge: 'Workflow',
    badgeColor: 'info',
    summary:
      'Stock Trader evaluates US stocks through a five-stage assembly line—from wide market scanning (L0) to final broker execution (L4). Think of it as a team of specialists who must all sign off before money is ever risked.',
    sections: [
      {
        heading: '1. Stage-by-Stage Overview',
        description:
          'Each candidate stock moves forward only if it passes the current stage. Every decision and reason is saved for you to inspect on the Agents page.',
        flowchart: {
          title: 'Buying Flow vs. Selling Flow (Click a branch for details)',
          branches: [
            {
              badge: 'BUY FLOW',
              color: 'success',
              label: 'New Watchlist Idea',
              detail: 'L0 Screener → L1 (Tariq & Nawwar) → L2 (Haziq sizing & fees) → L3 (Danial Risk Audit) → L4 BUY via OpenD',
              more: 'Only runs when pause_buying is OFF and trading_enabled is ON. Checks Moomoo OpenD live tradable positions and live pending BUY orders only (never stale SQLite paper_orders) to block duplicates unless allow_scale_in is enabled.',
              targetTopic: 'trading-hard-rules',
              targetLabel: 'Open Danial Risk Audit',
            },
            {
              badge: 'SELL / HOLD FLOW',
              color: 'warning',
              label: 'Already Held Position',
              detail: 'Open Position → L1 (Tariq & Nawwar) → L2 Haziq: HOLD, EXIT_REQUEST (early close), or SCALE_IN (if enabled) → L4 Exit Sentinel / SELL',
              more: 'Runs even when pause_buying is ON so open positions stay protected. Fails closed (returns REJECTED) if OpenD is offline—never fakes a FILLED exit.',
              targetTopic: 'exit-sell-types',
              targetLabel: 'Open Exit & Sell Types',
            },
          ],
        },
        table: {
          headers: ['Stage', 'Specialist / Service', 'What Happens'],
          rows: [
            [
              'L0',
              'Screener Service (Scout)',
              'Scans US stocks every 300s (NYSE, NASDAQ, AMEX only) using coarse filters and two lanes: MOMENTUM and SETUP.',
            ],
            [
              'L1',
              'Tariq (Chart Analyst)',
              'Reads price trends, ATR volatility, volume ratio, and Wyckoff/candle structure to score chart strength (S_tech).',
            ],
            [
              'L1',
              'Nawwar (News & Macro Scout)',
              'Reads Moomoo broker news, Yahoo Finance RSS, Finnhub headlines, and SEC EDGAR filings to score sentiment (S_sent_norm) and block buyout traps.',
            ],
            [
              'L2',
              'Haziq (Strategy & Sizing)',
              'Blends scores into S_total, calculates position size, factors in Moomoo round-trip fees, and checks whether open trades should HOLD or EXIT_REQUEST.',
            ],
            [
              'L3',
              'Danial (Safety Officer)',
              'Enforces Danial Risk Audit checks (14 mandatory + 2 conditional) in Python. AI agents cannot override or negotiate past Danial.',
            ],
            [
              'L4',
              'OpenD & Exit Sentinel',
              'Sends approved paper orders (MOOMOO_TRD_ENV=SIMULATE) and monitors open positions for automated exits.',
            ],
          ],
        },
      },
      {
        heading: '2. L0 Screener Two-Lane Filtering & Data Quota',
        description:
          'Like fishing with two different nets, the Screener looks for fast breakouts and quiet build-ups while protecting your monthly market-data allowance.',
        bullets: [
          {
            label: 'Coarse Cloud Filter (Defaults)',
            detail:
              'Requires price >= $10.00 (hard floor $5.00), market cap >= $1B (hard floor $500M), and 20-day average volume (ADV-20) >= 1,000,000 shares. Rejects OTC exchanges and non-common equities (preferred/perpetual/warrant/right/debenture/ETF/ETN, e.g. VAR RT / SER A PERP / PFD / PR A).',
          },
          {
            label: 'Lane 1: MOMENTUM (Breakouts)',
            detail:
              'Looks for stocks moving +1.50% to +15.00% (DAY_MOM_MAX_CHANGE_PCT / SWING_MOM_MAX_CHANGE_PCT default 15.0%), relative volume (RVOL) between 1.30 (DAY: 1.50) and 20.00, and beating SPY (MOM_MIN_RS_SPY >= 0.00). Stage 3 caps each sector/theme cluster at MAX_CANDIDATES_PER_CLUSTER (default 2 per lane).',
          },
          {
            label: 'Lane 2: SETUP (Quiet Accumulation)',
            detail:
              'Looks for tight consolidations: daily move -1.50% to +1.50%, within 10% of 52-week high, RVOL <= 1.10, Bollinger Band Width <= 0.100, and ATR/Price <= 3.0%.',
          },
          {
            label: '30-Day K-Line Quota Budget',
            detail:
              'Moomoo caps historical K-Line lookups at 100 unique symbols per rolling 30-day window (default 4 new symbols/day) and 15 concurrent real-time symbols (2 slots each = 30 of 100 max slots). Note: the OpenD startup log line "User Quota: Subscription Quota: 100, Historical Candlestick Quota: 100" prints the account total maximum quota limits, whereas the Dashboard/Quota page displays the real-time remaining 30-day rolling K-Line quota from OpenQuoteContext.get_history_kl_quota(get_detail=True) (e.g., 100 total - 16 used = 84 left).',
          },
        ],
      },
      {
        heading: '3. Buyout Screening & Rationale Generation',
        description:
          'Before buying, Nawwar checks for acquisition announcements so the system never buys a stock whose upside is already capped by a takeover offer.',
        bullets: [
          {
            label: 'Buyout Trap Protection (HARD_BLOCK_BUYOUT)',
            detail:
              'Scans headlines for takeover keywords ("buyout", "tender offer", "go private", "merger agreement", "acquired by"). Uses a 2% buyout price ceiling margin (BUYOUT_PRICE_CEILING_MARGIN_PCT=0.02).',
          },
          {
            label: 'Composite Score Formula (L2 Haziq)',
            detail:
              'DAY: S_total = (0.80 × S_tech) + (0.20 × S_sent_norm). SWING: S_total = (0.65 × S_tech) + (0.35 × S_sent_norm). Raw sentiment (-100 to +100) is first normalized to 0–100 via (score + 100) / 2.',
          },
          {
            label: 'Mode-Aware Risk & Reward Sizing',
            detail:
              'Haziq sizes both DAY and SWING positions at 1.0% equity risk (Rule 1 hard cap: <= 1.0% DAY & SWING). DAY targets min 1:2.0 reward-to-risk; SWING targets min 1:3.0 reward-to-risk. Default Stop Loss is 1.5 × ATR.',
          },
          {
            label: 'Fee-Adjusted Break-Even Buffer',
            detail:
              'Calculates the MoomooFeeModel round-trip fee and derives a per-share buffer so Break-Even Stop Loss covers both entry and exit fees.',
          },
          {
            label: 'Additional Entry Guardrails (BridgeConfig)',
            detail:
              'DAY max SL cap: 4.0% (DAY_MODE_MAX_SL_PCT=0.04); rejects natural 1.5× ATR% > 4.0% (DAY_REJECT_WIDE_ATR_SL=true). Max signal age: 180s (MAX_SIGNAL_AGE_SECONDS). DAY min volume_ratio_20: 0.80 (MIN_VOLUME_RATIO_20). DAY max RSI_14: 70.0 (DAY_MAX_RSI_14). DAY min resistance headroom: 2.5% (DAY_MIN_RESISTANCE_HEADROOM_PCT). DAY min ATR%: 0.8% (DAY_MIN_ATR_PCT). DAY intraday fade guard: pullback > 3.5% from session_high while < VWAP (DAY_MAX_PULLBACK_FROM_HIGH_PCT). DAY sector cluster cap: max 1 open per cluster (DAY_MAX_POSITIONS_PER_CLUSTER). DAY per-sector SL cooldown: 2700s / 45m (DAY_SECTOR_SL_COOLDOWN_SECONDS). DAY net daily loss cap: 2.5% incl. fees (DAY_MAX_DAILY_NET_LOSS_PCT). DAY consecutive SL circuit breaker: 2 (DAY_MAX_CONSECUTIVE_SL). Same-symbol SL/Chandelier exit cooldown: 3600s / 60m (SYMBOL_EXIT_COOLDOWN_SECONDS). Fee-inclusive Rule 1 risk cap: enabled (RULE1_INCLUDE_FEES=true). POST_TP1 DAY tight trail: 1.25× ATR at >= +8.0% gain or >= 14:30 NY. Post-TP1 L2_EARLY_EXIT cooldown: 600s. Pending Entry Guard (PENDING_ENTRY_GUARD_ENABLED=true): cancels unfilled DAY BUY orders past 20m TTL (PENDING_BUY_TTL_MINUTES), +2.0% runaway or TP reached (PENDING_BUY_RUNAWAY_PCT), SL breach, or -1.5% drop below limit (PENDING_BUY_BEARISH_DROP_PCT). Same-day earnings cooldown enabled. Watchlist cooldown: 30m (1.5% price / 25% RVOL delta).',
          },
        ],
      },
      {
        heading: '4. Buying vs Selling Flows, Scale-In & Rejection Codes',
        description:
          'Each pipeline cycle can run a Buying flow (for new watchlist ideas), a Selling flow (for stocks you already hold), or MIXED when both run together.',
        bullets: [
          {
            label: 'Single-Flight Guard (CYCLE_PENDING_SKIPPED)',
            detail:
              'Only one AI pipeline cycle runs at a time so agents never trip over each other. If a previous cycle is still running, the next scheduled loop skips cleanly. Cycles older than AGENT_CYCLE_STALE_TIMEOUT_SECONDS (default 1800s / 30 min) are treated as stale.',
          },
          {
            label: 'Holding Action: HOLD, EXIT_REQUEST, or SCALE_IN',
            detail:
              'For stocks you already own, Haziq chooses HOLD (keep watching), EXIT_REQUEST (close early for risk), or SCALE_IN (add shares if allow_scale_in is enabled and entry gates still pass).',
          },
          {
            label: 'Unique Position Guard',
            detail:
              'Before sending a BUY, Danial checks Moomoo OpenD live tradable positions and live pending BUY orders only (never stale SQLite paper_orders). Duplicates are blocked unless allow_scale_in is enabled, and OpenD outages fail closed with MAX_CONCURRENT_POSITIONS_UNAVAILABLE.',
          },
        ],
        table: {
          headers: ['Rejection Code', 'Plain-English Meaning'],
          rows: [
            ['REJECTED_TARIQ_TECHNICAL_SCORE', 'Chart analyst (Tariq) scored the price trend or structure below the required threshold.'],
            ['REJECTED_NAWWAR_BUYOUT_HARD_BLOCK', 'News scout (Nawwar) detected a takeover/buyout headline—upside is capped, so buying is blocked.'],
            ['REJECTED_NAWWAR_SENTIMENT_GATE', 'News sentiment or upcoming earnings risk failed Nawwar’s safety gate.'],
            ['REJECTED_HAZIQ_COMPOSITE_THRESHOLD', 'Combined score (S_total) did not meet Haziq’s minimum entry bar (>= 65.0).'],
            ['REJECTED_HAZIQ_TECHNICAL_THRESHOLD', 'Technical score (S_tech) was below Haziq’s minimum bar (>= 60.0).'],
            ['REJECTED_HAZIQ_SENTIMENT_THRESHOLD', 'Normalized sentiment score (S_sent_norm) was below Haziq’s mode bar (>= 80.0 SWING / >= 50.0 DAY).'],
            ['REJECTED_HAZIQ_ZERO_SHARES', 'Position sizing calculated 0 shares under current risk/capital limits.'],
            ['REJECTED_HAZIQ_FEE_DRAG', 'Round-trip Moomoo fee drag exceeded Haziq’s profitability gate.'],
            ['REJECTED_DANIAL_HARD_RULES (...)', 'Safety officer (Danial) blocked the order under one of the Danial Risk Audit checks (14 mandatory + 2 conditional).'],
          ],
        },
      },
    ],
  },
  {
    id: 'trading-hard-rules',
    title: 'Trading & Hard Rules',
    shortTitle: 'Hard Rules',
    subtitle: 'Danial Risk Audit & Guardrails (14 Mandatory + 2 Conditional)',
    badge: 'Safety',
    badgeColor: 'warning',
    summary:
      'Think of Danial Risk Audit (L3 HardRulesEngine & agent pipeline) as physical circuit breakers in a house. No matter how confident an AI analyst feels, these pure-Python checks (14 mandatory + 2 conditional, up to 16 total) block risky orders automatically before they ever reach OpenD.',
    sections: [
      {
        heading: '1. Danial Risk Audit Checks (14 Mandatory + 2 Conditional)',
        description:
          'Every candidate order is evaluated sequentially across bridge/src/hard_rules.py and bridge/src/agent_pipeline.py. Any failed check immediately rejects the trade with an HTTP 422 (or 409/503) error.',
        table: {
          headers: ['Check', 'Guardrail Name', 'Exact Code Limit & Plain-English Meaning'],
          rows: [
            [
              'Rule 1',
              'Max Risk per Trade',
              'DAY & SWING: <= 1.0% of verified equity (BridgeConfig.MAX_SINGLE_TRADE_RISK_PCT). Stop-loss must be below entry price for BUYs. Fails closed (HTTP 503) if account equity cannot be verified.',
            ],
            [
              'Rule 2',
              'Daily Drawdown Breaker',
              'If equity drops > 5.0% below the 09:30 NY opening baseline, the circuit breaker trips and blocks all new BUY orders for the rest of the day.',
            ],
            [
              'Rule 3',
              'PDT Guard (< $25k)',
              'For accounts under $25,000 equity: maximum 3 day trades in a rolling 5-business-day window. SWING holds kept overnight (holding_days >= 1) are exempt.',
            ],
            [
              'Rule 4',
              'Penny Stock Filter',
              'Blocks BUY orders below $5.00 per share to avoid extreme volatility. SELL orders are exempt so losing positions can always be closed.',
            ],
            [
              'Rule 5',
              'Liquidity Guard (ADV-20)',
              'Order size must be <= 1.0% of verified 20-day average volume (ADV-20). Blocks missing data. SELL orders are exempt.',
            ],
            [
              'Rule 6',
              'Trading Window (OpenD Schedule)',
              'Synced with verified Moomoo OpenD US session schedule (handles holidays & early-close days; fails closed for BUY on error). Full-day DAY BUY uses configurable entry_start / entry_cutoff in Settings (default 09:45:00–14:45:00 NY, bounds 09:30:00–15:50:00, live cutoff capped by min(entry_cutoff, day_eod_cutoff - 60m, regular_close)); SWING BUY & ALL SELLs 09:30:00–15:59:59 ET.',
            ],
            [
              'Rule 7',
              'Order Idempotency',
              'Every order needs a unique UUIDv4 client_order_id. Duplicate requests are rejected with HTTP 409 Conflict so the system never buys twice by accident.',
            ],
            [
              'Rule 8',
              'Emergency Kill Switch & OpenD Alive',
              'execute_rule8_kill_switch cancels all open orders and liquidates positions in < 3.0 seconds. Honestly reports KILL_SWITCH_LOCAL_ONLY if OpenD is disconnected. Fails closed if broker gateway is offline.',
            ],
            [
              'Check 9',
              'Active Position Control',
              'Blocks duplicate BUY orders for symbols with an active Moomoo pending order or open tradable position (unless allow_scale_in is enabled).',
            ],
            [
              'Check 10',
              'Max Concurrent Positions',
              'Limits open/pending tradable symbols to the auto-adjusted ceiling limit (see table 1b below).',
            ],
            [
              'Check 11',
              'Single-Counter Exposure Cap',
              'Combined existing + new order exposure for one symbol must stay within the auto-adjusted single-position equity cap.',
            ],
            [
              'Check 12',
              'Post-Exit Cooldown',
              'Prevents immediate re-entry after exiting a symbol (default 60 minutes cooldown_minutes).',
            ],
            [
              'Check 13',
              'Fee-Drag & Min Notional Gate',
              'Blocks micro-orders where notional < $100.00 (FEE_GATE_MIN_NOTIONAL), round-trip Moomoo fees > 1.0% of notional (FEE_GATE_MAX_FEE_DRAG_PCT), or expected profit/fee < 2.0x.',
            ],
            [
              'Check 14',
              'Pause Mode Control',
              'Blocks new BUY orders when pause_buying is enabled (Watch Mode: analysis & position monitoring only).',
            ],
            [
              'Conditional 1',
              'Combined Symbol Risk',
              'Active only when allow_scale_in is ON or an existing position exists. Combined symbol risk must remain <= allowed risk %.',
            ],
            [
              'Conditional 2',
              'Dynamic Portfolio Buying Ceiling',
              'Active only when new_stock_buying_limit is set. Order value must not exceed the remaining available buying limit.',
            ],
          ],
        },
      },
      {
        heading: '1b. Auto-Adjusted Position Limits by Buying Ceiling',
        description:
          'Max concurrent positions and single-position equity cap adjust automatically from max_buying_power to keep round-trip fee drag low on small ceilings:',
        table: {
          headers: ['Buying Ceiling (max_buying_power)', 'Max Concurrent Positions', 'Max Single-Position Cap'],
          rows: [
            ['< $600', '2 positions', '50%'],
            ['$600 – $1,499 (e.g. $1,000)', '3 positions', '33.33% (~$333 at $1,000)'],
            ['$1,500 – $2,499', '4 positions', '25%'],
            ['>= $2,500', '5 positions', '20%'],
          ],
        },
      },
      {
        heading: '2. Extra Safety Controls You Can Toggle',
        description:
          'Beyond the Danial Risk Audit checks, operators have three dashboard switches stored in screener_config.sqlite.',
        bullets: [
          {
            label: 'Master Trading Switch (trading_enabled)',
            detail:
              'When turned OFF, the periodic agent pipeline loop and Exit Sentinel evaluation pause safely until you re-enable trading.',
          },
          {
            label: 'Pause Buying Switch (pause_buying)',
            detail:
              'Stops new BUY entries while still allowing monitoring and SELL exits on positions you already hold.',
          },
          {
            label: 'Max Buying Power & Lane Caps',
            detail:
              'Lets you cap available buying ceiling (floor $50.00, default $100,000.00) and max candidates per lane (1–20, default 5).',
          },
        ],
      },
    ],
  },
  {
    id: 'fee-model',
    title: 'Fee Model (Moomoo US)',
    shortTitle: 'Fee Model',
    subtitle: 'Trading Costs & Break-Even Math',
    badge: 'USD ($)',
    badgeColor: 'success',
    summary:
      'A trade that looks +$1.00 green on a stock chart can still lose money after broker fees. MoomooFeeModel calculates exact buy, sell, and round-trip costs in USD ($) before the system enters or evaluates a trade.',
    sections: [
      {
        heading: '1. Itemized Fee Schedule (Strict USD)',
        description:
          'Implemented in bridge/src/fee_model.py using the Moomoo Malaysia US Equities fee schedule. All calculations return USD ($).',
        table: {
          headers: ['Fee Component', 'Rate / Formula', 'Applies To & Runtime Note'],
          rows: [
            ['Commission', '0.03% of trade value (min $0.01 per order)', 'BUY & SELL'],
            ['Platform Fee', '$0.99 flat per order', 'BUY & SELL'],
            ['Settlement Fee', '$0.003 per share (max 1% of trade value)', 'BUY & SELL'],
            ['SEC Fee', '0.0000206 × trade value (min $0.01)', 'SELL only (US regulator)'],
            ['FINRA TAF', '$0.000166 per share (min $0.01, max $8.30)', 'SELL only (US regulator)'],
            [
              'Malaysian Stamp Duty',
              'RM 1.00 per RM 1,000 (converted at MOOMOO_USD_MYR_RATE, default 4.45)',
              'BUY & SELL only when enabled. Default MOOMOO_INCLUDE_STAMP_DUTY is false in BridgeConfig.',
            ],
          ],
        },
      },
      {
        heading: '2. Fee-Aware Break-Even Stop Loss',
        description:
          'Whenever TP1 (first profit target) is hit, the system raises your stop-loss above your entry price so even a worst-case exit nets $0.00 or better.',
        bullets: [
          {
            label: 'Simple Analogy',
            detail:
              'If you buy a jacket for $100 and pay $5 in shipping both ways, you must sell it for at least $110—not $100—just to break even.',
          },
          {
            label: 'Iterative Calculation (calculate_breakeven_sl)',
            detail:
              'Starts at Entry + ceil(RoundTripFee / Quantity), then re-checks the SELL fee at that new price and steps up $0.01 at a time until Net P&L >= $0.00.',
          },
        ],
      },
    ],
  },
  {
    id: 'portfolio-pnl-cost-basis',
    title: 'Portfolio P&L & Cost Basis',
    shortTitle: 'Portfolio P&L',
    subtitle: 'Cost Basis, Profit & Account Balance',
    badge: 'Portfolio',
    badgeColor: 'success',
    summary:
      'Think of Cost Basis as your total purchase receipt, Unrealized P&L as your "paper" profit while still holding, and Realized P&L as actual cash locked in after you sell. Every number is shown after trading fees.',
    sections: [
      {
        heading: '1. Portfolio Holdings KPI Metrics',
        description:
          'All Portfolio Holdings summary cards use fee-adjusted calculations across active positions and FIFO-matched (first-in, first-out) closed trades.',
        bullets: [
          {
            label: 'Total Cost Basis',
            detail:
              'Calculated as SUM(|qty| × cost_price) across all current active positions (both LONG and SHORT). Serves as the denominator to compute Net Unrealized P&L (%) = (Net Unrealized P&L / Total Cost Basis) × 100.',
          },
          {
            label: 'Net Unrealized P&L',
            detail:
              'Gross unrealized P&L minus estimated full round-trip trading fees (calculateMoomooRoundtripFees) for all active positions.',
          },
          {
            label: 'Net Realized P&L',
            detail:
              'Gross FIFO realized P&L minus actual trading fees (fees_usd) for closed round-trip completed trades. Uses the closed trades total_cost_basis as the denominator to compute Net Realized P&L (%).',
          },
        ],
      },
      {
        heading: '2. Closed Trades History Columns',
        description:
          'The Closed Trades History table breaks down each completed round-trip trade into gross result, fees paid, and true take-home return.',
        table: {
          headers: ['Column', 'Definition & Formula'],
          rows: [
            ['GROSS P&L ($)', 'Gross FIFO realized profit or loss before trading fees (realized_pnl_usd).'],
            ['FEES ($)', 'Trading fees allocated to the closed trade (fees_usd), with entry fees pro-rated across partial exits and flip-order exit legs pro-rated to match Session Retrospective and prevent double-counting.'],
            ['NET P&L ($)', 'Net realized profit or loss after fees (GROSS P&L ($) - FEES ($), net_realized_pnl_usd).'],
            ['NET RETURN (%)', 'Net realized return percentage relative to the closed trade cost basis (net_realized_pnl_pct).'],
          ],
        },
      },
      {
        heading: '3. Account Balance, Total Equity & Buying Power',
        description:
          'Account summary metrics separate loose cash in your wallet from the value of stocks you own and the total amount your broker lets you spend.',
        bullets: [
          {
            label: 'Cash Balance (cash_balance, OpenD cash)',
            detail:
              'Net cash balance in the account only. Does not include the market value of open stock holdings.',
          },
          {
            label: 'Total Equity (total_equity, OpenD total_assets)',
            detail:
              'Total overall account value (Cash Balance plus the market value of open holdings / Net Liquidation Value).',
          },
          {
            label: 'Buying Power (buying_power, OpenD power)',
            detail:
              'Maximum broker-permitted purchasing power for opening new positions. Includes margin buying power and can exceed Total Equity.',
          },
        ],
        table: {
          headers: ['UI Card Element ("Total Equity")', 'Displayed Metric & Meaning'],
          rows: [
            [
              'Primary Figure (Top)',
              'Displays Total Equity (total_equity) — Cash Balance plus market value of open holdings.',
            ],
            [
              'Footer Row (Total Portfolio)',
              'Displays Total Portfolio (total_portfolio / total_market_value) — current market value of open holdings.',
            ],
            [
              'Footer Row (Cash Balance)',
              'Displays Cash Balance (cash_balance) — net cash in the account excluding open stock holdings.',
            ],
            [
              'Footer Row (Buying Power)',
              'Displays Buying Power (buying_power) — maximum broker purchasing power including margin.',
            ],
          ],
        },
      },
    ],
  },
  {
    id: 'exit-sell-types',
    title: 'Exit & Sell Types',
    shortTitle: 'Exit & Sell',
    subtitle: 'TP1 Lifecycle, Exit Sentinel & Labels',
    badge: 'Execution',
    badgeColor: 'primary',
    summary:
      'Think of the Exit Sentinel (L4) as an automated safety net that watches your open trades around the clock. Below is a plain-English walkthrough of TP1 (your first profit target)—exactly what happens when price reaches TP1, what happens when it does not, and every sell label shown on the Dashboard.',
    sections: [
      {
        heading: '1. What Is TP1? (And What Happens Next)',
        description:
          'TP1 (Take Profit 1) is the first price target where the system locks in profit. By default it uses the order take_profit_price, or calculates cost_price + (R:R × risk distance) for LONG trades (R:R = 2.0× in DAY mode, 3.0× in SWING mode).',
        flowchart: {
          title: 'TP1 Decision Flowchart (Click any node or test a scenario below)',
          interactiveTp1: true,
          steps: [
            {
              badge: 'START',
              color: 'info',
              label: 'Position Open & Watched by Exit Sentinel',
              detail: 'Checked every pipeline cycle (default 60s) using live market price vs. SL & TP1',
              more: 'Sample LONG entry: 10 shares at $100.00, Stop Loss $97.00 (1.5 × ATR), TP1 $106.00 (1:2.0 DAY R:R), ATR $1.50.',
              targetTopic: 'modes-schedules-states',
              targetLabel: 'Open Schedules & States',
            },
            {
              badge: 'DECISION',
              color: 'primary',
              label: 'Did Price Reach TP1?',
              detail: 'LONG: current_price >= tp1_price  |  SHORT: current_price <= tp1_price',
              more: 'TP1 checks the live price against the order take_profit_price (or computed R:R target). If reached, it runs the Mode A vs Mode B fee-efficiency check before selling.',
              targetTopic: 'fee-model',
              targetLabel: 'Open Fee Model',
            },
          ],
          branches: [
            {
              id: 'tp1-yes',
              badge: 'YES — TP1 REACHED',
              color: 'success',
              label: 'Mode A vs. Mode B (Fee Check)',
              detail: '• Mode A (2+ shares & fees <= 30%): Sell 50% (EXIT_SENTINEL_TP1) → raise SL to fee-aware Break-Even → turn on Chandelier Trailing (2.0 × ATR) → sell rest on pullback.\n• Mode B (1 share or fees > 30%): Sell 100% at TP1 (EXIT_SENTINEL_FULL_TARGET).\n• Net P&L Guard: If gross_pnl <= roundtrip_fee, skip exit.',
              more: 'With 10 shares @ $100.00 hitting $106.00, gross profit on 5 shares is $30.00 while fees are ~$2.30 (~8%, well under the 30% cap). Mode A sells 5 shares and protects the last 5 with Break-Even + Chandelier Trailing.',
              targetTopic: 'portfolio-pnl-cost-basis',
              targetLabel: 'Open Portfolio P&L',
            },
            {
              id: 'tp1-no',
              badge: 'NO — NOT REACHED',
              color: 'error',
              label: 'Hold, Stop Loss, or Early Exit',
              detail: '• Between SL & TP1: HOLD and keep monitoring.\n• Hits Stop Loss (1.5 × ATR): Sell 100% (EXIT_SENTINEL_STOP_LOSS).\n• Risk / Mode / Manual: AGENT_EARLY_EXIT, optional DAY 15:50 NY exit, SWING > 2.5 × ATR surge, manual exit, or Rule 8 Kill Switch.',
              more: 'Even if TP1 is never reached, the position is never left unattended. Hard Stop Loss caps downside, and the 60s reconciler injects an emergency SL if any broker position lacks one.',
              targetTopic: 'troubleshooting-fail-safes',
              targetLabel: 'Open Fail-Safes',
            },
          ],
        },
        table: {
          headers: ['Scenario', 'What The System Does', 'Outcome & Label'],
          rows: [
            [
              'TP1 Reached — Mode A (2+ shares & fees <= 30% of gain)',
              'Sells 50% of your shares (qty // 2) to bank profit, raises Stop Loss on the remaining 50% to fee-aware Break-Even (covering estimated round-trip fees), and turns on the Chandelier Trailing Stop.',
              'EXIT_SENTINEL_TP1 (50% sold, 50% keeps running risk-reduced)',
            ],
            [
              'TP1 Reached — Mode B (only 1 share or fees > 30% of gain)',
              'Skips splitting the trade because broker fees would eat too much profit on a tiny half-order. Sells 100% of the position at TP1 instead.',
              'EXIT_SENTINEL_FULL_TARGET (100% closed cleanly at target)',
            ],
            [
              'After TP1 (Remaining 50% Pulls Back)',
              'Tracks the highest price reached since TP1 (high-water mark; lowest for SHORTs). Floor = max(cost_price, high_water_mark - 2.0 × ATR). When price drops to that floor, sells the remaining 100% and clears the watermark.',
              'EXIT_SENTINEL_CHANDELIER_TRAILING (locks in extra upside or break-even)',
            ],
            [
              'TP1 Reached — But Net P&L <= $0.00',
              'Before selling (Mode A or Mode B), the Net P&L Guard checks gross_pnl > roundtrip_fee. If fees would turn the trade into a net loss, the exit is skipped.',
              'Skipped — avoids selling at a guaranteed net loss',
            ],
            [
              'TP1 NOT Reached — Price Stays Between SL and TP1',
              'The system simply holds the position and keeps monitoring on every pipeline cycle (default 60s) unless Haziq spots early risk or an optional mode rule triggers.',
              'HOLD (position remains open and protected)',
            ],
            [
              'TP1 NOT Reached — Price Hits Stop Loss',
              'If price falls to or below sl_price (default cost_price - 1.5 × ATR for LONGs; above cost_price + 1.5 × ATR for SHORTs), sells 100% immediately to cap the loss.',
              'EXIT_SENTINEL_STOP_LOSS (100% closed to protect capital)',
            ],
            [
              'TP1 NOT Reached — Early Threat / Mode / Manual Exit',
              'Closes early if L2 Haziq emits EXIT_REQUEST, if optional mode_exit_enforcement_enabled is ON (DAY 15:50 NY end-of-day exit or SWING > 2.5 × ATR surge), or if you trigger a manual exit / Rule 8 Kill Switch.',
              'AGENT_EARLY_EXIT / MANUAL_LIQUIDATION / Time or Volatility Exit',
            ],
          ],
        },
        bullets: [
          {
            label: 'Simple Example (LONG — 10 shares at $100.00, SL $97.00, TP1 $106.00)',
            detail:
              'If price hits $106.00, Mode A sells 5 shares to lock in profit and moves Stop Loss on the other 5 shares up to fee-aware Break-Even (~$100.40+). If price climbs to $110.00 (ATR = $1.50), the Chandelier Trailing floor rises to $107.00 and sells the last 5 shares if price dips back there. If price never hits $106.00 and drops to $97.00, Stop Loss sells all 10 shares to cap your loss.',
          },
          {
            label: 'SHORT Positions Work in Reverse',
            detail:
              'For SHORT trades, TP1 is below entry (profit when price drops), Stop Loss is above entry, and the Chandelier Trailing Stop follows the lowest price (low_water_mark + 2.0 × ATR) with buy-to-cover orders.',
          },
        ],
      },
      {
        heading: '2. Dashboard REASON / THESIS Labels',
        description:
          'Generated in bridge/src/agent_pipeline.py. Each SELL order is classified by its source or message field into a clear, readable label in the Orders table.',
        table: {
          headers: ['REASON / THESIS Label', 'Matching Condition (source / message)', 'Trigger Mechanism'],
          rows: [
            [
              'Early Threat Exit by Haziq: Risk mitigated',
              'source == "AGENT_EARLY_EXIT" or message contains "AGENT_EARLY_EXIT" / "Early Threat Exit"',
              'L2 Haziq detects risk on a held position (held_action == "EXIT_REQUEST" / L2_EARLY_EXIT) or /api/trade/exit-request.',
            ],
            [
              'Stop Loss Hit: Position Protected',
              'source == "STOP_LOSS" or message contains "Stop Loss" / "SL"',
              'Triggered by L4 Exit Sentinel hard stop loss or /api/trade/exit-request (reason="STOP_LOSS").',
            ],
            [
              'Take Profit Partial Exit: Target Achieved',
              'source == "TAKE_PROFIT" or message contains "Take Profit" / "TP1" / "TP"',
              'TP1 target reached (50% partial exit) or /api/trade/exit-request (reason="TAKE_PROFIT").',
            ],
            [
              'Manual Liquidation / Portfolio Exit',
              'source == "MANUAL_LIQUIDATION" or message contains "MANUAL_LIQUIDATION"',
              'Manual sell via /api/trade/exit-request (reason="MANUAL_LIQUIDATION").',
            ],
            [
              '<message> or Position Exit (Fallback)',
              'Any other order_side == "SELL" not matching the 4 rules above',
              'Displays the order message if not "OK", otherwise falls back to "Position Exit".',
            ],
          ],
        },
      },
      {
        heading: '3. L4 Exit Sentinel (Automated Price Guards)',
        description:
          'Evaluated automatically in evaluate_exit_sentinel() using live market prices against each held position (both LONG sells and SHORT buy-to-cover exits).',
        bullets: [
          {
            label: 'EXIT_SENTINEL_TP1',
            detail:
              'When current_price >= tp1_price: Mode A (qty >= 2 and fee drag <= 30%) sells 50% partial position (max(1, qty // 2)) and raises Stop Loss to Break-Even. Mode B (qty < 2 or fee drag > 30%) sells 100% (EXIT_SENTINEL_FULL_TARGET).',
          },
          {
            label: 'EXIT_SENTINEL_CHANDELIER_TRAILING',
            detail:
              'Active after TP1 is hit. Trails behind the peak price using 2.0 × ATR (high-water mark minus 2.0 × ATR). When price drops to that floor, sells 100% of remaining shares.',
          },
          {
            label: 'EXIT_SENTINEL_STOP_LOSS',
            detail:
              'Active before TP1 is hit. When current_price <= sl_price (default cost_price - 1.5 × ATR): sells 100% of the position to cap the loss.',
          },
        ],
      },
      {
        heading: '4. Agent Early Exit, Manual Controls & Edge Cases',
        description:
          'Not every exit is caused by hitting a price line. Strategy warnings, manual requests, and optional mode flags also control when positions close.',
        bullets: [
          {
            label: 'L2_EARLY_EXIT / AGENT_EARLY_EXIT',
            detail:
              'During each monitoring cycle, L2 Haziq reviews held positions using live prices and can emit held_action == "EXIT_REQUEST" to exit early.',
          },
          {
            label: 'POST /api/trade/exit-request',
            detail:
              'Manual exit endpoint accepting reason values: AGENT_EARLY_EXIT (default), MANUAL_LIQUIDATION, STOP_LOSS, or TAKE_PROFIT.',
          },
          {
            label: 'Optional Mode Exit Enforcement (default: false)',
            detail:
              'When mode_exit_enforcement_enabled is turned ON, DAY mode enforces a 15:50 NY end-of-day time-exit and SWING mode checks for > 2.5 × ATR volatility surges.',
          },
          {
            label: 'Manual Moomoo Trades Protected (BROKER_IMPORT)',
            detail:
              'By default (EXIT_SENTINEL_INCLUDE_BROKER_IMPORT=false), automated exits ignore trades imported manually from Moomoo so the bot never sells your personal picks unexpectedly.',
          },
          {
            label: 'Order Lifecycle & Fail-Closed Exits',
            detail:
              'Orders move through PENDING → SUBMITTED → FILLED (or CANCELLED / REJECTED / FAILED). If OpenD is offline during an exit request, Bridge returns REJECTED and never fakes a FILLED order.',
          },
        ],
      },
    ],
  },
  {
    id: 'modes-schedules-states',
    title: 'Modes, Schedules & States',
    shortTitle: 'Modes & States',
    subtitle: 'DAY vs SWING & Market Hours',
    badge: 'Schedule',
    badgeColor: 'info',
    summary:
      'US stock markets open and close in New York Eastern Time (America/New_York). To prevent timezone confusion, dashboard timestamps and Telegram alerts display dual MYT | NY time (YYYY-MM-DD HH:mm MYT | YYYY-MM-DD HH:mm NY, with DST handled automatically). The dashboard header shows your active trading mode (for example MODE: DAY (INTRADAY)), live market session, and OpenD health.',
    sections: [
      {
        heading: '1. Trading Modes: DAY (INTRADAY) vs SWING',
        description:
          'Switch modes anytime from the top bar or Settings page. Your choice is saved in screener_config.sqlite and respected by Screener, Bridge, and Hard Rules.',
        table: {
          headers: ['Setting', 'MODE: DAY (INTRADAY)', 'MODE: SWING (MULTI-DAY)'],
          rows: [
            ['Holding Style', 'Same-day trades; no planned overnight hold.', 'Multi-day holds (holding_days >= 1).'],
            ['Risk per Trade (Rule 1)', 'Up to 1.0% hard cap (BridgeConfig.MAX_SINGLE_TRADE_RISK_PCT).', 'Up to 1.0% cap to protect against overnight gaps.'],
            ['Buy Window (Rule 6, NY)', 'Configurable entry_start / entry_cutoff (default 09:45:00 – 14:45:00 ET, range 09:30:00–15:50:00; live capped by day_eod_cutoff - 60m).', '09:30:00 – 15:59:59 ET.'],
            ['Profit Target (TP1 R:R)', 'Min 1:2.0 reward-to-risk.', 'Min 1:3.0 reward-to-risk.'],
            ['PDT Count (< $25k)', 'Counts toward 3 day trades / 5 business days.', 'Overnight holds (holding_days >= 1) are exempt.'],
            ['Optional Time/Vol Exit', '15:50 NY force-exit (when mode flag enabled).', '> 2.5 × ATR surge alert (when mode flag enabled).'],
            ['L0 52W High Floor', 'None by default (set DAY_CLOUD_MIN_PRICE_TO_52W_HIGH to enable).', '-25% (-0.25) from 52-week high.'],
            ['L0 Momentum Min RVOL', '>= 1.50× relative volume.', '>= 1.30× relative volume.'],
            ['L0 Momentum Max Gain', '<= 15.0% (DAY_MOM_MAX_CHANGE_PCT).', '<= 15.0% (SWING_MOM_MAX_CHANGE_PCT).'],
            ['L0 Cluster Diversity Cap', 'Max 2 per sector/theme cluster per lane (MAX_CANDIDATES_PER_CLUSTER).', 'Max 2 per sector/theme cluster per lane (MAX_CANDIDATES_PER_CLUSTER).'],
            ['L0 Volatility Band', '>= 3.0% daily range (no upper cap).', '1.5% – 5.0% daily range.'],
            ['L0 Stage 4 Lane Priority', 'MOMENTUM lane first, then SETUP.', 'SETUP (RS Setup) lane first, then MOMENTUM.'],
            ['L0 Interest Zone Tags', 'INTRADAY_RVOL_SURGE, INTRADAY_GAP_MOMENTUM, INTRADAY_OPENING_RANGE.', 'SMC_ORDER_BLOCK_DEMAND, SWING_CONFLUENCE_SR.'],
            ['Funnel & K-Line Quota Sync', 'Funnel reflects latest completed scan mode (funnel.trading_mode) until next 300s scan; Stage 5 shows shared OpenD 30-day K-Line quota (used/remaining).', 'Same mode-isolated Funnel behavior; Stage 5 shares the same OpenD 30-day K-Line quota (used/remaining).'],
          ],
        },
      },
      {
        heading: '2. US Market States Shown in the Header',
        description:
          'Bridge maps Moomoo’s raw market status codes (cached for 10 seconds) into plain-English header pills.',
        table: {
          headers: ['Raw Moomoo State(s)', 'Header Label', 'Status & What It Means'],
          rows: [
            ['MORNING, AFTERNOON', 'Regular', 'Open — standard US trading session (09:30–16:00 ET). New orders and exits run normally.'],
            ['PRE_MARKET_BEGIN, PRE_MARKET_END', 'Pre-Market', 'Extended — early trading before 09:30 ET. Prices move, but Rule 6 blocks regular DAY/SWING entries.'],
            ['AFTER_HOURS_BEGIN, AFTER_HOURS_END', 'After-Hours', 'Extended — late trading after 16:00 ET. Rule 6 blocks regular entries.'],
            ['OVERNIGHT, NIGHT, NIGHT_OPEN', 'Overnight', 'Extended — overnight session. No regular automated BUY/SELL entries.'],
            ['WAITING_OPEN, AUCTION', 'Waiting Open', 'Closed — opening auction / pre-open pause before the bell.'],
            ['CLOSED, REST, NONE, NIGHT_END', 'Closed', 'Closed — normal overnight close, weekends, and US market holidays.'],
            ['UNAVAILABLE (or unknown)', 'Unavailable', 'Closed — broker status could not be read (usually OpenD disconnected or still starting).'],
          ],
        },
      },
      {
        heading: '3. Automated Background Schedules',
        description:
          'These repeating background jobs keep data fresh without you having to click Refresh.',
        bullets: [
          {
            label: 'Screener Scan Loop (every 300s / 5 min)',
            detail:
              'Scans US stocks and updates the active watchlist. Uses an in-memory exchange cache (EXCHANGE_CACHE_TTL_SECONDS = 3600s / 1 hour) to exclude OTC stocks. If OpenD is offline, it fails closed and reports OPEND_UNAVAILABLE with an empty list instead of guessing. In SWING mode, default baseline schedule is 09:00, 13:00, and 16:30 ET.',
          },
          {
            label: 'Sentinel Heartbeat (every 5s)',
            detail:
              'Bridge writes a live pulse to sentinel_status.json showing status, trading_mode, managed positions, and reconciliation state.',
          },
          {
            label: 'Position Reconciliation Loop (every 60s)',
            detail:
              'Checks broker positions against open stop-loss orders. If an unprotected position is found, it auto-injects an emergency Hard Stop Loss (DAY time-in-force in DAY mode; GTC in SWING mode) and flags > 2.5 × ATR surges.',
          },
          {
            label: 'Agent Pipeline & Exit Sentinel Loop (default 60s, range 10–3600s)',
            detail:
              'Evaluates Exit Sentinel guards and dispatches L1–L4 analysis cycles whenever trading_enabled is ON.',
          },
          {
            label: 'K-Line Subscription Cleanup (every 15s)',
            detail:
              'Releases expired real-time chart subscriptions so you stay under the 15-symbol concurrent cap.',
          },
        ],
      },
    ],
  },
  {
    id: 'system-architecture',
    title: 'System Architecture',
    shortTitle: 'Architecture',
    subtitle: 'Services, Auth, Databases & Themes',
    badge: 'Infra',
    badgeColor: 'secondary',
    summary:
      'Under the hood, Stock Trader is a four-container Docker stack designed for security and clarity. Only the web Dashboard faces the outside world—and Authentik checks your identity at the front door before letting you in.',
    sections: [
      {
        heading: '1. Core Docker Services & Internal Ports',
        description:
          'All four containers communicate over private Docker networking (stock_network).',
        table: {
          headers: ['Service (Container)', 'Tech Stack', 'Network & Role'],
          rows: [
            [
              'OpenD (stock_moomoo_opend)',
              'Moomoo OpenD Linux x86_64',
              'Internal only (11111 API, 22222 Telnet 2FA OTP relay). Never published to the host network.',
            ],
            [
              'Bridge (stock_mcp_bridge)',
              'Python / FastAPI / SQLite',
              'Bound to loopback 127.0.0.1:8005 -> 8000. Runs L1–L4 pipeline, HardRulesEngine, FeeModel, Exit Sentinel, and trade APIs.',
            ],
            [
              'Screener (stock_screener_daemon)',
              'Python / SQLite',
              'Runs L0 market scans, enforces NYSE/NASDAQ/AMEX filters, and tracks 30-day K-Line quota usage.',
            ],
            [
              'Dashboard (stock_trading_dashboard)',
              'React 19 + MUI + Express',
              'Port 3000 via npm_default. Serves the UI, caches quota (30s), proxies /api/* to Bridge, and validates Authentik JWTs.',
            ],
          ],
        },
      },
      {
        heading: '2. Local Data Filing Cabinets (SQLite Tables)',
        description:
          'All persistent state lives in small SQLite databases inside the shared_trading_data Docker volume—no heavy external database server required.',
        table: {
          headers: ['Database File', 'Key Tables', 'What It Stores'],
          rows: [
            ['equity_baseline.sqlite', 'daily_baseline, processed_orders, day_trade_log, intraday_executions', 'Daily 09:30 NY equity baseline, circuit breaker flag, Rule 7 order IDs, and PDT day-trade history.'],
            ['agent_activity.sqlite', 'simulation_cycles, agent_deliberations, paper_orders, exit_sentinel_watermarks, pipeline_candidates', 'Full audit trail of L0–L4 decisions, paper orders, Chandelier trailing highs, and candidate scores.'],
            ['quota_tracker.sqlite', 'kline_quota_history, realtime_subscriptions', 'Rolling 30-day K-Line symbol count (max 100) and live subscription slots (max 15 symbols).'],
            ['screener_config.sqlite', 'screener_config, screener_config_audit', 'Live filter thresholds, trading_mode (DAY/SWING), trading_enabled, pause_buying, and change history.'],
          ],
        },
      },
      {
        heading: '3. Security, Language & Visual Standards',
        description:
          'Per Blueprint v3.9, all dashboard labels, documentation, and agent rationales follow a 100% English-only UI standard.',
        bullets: [
          {
            label: 'Front-Door Login (Authentik JWT)',
            detail:
              'In production, Express checks your Authentik login badge on every page and /api/* call before proxying to Bridge using BRIDGE_SERVICE_TOKEN.',
          },
          {
            label: 'Two-Door Bridge Authentication',
            detail:
              'Bridge accepts only two trusted keys: Authorization: Bearer <PAPERCLIP_BRIDGE_SECRET> (for Paperclip AI agents) and X-Service-Token: Bearer <BRIDGE_SERVICE_TOKEN> (for the Dashboard proxy), plus optional Cloudflare Access RS256 JWT checks (CF_ACCESS_AUD).',
          },
          {
            label: 'Moomoo Dark & Light Theme System',
            detail:
              'Supports Moomoo MUI palette tokens for Dark mode (#121316 app / #1B1D22 cards) and Light mode (#F4F5F7 app / #FFFFFF cards).',
          },
          {
            label: 'Fail-Fast Secrets & Protocol Encryption',
            detail:
              'Bridge refuses to start if PAPERCLIP_BRIDGE_SECRET or BRIDGE_SERVICE_TOKEN is missing, and encrypts OpenD traffic with a 1024-bit RSA key (0600 permissions).',
          },
        ],
      },
      {
        heading: '4. Data Retention Policy & Storage Cleanup',
        description:
          'Configure automated or manual cleanup under Settings & Gateway → Agent Activity Display → Data Retention Policy. Trade records in paper_orders are never deleted.',
        table: {
          headers: ['Setting / Button', 'Default', 'What It Does'],
          rows: [
            ['Activity DB Size (incl. WAL/SHM)', 'Live', 'Total disk usage of agent_activity.sqlite plus its -wal and -shm files.'],
            ['Backup Files', 'Live', 'Count and total size of .bak and .backup files under shared_data.'],
            ['Rows (Delib / Cycles / Orders)', 'Live', 'Current row counts for agent_deliberations, simulation_cycles, and paper_orders.'],
            ['Deliberations Retention (days)', '14 days (1–365)', 'Deletes agent_deliberations rows older than N days unless protected by order_id preservation.'],
            ['Cycles & Backups Retention (days)', '30 days (1–365)', 'Deletes simulation_cycles with no remaining deliberations, and expired .bak/.backup files (when enabled), older than N days.'],
            ['Enable scheduled off-hours cleanup', 'OFF', 'Runs cleanup automatically once per UTC day outside US regular market hours (09:30–16:00 NY).'],
            ['Always preserve deliberations linked to orders (order_id)', 'ON', 'Keeps any deliberation with a non-empty order_id regardless of age to preserve trade audit trails.'],
            ['Prune expired backup files (.bak / .backup)', 'OFF', 'Permanently removes .bak / .backup files in shared_data older than the Cycles & Backups retention window.'],
            ['Save Policy / Preview / Run Cleanup Now', 'Actions', 'Save persists to screener_config.sqlite. Preview is a read-only dry-run. Run Cleanup Now deletes eligible rows and runs a guarded VACUUM (skipped if 0 deletions, active cycle, or busy DB).'],
          ],
        },
      },
    ],
  },
  {
    id: 'troubleshooting-fail-safes',
    title: 'Troubleshooting & Fail-Safes',
    shortTitle: 'Troubleshooting',
    subtitle: 'What To Do If Something Goes Wrong',
    badge: 'Help',
    badgeColor: 'error',
    summary:
      'When anything unusual happens—like a dropped broker link or an expired verification code—Stock Trader is designed to fail safely instead of guessing or placing blind trades. Use this plain-English checklist to diagnose and recover from the dashboard.',
    sections: [
      {
        heading: '1. Quick Fix Guide for Common Issues',
        description:
          'Start with the header status pills (OpenD status and Market status), then check the OpenD, Quota, or Logs pages.',
        table: {
          headers: ['Symptom / Alert', 'What Happened Behind the Scenes', 'How To Check & Fix'],
          rows: [
            [
              'OpenD: DISCONNECTED',
              'The private link between Bridge and Moomoo dropped, or the OpenD container restarted.',
              'Open the OpenD page, check container status, and click Reconnect / Sign In. While disconnected, no new broker orders are sent.',
            ],
            [
              'OpenD: WAIT_LOGIN / WAIT_OTP',
              'Moomoo requires a fresh sign-in or a 2FA verification code (OTP) sent to your phone/device.',
              'Go to the OpenD page and submit the latest OTP code. It passes privately over internal port 22222 to unlock the session.',
            ],
            [
              'K-Line Quota at 100/100',
              'You hit the rolling 30-day allowance of 100 unique symbols for historical candle data.',
              'Open the Quota page to see which symbols expire soonest. Old symbols drop off automatically after 30 days; existing symbols keep working.',
            ],
            [
              'OpenD Log Shows Quota 100, Dashboard Shows Lower (e.g., 84 Left)',
              'The OpenD startup log ("User Quota: Subscription Quota: 100, Historical Candlestick Quota: 100") prints your account’s total maximum limits, while the Dashboard reads real-time remaining 30-day K-Line quota via get_history_kl_quota(get_detail=True) (e.g., 100 total - 16 used = 84 left).',
              'This is expected behavior and no fix is needed. Open the Quota page if you want to inspect the active symbols currently using the 30-day allowance.',
            ],
            [
              'Orders Blocked (HTTP 422 / 409 / 503)',
              'One of the Danial Risk Audit checks stopped the order (e.g., outside OpenD session hours, < $5 stock, > 5% daily loss, duplicate order ID, fee drag, or unverified equity).',
              'Check the Logs page or Agents page for the exact rule code (RULE_1 through RULE_8) or Danial Risk Audit check name explaining why the safety gate triggered.',
            ],
            [
              'API / Dashboard Shows 502 or Unavailable',
              'The Dashboard could not reach Bridge (usually during a quick restart or network hiccup).',
              'Wait 10–15 seconds and refresh. Trading guards inside Bridge and OpenD keep running independently during Dashboard restarts.',
            ],
          ],
        },
      },
      {
        heading: '2. Understanding OpenD Connection States',
        description:
          'Bridge reports the exact OpenD lifecycle stage so you always know whether the broker gateway is ready.',
        bullets: [
          {
            label: 'IDLE → WAIT_LOGIN',
            detail:
              'OpenD is running and waiting for account credentials before it can reach Moomoo servers.',
          },
          {
            label: 'WAIT_OTP (2FA Challenge)',
            detail:
              'Credentials were accepted, and Moomoo is waiting for your one-time phone/device code.',
          },
          {
            label: 'CONNECTED',
            detail:
              'Healthy and ready. Quotes, portfolio balances, Exit Sentinel checks, and simulated orders can flow normally.',
          },
          {
            label: 'DISCONNECTED',
            detail:
              'Link lost. Kill Switch reports KILL_SWITCH_LOCAL_ONLY (halts local orders honestly and warns that remote broker orders were not cancelled).',
          },
        ],
      },
      {
        heading: '3. Emergency Fail-Safes',
        description:
          'When you need to stop everything fast, use these built-in safety stops.',
        bullets: [
          {
            label: 'Pause Buying vs Trading Off',
            detail:
              'Use Pause Buying to stop new purchases while letting Exit Sentinel protect open positions. Turn Trading Off (trading_enabled=false) to pause the entire automated loop.',
          },
          {
            label: 'Kill Switch (Rule 8)',
            detail:
              'Cancels all open orders and liquidates positions in under 3.0 seconds when OpenD is CONNECTED.',
          },
          {
            label: 'Verify in Logs',
            detail:
              'Use the System Logs page to inspect container logs (OpenD, Bridge, Screener, Dashboard) and confirm every recovery action completed cleanly.',
          },
        ],
      },
    ],
  },
];

const TOPIC_ICONS = {
  'system-overview': <HubIcon fontSize="small" />,
  'agent-pipeline': <PsychologyIcon fontSize="small" />,
  'trading-hard-rules': <GavelIcon fontSize="small" />,
  'fee-model': <ReceiptLongIcon fontSize="small" />,
  'portfolio-pnl-cost-basis': <AccountBalanceWalletIcon fontSize="small" />,
  'exit-sell-types': <ExitToAppIcon fontSize="small" />,
  'modes-schedules-states': <ScheduleIcon fontSize="small" />,
  'system-architecture': <DnsIcon fontSize="small" />,
  'troubleshooting-fail-safes': <BuildCircleIcon fontSize="small" />,
};

export function resolveTopicFromHash(hashString, topics = DOC_TOPICS) {
  if (!topics || topics.length === 0) return null;
  if (!hashString || typeof hashString !== 'string') return topics[0].id;
  const queryIndex = hashString.indexOf('?');
  if (queryIndex === -1) return topics[0].id;
  const params = new URLSearchParams(hashString.slice(queryIndex + 1));
  const requested = (params.get('topic') || '').trim().toLowerCase();
  const matched = topics.find((t) => t.id === requested);
  return matched ? matched.id : topics[0].id;
}

export function extractSnippet(text, queryLower, maxLen = 72) {
  if (!text || typeof text !== 'string') return '';
  if (text.length <= maxLen) return text;
  const idx = text.toLowerCase().indexOf(queryLower);
  if (idx === -1) return `${text.slice(0, maxLen - 3)}...`;
  const start = Math.max(0, idx - 20);
  const end = Math.min(text.length, start + maxLen);
  const prefix = start > 0 ? '...' : '';
  const suffix = end < text.length ? '...' : '';
  return `${prefix}${text.slice(start, end)}${suffix}`;
}

export function searchDocTopics(topics, query) {
  if (!Array.isArray(topics) || topics.length === 0) return [];
  const q = typeof query === 'string' ? query.trim().toLowerCase() : '';
  if (!q) {
    return topics.map((topic) => ({ topic, snippet: null }));
  }

  const results = [];
  for (const topic of topics) {
    const candidates = [topic.title, topic.subtitle, topic.badge, topic.summary];
    if (Array.isArray(topic.sections)) {
      for (const section of topic.sections) {
        candidates.push(section.heading, section.description);
        if (section.table) {
          if (Array.isArray(section.table.headers)) {
            candidates.push(...section.table.headers);
          }
          if (Array.isArray(section.table.rows)) {
            for (const row of section.table.rows) {
              if (Array.isArray(row)) candidates.push(...row);
            }
          }
        }
        if (section.flowchart) {
          if (section.flowchart.title) candidates.push(section.flowchart.title);
          if (Array.isArray(section.flowchart.steps)) {
            for (const step of section.flowchart.steps) {
              candidates.push(step.badge, step.label, step.detail);
            }
          }
          if (Array.isArray(section.flowchart.branches)) {
            for (const br of section.flowchart.branches) {
              candidates.push(br.badge, br.label, br.detail);
            }
          }
        }
        if (Array.isArray(section.bullets)) {
          for (const bullet of section.bullets) {
            candidates.push(bullet.label, bullet.detail);
          }
        }
      }
    }

    const matchedText = candidates.find(
      (text) => typeof text === 'string' && text.toLowerCase().includes(q)
    );
    if (matchedText) {
      results.push({
        topic,
        snippet: extractSnippet(matchedText, q),
      });
    }
  }
  return results;
}

export function DocumentationPage() {
  const theme = useTheme();
  const [mobileTopicsOpen, setMobileTopicsOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [activeTopicId, setActiveTopicId] = useState(() => {
    if (typeof window === 'undefined') return DOC_TOPICS[0].id;
    return resolveTopicFromHash(window.location.hash, DOC_TOPICS);
  });

  useEffect(() => {
    const handleHashChange = () => {
      const resolved = resolveTopicFromHash(window.location.hash, DOC_TOPICS);
      if (resolved) setActiveTopicId(resolved);
    };
    if (typeof window !== 'undefined') {
      window.addEventListener('hashchange', handleHashChange);
      return () => window.removeEventListener('hashchange', handleHashChange);
    }
  }, []);

  const handleSelectTopic = (topicId) => {
    setActiveTopicId(topicId);
    setMobileTopicsOpen(false);
    if (typeof window !== 'undefined') {
      const targetHash = `#/docs?topic=${topicId}`;
      if (window.location.hash !== targetHash) {
        window.location.hash = targetHash;
      }
    }
  };

  const handleClearSearch = () => {
    setSearchQuery('');
  };

  const trimmedQuery = searchQuery.trim();
  const filteredResults = searchDocTopics(DOC_TOPICS, searchQuery);

  const activeIndex = Math.max(
    0,
    DOC_TOPICS.findIndex((t) => t.id === activeTopicId)
  );
  const activeTopic = DOC_TOPICS[activeIndex] || DOC_TOPICS[0];
  const prevTopic = activeIndex > 0 ? DOC_TOPICS[activeIndex - 1] : null;
  const nextTopic = activeIndex < DOC_TOPICS.length - 1 ? DOC_TOPICS[activeIndex + 1] : null;

  const renderSearchInput = (inputId, clearBtnId) => (
    <TextField
      id={inputId}
      size="small"
      fullWidth
      placeholder="Search docs..."
      value={searchQuery}
      onChange={(e) => setSearchQuery(e.target.value)}
      inputProps={{ 'aria-label': 'Search documentation' }}
      InputProps={{
        startAdornment: (
          <InputAdornment position="start">
            <SearchIcon fontSize="small" color="action" />
          </InputAdornment>
        ),
        endAdornment: searchQuery ? (
          <InputAdornment position="end">
            <IconButton
              id={clearBtnId}
              size="small"
              aria-label="Clear search"
              onClick={handleClearSearch}
              edge="end"
            >
              <ClearIcon fontSize="small" />
            </IconButton>
          </InputAdornment>
        ) : null,
      }}
    />
  );

  const topicSidebarList = (
    <List sx={{ p: 1 }} aria-label="Documentation topics">
      {filteredResults.length === 0 ? (
        <Box sx={{ p: 1.5, textAlign: 'center' }}>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            No topics match &ldquo;{trimmedQuery}&rdquo;.
          </Typography>
          <Button size="small" variant="outlined" onClick={handleClearSearch}>
            Clear search
          </Button>
        </Box>
      ) : (
        filteredResults.map(({ topic, snippet }) => {
          const isSelected = topic.id === activeTopic.id;
          return (
            <ListItem key={topic.id} disablePadding sx={{ mb: 0.5 }}>
              <ListItemButton
                id={`doc-topic-${topic.id}`}
                selected={isSelected}
                onClick={() => handleSelectTopic(topic.id)}
                sx={{
                  borderRadius: '8px',
                  py: 1,
                  px: 1.5,
                  backgroundColor: isSelected ? sneatTokens.primary.soft : 'transparent',
                  color: isSelected ? sneatTokens.primary.main : 'text.primary',
                  '&.Mui-selected': {
                    backgroundColor: sneatTokens.primary.soft,
                    color: sneatTokens.primary.main,
                  },
                  '&.Mui-selected:hover': {
                    backgroundColor: sneatTokens.primary.soft,
                  },
                }}
              >
                <ListItemIcon
                  sx={{
                    minWidth: 32,
                    color: isSelected ? sneatTokens.primary.main : 'text.secondary',
                  }}
                >
                  {TOPIC_ICONS[topic.id] || <MenuBookIcon fontSize="small" />}
                </ListItemIcon>
                <ListItemText
                  primary={topic.title}
                  secondary={snippet || topic.subtitle}
                  primaryTypographyProps={{
                    fontSize: '0.875rem',
                    fontWeight: isSelected ? 600 : 500,
                  }}
                  secondaryTypographyProps={{
                    fontSize: '0.72rem',
                    color: isSelected ? sneatTokens.primary.main : 'text.secondary',
                    sx: snippet
                      ? {
                          display: '-webkit-box',
                          WebkitLineClamp: 2,
                          WebkitBoxOrient: 'vertical',
                          overflow: 'hidden',
                        }
                      : undefined,
                  }}
                />
              </ListItemButton>
            </ListItem>
          );
        })
      )}
    </List>
  );

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
      {/* Mobile Topic Bar */}
      <Paper
        elevation={0}
        sx={{
          display: { xs: 'flex', md: 'none' },
          flexDirection: 'column',
          gap: 1.25,
          p: 1.5,
          border: `1px solid ${theme.palette.divider}`,
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <MenuBookIcon color="primary" fontSize="small" />
            <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
              Topics{trimmedQuery ? ` (${filteredResults.length})` : ''}
            </Typography>
          </Box>
          <Button
            id="doc-mobile-topics-btn"
            size="small"
            variant="outlined"
            startIcon={<MenuOpenIcon />}
            onClick={() => setMobileTopicsOpen(true)}
          >
            All Topics
          </Button>
        </Box>
        {renderSearchInput('doc-search-mobile', 'doc-search-clear-mobile')}
        {filteredResults.length > 0 && (
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
            {filteredResults.map(({ topic }) => {
              const isSelected = topic.id === activeTopic.id;
              return (
                <Chip
                  key={topic.id}
                  id={`doc-mobile-chip-${topic.id}`}
                  label={topic.shortTitle}
                  size="small"
                  clickable
                  onClick={() => handleSelectTopic(topic.id)}
                  color={isSelected ? 'primary' : 'default'}
                  variant={isSelected ? 'filled' : 'outlined'}
                  sx={{ fontWeight: isSelected ? 600 : 500 }}
                />
              );
            })}
          </Box>
        )}
      </Paper>

      {/* Mobile Topics Drawer */}
      <Drawer
        anchor="right"
        open={mobileTopicsOpen}
        onClose={() => setMobileTopicsOpen(false)}
        sx={{
          display: { xs: 'block', md: 'none' },
          '& .MuiDrawer-paper': {
            width: 280,
            backgroundColor: 'background.paper',
          },
        }}
      >
        <Box sx={{ p: 2, display: 'flex', alignItems: 'center', gap: 1 }}>
          <MenuBookIcon color="primary" fontSize="small" />
          <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
            Documentation Topics
          </Typography>
        </Box>
        <Box sx={{ px: 1.5, pb: 1.5 }}>
          {renderSearchInput('doc-search-drawer', 'doc-search-clear-drawer')}
        </Box>
        <Divider />
        {topicSidebarList}
      </Drawer>

      {/* Desktop Two-Column Layout */}
      <Box
        sx={{
          display: 'flex',
          alignItems: 'flex-start',
          gap: 3,
        }}
      >
        {/* Sticky Topic Sidebar (Desktop) */}
        <Paper
          component="aside"
          aria-label="Documentation sidebar navigation"
          elevation={0}
          sx={{
            display: { xs: 'none', md: 'block' },
            width: 260,
            flexShrink: 0,
            position: 'sticky',
            top: 84,
            border: `1px solid ${theme.palette.divider}`,
          }}
        >
          <Box sx={{ px: 2, py: 1.75, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <MenuBookIcon color="primary" fontSize="small" />
              <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                Topics
              </Typography>
            </Box>
            {trimmedQuery && (
              <Typography id="doc-search-count" variant="caption" color="text.secondary">
                {filteredResults.length}/{DOC_TOPICS.length}
              </Typography>
            )}
          </Box>
          <Box sx={{ px: 1.5, pb: 1.5 }}>
            {renderSearchInput('doc-search-desktop', 'doc-search-clear-desktop')}
          </Box>
          <Divider />
          {topicSidebarList}
        </Paper>

        {/* Main Documentation Content */}
        <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2.5 }}>
          {filteredResults.length === 0 ? (
            <Paper
              elevation={0}
              sx={{
                p: { xs: 2, sm: 3 },
                border: `1px solid ${theme.palette.divider}`,
              }}
            >
              <Alert
                id="doc-search-empty"
                severity="info"
                action={
                  <Button
                    id="doc-search-empty-clear"
                    color="inherit"
                    size="small"
                    onClick={handleClearSearch}
                  >
                    Clear search
                  </Button>
                }
              >
                No documentation topics match &ldquo;{trimmedQuery}&rdquo;.
              </Alert>
            </Paper>
          ) : (
            <Paper
              elevation={0}
              sx={{
                p: { xs: 2, sm: 3 },
                border: `1px solid ${theme.palette.divider}`,
              }}
            >
              <Box
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 1,
                  mb: 1.5,
                }}
              >
                <Typography id="doc-active-title" variant="h4" sx={{ fontWeight: 700 }}>
                  {activeTopic.title}
                </Typography>
                <Chip
                  label={activeTopic.badge}
                  color={activeTopic.badgeColor}
                  size="small"
                  sx={{ fontWeight: 600 }}
                />
              </Box>
              <Alert severity="info" variant="outlined" sx={{ mb: 3 }}>
                {activeTopic.summary}
              </Alert>

              <Stack spacing={3}>
                {activeTopic.sections.map((section, idx) => (
                  <Box key={section.heading}>
                    {idx > 0 && <Divider sx={{ mb: 2.5 }} />}
                    <Typography variant="h6" sx={{ fontWeight: 700, mb: 0.75 }}>
                      {section.heading}
                    </Typography>
                    <Typography variant="body2" sx={{ color: 'text.secondary', mb: 1.75 }}>
                      {section.description}
                    </Typography>

                    {section.flowchart && (
                      <DocFlowchart
                        flowchart={section.flowchart}
                        theme={theme}
                        onSelectTopic={handleSelectTopic}
                      />
                    )}

                    {section.table && (
                      <TableContainer
                        component={Paper}
                        variant="outlined"
                        sx={{ overflowX: 'auto', backgroundColor: 'background.default' }}
                      >
                        <Table size="small" sx={{ minWidth: { xs: 540, sm: 'auto' } }}>
                          <TableHead>
                            <TableRow>
                              {section.table.headers.map((header) => (
                                <TableCell key={header} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                                  {header}
                                </TableCell>
                              ))}
                            </TableRow>
                          </TableHead>
                          <TableBody>
                            {section.table.rows.map((row, rIdx) => (
                              <TableRow key={rIdx} hover>
                                {row.map((cell, cIdx) => (
                                  <TableCell
                                    key={cIdx}
                                    sx={{
                                      fontWeight: cIdx === 0 ? 600 : 400,
                                      fontSize: '0.84rem',
                                      verticalAlign: 'top',
                                      lineHeight: 1.5,
                                    }}
                                  >
                                    {cell}
                                  </TableCell>
                                ))}
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      </TableContainer>
                    )}

                    {section.bullets && (
                      <Stack spacing={1.25}>
                        {section.bullets.map((item) => (
                          <Paper
                            key={item.label}
                            variant="outlined"
                            sx={{ p: 1.5, backgroundColor: 'background.default' }}
                          >
                            <Typography variant="subtitle2" sx={{ fontWeight: 700, color: 'primary.main' }}>
                              {item.label}
                            </Typography>
                            <Typography variant="body2" sx={{ color: 'text.primary', mt: 0.25 }}>
                              {item.detail}
                            </Typography>
                          </Paper>
                        ))}
                      </Stack>
                    )}
                  </Box>
                ))}
              </Stack>

              {/* Topic Footer Navigation */}
              <Divider sx={{ my: 3 }} />
              <Box
                sx={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  flexWrap: 'wrap',
                  gap: 1.5,
                }}
              >
                {prevTopic ? (
                  <Button
                    id="doc-prev-topic"
                    variant="outlined"
                    startIcon={<ArrowBackIcon />}
                    onClick={() => handleSelectTopic(prevTopic.id)}
                  >
                    {prevTopic.title}
                  </Button>
                ) : (
                  <Box />
                )}
                {nextTopic && (
                  <Button
                    id="doc-next-topic"
                    variant="contained"
                    endIcon={<ArrowForwardIcon />}
                    onClick={() => handleSelectTopic(nextTopic.id)}
                  >
                    {nextTopic.title}
                  </Button>
                )}
              </Box>
            </Paper>
          )}
        </Box>
      </Box>
    </Box>
  );
}

function evaluateTp1Scenario({ price, qty, postTp1, dayEodExit }) {
  const entry = 100.0;
  const sl = 97.0;
  const tp1 = 106.0;
  const atr = 1.5;
  const peak = Math.max(tp1, price + (postTp1 ? 3.0 : 0));
  const trailingFloor = Math.max(entry, Number((peak - 2.0 * atr).toFixed(2)));
  const beSl = qty >= 10 ? 100.42 : 102.05;

  if (dayEodExit) {
    return {
      branchId: 'tp1-no',
      color: 'warning',
      label: 'DAY TIME-EXIT (15:50 NY)',
      outcome: `Sells ${qty} of ${qty} shares`,
      remaining: 0,
      floor: 'N/A (clock-based)',
      summary:
        'When mode_exit_enforcement_enabled is ON in DAY mode, the bot closes the position at 15:50 America/New_York even if TP1 was never reached.',
    };
  }
  if (postTp1) {
    const activeFloor = Math.max(beSl, trailingFloor);
    const hit = price <= activeFloor;
    return {
      branchId: 'tp1-yes',
      color: hit ? 'success' : 'info',
      label: hit ? 'EXIT_SENTINEL_CHANDELIER_TRAILING' : 'POST-TP1 TRAILING ACTIVE',
      outcome: hit ? `Sells remaining ${Math.max(1, qty - Math.floor(qty / 2))} shares` : 'Holds remaining 50% shares',
      remaining: hit ? 0 : Math.max(1, qty - Math.floor(qty / 2)),
      floor: `$${activeFloor.toFixed(2)} (max of BE / HWM − 2×ATR)`,
      summary: hit
        ? `Price pulled back to $${price.toFixed(2)}, touching the Chandelier floor ($${activeFloor.toFixed(2)}). Exit Sentinel closes the remaining shares and clears the watermark.`
        : `TP1 already banked 50%. The remaining shares stay open while the Chandelier Trailing floor follows peak price ($${peak.toFixed(2)} − $3.00 = $${trailingFloor.toFixed(2)}).`,
    };
  }
  if (price <= sl) {
    return {
      branchId: 'tp1-no',
      color: 'error',
      label: 'EXIT_SENTINEL_STOP_LOSS',
      outcome: `Sells ${qty} of ${qty} shares`,
      remaining: 0,
      floor: `$${sl.toFixed(2)} (1.5 × ATR below entry)`,
      summary: `Price dropped to $${price.toFixed(2)} (at or below SL $${sl.toFixed(2)}) before reaching TP1. Exit Sentinel sells 100% immediately to cap the loss.`,
    };
  }
  if (price >= tp1) {
    const tpQty = Math.floor(qty / 2);
    const isModeA = qty >= 2 && tpQty >= 1;
    if (!isModeA) {
      return {
        branchId: 'tp1-yes',
        color: 'success',
        label: 'EXIT_SENTINEL_FULL_TARGET',
        outcome: `Sells ${qty} of ${qty} shares (Mode B)`,
        remaining: 0,
        floor: 'Position closed',
        summary: `Price hit $${price.toFixed(2)} (>= TP1 $${tp1.toFixed(2)}). Because you only hold 1 share (cannot split cleanly), Mode B sells 100% at TP1.`,
      };
    }
    return {
      branchId: 'tp1-yes',
      color: 'success',
      label: 'EXIT_SENTINEL_TP1',
      outcome: `Sells ${tpQty} of ${qty} shares (Mode A, 50%)`,
      remaining: qty - tpQty,
      floor: `$${beSl.toFixed(2)} (fee-aware Break-Even)`,
      summary: `Price hit $${price.toFixed(2)} (>= TP1 $${tp1.toFixed(2)}). Mode A banks 50% (${tpQty} shares), raises Stop Loss on the remaining ${qty - tpQty} shares to Break-Even (~$${beSl.toFixed(2)}), and enables Chandelier Trailing (2.0 × ATR).`,
    };
  }
  return {
    branchId: 'tp1-no',
    color: 'info',
    label: 'HOLD',
    outcome: 'Sells 0 shares',
    remaining: qty,
    floor: `$${sl.toFixed(2)} (active SL)`,
    summary: `Price ($${price.toFixed(2)}) is between Stop Loss ($${sl.toFixed(2)}) and TP1 ($${tp1.toFixed(2)}). Exit Sentinel keeps holding and checks again every cycle (default 60s).`,
  };
}

function Tp1Simulator({ onBranchChange }) {
  const [price, setPrice] = useState(106.0);
  const [qty, setQty] = useState(10);
  const [postTp1, setPostTp1] = useState(false);
  const [dayEodExit, setDayEodExit] = useState(false);

  const presets = [
    { id: 'hold', label: 'Between SL & TP1', price: 101.8, qty: 10, postTp1: false, dayEodExit: false },
    { id: 'mode-a', label: 'Hits TP1 (10 sh)', price: 106.0, qty: 10, postTp1: false, dayEodExit: false },
    { id: 'mode-b', label: 'Hits TP1 (1 sh)', price: 106.0, qty: 1, postTp1: false, dayEodExit: false },
    { id: 'trail', label: 'Post-TP1 Pullback', price: 106.5, qty: 10, postTp1: true, dayEodExit: false },
    { id: 'sl', label: 'Drops to SL', price: 97.0, qty: 10, postTp1: false, dayEodExit: false },
    { id: 'eod', label: '15:50 NY Exit', price: 100.8, qty: 10, postTp1: false, dayEodExit: true },
  ];

  const sim = evaluateTp1Scenario({ price, qty, postTp1, dayEodExit });

  useEffect(() => {
    if (typeof onBranchChange === 'function') {
      onBranchChange(sim.branchId);
    }
  }, [sim.branchId, onBranchChange]);

  const applyPreset = (pr) => {
    setPrice(pr.price);
    setQty(pr.qty);
    setPostTp1(pr.postTp1);
    setDayEodExit(pr.dayEodExit);
  };

  return (
    <Paper
      id="tp1-simulator"
      variant="outlined"
      sx={{ p: { xs: 1.5, sm: 2 }, mt: 2, backgroundColor: 'background.paper' }}
    >
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1, mb: 1.25 }}>
        <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
          Interactive TP1 Scenario Simulator (Entry $100.00 • SL $97.00 • TP1 $106.00)
        </Typography>
        <SegmentedTabs
          ariaLabel="Position share size"
          size="sm"
          value={qty}
          onChange={(val) => {
            setQty(val);
            if (val === 1) setPostTp1(false);
            setDayEodExit(false);
          }}
          options={[
            { value: 1, id: 'tp1-qty-1', label: '1 share', color: 'neutral' },
            { value: 10, id: 'tp1-qty-10', label: '10 shares', color: 'neutral' },
          ]}
        />
      </Box>

      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75, mb: 1.5 }}>
        {presets.map((pr) => (
          <Chip
            key={pr.id}
            id={`tp1-preset-${pr.id}`}
            label={pr.label}
            size="small"
            clickable
            variant={price === pr.price && qty === pr.qty && postTp1 === pr.postTp1 && dayEodExit === pr.dayEodExit ? 'filled' : 'outlined'}
            color={price === pr.price && qty === pr.qty && postTp1 === pr.postTp1 && dayEodExit === pr.dayEodExit ? 'primary' : 'default'}
            onClick={() => applyPreset(pr)}
          />
        ))}
      </Box>

      <Box sx={{ px: 1, mb: 1.5 }}>
        <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600 }}>
          Simulated Market Price: <strong>${price.toFixed(2)}</strong>
          {postTp1 ? ' (after TP1 already hit)' : ''}
        </Typography>
        <Slider
          id="tp1-price-slider"
          value={price}
          min={95}
          max={112}
          step={0.1}
          disabled={dayEodExit}
          onChange={(_, val) => setPrice(Number(val))}
          valueLabelDisplay="auto"
          valueLabelFormat={(v) => `$${v.toFixed(2)}`}
          marks={[
            { value: 97, label: 'SL $97' },
            { value: 100, label: 'Entry $100' },
            { value: 106.0, label: 'TP1 $106.0' },
          ]}
        />
      </Box>

      <Alert id="tp1-sim-result" severity={sim.color === 'error' ? 'error' : sim.color === 'success' ? 'success' : sim.color === 'warning' ? 'warning' : 'info'} variant="outlined">
        <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
          {sim.label} — {sim.outcome}
        </Typography>
        <Typography variant="body2" sx={{ mt: 0.25 }}>
          {sim.summary}
        </Typography>
        <Typography variant="caption" sx={{ display: 'block', mt: 0.5, color: 'text.secondary' }}>
          Remaining shares: <strong>{sim.remaining}</strong> • Active floor: <strong>{sim.floor}</strong>
        </Typography>
      </Alert>
    </Paper>
  );
}

function DocFlowchart({ flowchart, theme, onSelectTopic }) {
  const [selectedKey, setSelectedKey] = useState(null);
  const [activeStepIdx, setActiveStepIdx] = useState(0);
  const [highlightedBranchId, setHighlightedBranchId] = useState(null);

  if (!flowchart) return null;
  const steps = Array.isArray(flowchart.steps) ? flowchart.steps : [];
  const branches = Array.isArray(flowchart.branches) ? flowchart.branches : [];

  const allNodes = [
    ...steps.map((s, idx) => ({ ...s, _key: `step-${idx}`, _stepIdx: idx })),
    ...branches.map((b, idx) => ({ ...b, _key: `branch-${idx}` })),
  ];
  const activeNode = allNodes.find((n) => n._key === selectedKey)
    || (flowchart.interactiveStepper ? allNodes[activeStepIdx] : null);

  const handleStepSelect = (idx) => {
    setActiveStepIdx(idx);
    setSelectedKey(`step-${idx}`);
  };

  return (
    <Paper
      className="doc-flowchart"
      variant="outlined"
      sx={{
        p: { xs: 1.5, sm: 2 },
        mb: 2,
        backgroundColor: 'background.default',
        borderStyle: 'dashed',
      }}
    >
      {flowchart.title && (
        <Typography
          variant="caption"
          sx={{
            display: 'block',
            fontWeight: 700,
            textTransform: 'uppercase',
            letterSpacing: '0.06em',
            color: 'text.secondary',
            mb: 1.5,
            textAlign: 'center',
          }}
        >
          {flowchart.title}
        </Typography>
      )}

      {flowchart.interactiveStepper && steps.length > 0 && (
        <Box
          id="doc-buy-sell-stepper"
          sx={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 1,
            mb: 1.5,
            p: 1,
            borderRadius: '8px',
            backgroundColor: 'background.paper',
            border: `1px solid ${theme.palette.divider}`,
          }}
        >
          <Button
            id="doc-stepper-prev"
            size="small"
            variant="outlined"
            startIcon={<ArrowBackIcon />}
            disabled={activeStepIdx <= 0}
            onClick={() => handleStepSelect(Math.max(0, activeStepIdx - 1))}
          >
            Prev
          </Button>
          <Typography variant="caption" sx={{ fontWeight: 700 }}>
            Guided Trade Walkthrough: Step {activeStepIdx + 1} / {steps.length} — {steps[activeStepIdx]?.badge}
          </Typography>
          <Button
            id="doc-stepper-next"
            size="small"
            variant="contained"
            endIcon={<ArrowForwardIcon />}
            disabled={activeStepIdx >= steps.length - 1}
            onClick={() => handleStepSelect(Math.min(steps.length - 1, activeStepIdx + 1))}
          >
            Next
          </Button>
        </Box>
      )}

      {steps.length > 0 && (
        <Box
          sx={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'stretch',
            maxWidth: 680,
            mx: 'auto',
          }}
        >
          {steps.map((step, sIdx) => {
            const nodeKey = `step-${sIdx}`;
            const isActive = flowchart.interactiveStepper
              ? sIdx === activeStepIdx
              : selectedKey === nodeKey;
            return (
              <React.Fragment key={step.label}>
                <Paper
                  role="button"
                  tabIndex={0}
                  onClick={() => handleStepSelect(sIdx)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      handleStepSelect(sIdx);
                    }
                  }}
                  variant="outlined"
                  sx={{
                    p: 1.25,
                    pl: isActive ? '16px' : '14px',
                    position: 'relative',
                    overflow: 'hidden',
                    borderRadius: '0 8px 8px 0',
                    borderLeft: 'none',
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: { xs: 'flex-start', sm: 'center' },
                    flexDirection: { xs: 'column', sm: 'row' },
                    gap: 1.25,
                    backgroundColor: isActive ? sneatTokens.primary.soft : 'background.paper',
                    borderColor: isActive
                      ? sneatTokens.primary.main
                      : theme.palette[step.color]?.main || theme.palette.divider,
                    transition: 'background-color 0.15s ease, border-color 0.15s ease',
                    '&::before': {
                      content: '""',
                      position: 'absolute',
                      top: 0,
                      bottom: 0,
                      left: 0,
                      width: isActive ? 6 : 4,
                      backgroundColor: isActive
                        ? sneatTokens.primary.main
                        : theme.palette[step.color]?.main || theme.palette.divider,
                      transition: 'background-color 0.15s ease',
                    },
                    '&:hover': {
                      borderColor: sneatTokens.primary.main,
                      '&::before': { backgroundColor: sneatTokens.primary.main },
                    },
                  }}
                >
                  <Chip
                    label={step.badge}
                    color={step.color || 'primary'}
                    size="small"
                    sx={{ fontWeight: 700, minWidth: 96, flexShrink: 0 }}
                  />
                  <Box sx={{ minWidth: 0 }}>
                    <Typography variant="subtitle2" sx={{ fontWeight: 700, lineHeight: 1.3 }}>
                      {step.label}
                    </Typography>
                    <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', mt: 0.25 }}>
                      {step.detail}
                    </Typography>
                  </Box>
                </Paper>
                {(sIdx < steps.length - 1 || branches.length > 0) && (
                  <Box sx={{ display: 'flex', justifyContent: 'center', py: 0.5, color: 'text.secondary' }}>
                    <ArrowDownwardIcon fontSize="small" />
                  </Box>
                )}
              </React.Fragment>
            );
          })}
        </Box>
      )}

      {branches.length > 0 && (
        <Box
          sx={{
            display: 'grid',
            gridTemplateColumns: { xs: '1fr', md: `repeat(${branches.length}, minmax(0, 1fr))` },
            gap: 1.5,
          }}
        >
          {branches.map((br, bIdx) => {
            const nodeKey = `branch-${bIdx}`;
            const isHighlighted = (br.id && br.id === highlightedBranchId) || selectedKey === nodeKey;
            return (
              <Paper
                key={br.label}
                role="button"
                tabIndex={0}
                onClick={() => setSelectedKey(selectedKey === nodeKey ? null : nodeKey)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    setSelectedKey(selectedKey === nodeKey ? null : nodeKey);
                  }
                }}
                variant="outlined"
                sx={{
                  p: 1.5,
                  cursor: 'pointer',
                  backgroundColor: isHighlighted ? sneatTokens.primary.soft : 'background.paper',
                  borderColor: isHighlighted
                    ? sneatTokens.primary.main
                    : theme.palette[br.color]?.main || theme.palette.divider,
                  borderTopWidth: isHighlighted ? 6 : 4,
                  opacity: highlightedBranchId && br.id && br.id !== highlightedBranchId ? 0.55 : 1,
                  transition: 'all 0.15s ease',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 0.75,
                  '&:hover': { borderColor: sneatTokens.primary.main, opacity: 1 },
                }}
              >
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                  <Chip label={br.badge} color={br.color || 'primary'} size="small" sx={{ fontWeight: 700 }} />
                  {br.id && br.id === highlightedBranchId && (
                    <Chip label="ACTIVE PATH" color="primary" size="small" variant="outlined" sx={{ fontWeight: 700 }} />
                  )}
                </Box>
                <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
                  {br.label}
                </Typography>
                <Typography
                  variant="caption"
                  sx={{ color: 'text.primary', whiteSpace: 'pre-line', lineHeight: 1.55 }}
                >
                  {br.detail}
                </Typography>
              </Paper>
            );
          })}
        </Box>
      )}

      {activeNode && activeNode.more && (
        <Paper
          className="doc-flowchart-detail"
          variant="outlined"
          sx={{ p: 1.5, mt: 2, backgroundColor: 'background.paper', borderColor: sneatTokens.primary.main }}
        >
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 1 }}>
            <Box sx={{ flex: 1, minWidth: 200 }}>
              <Typography variant="subtitle2" sx={{ fontWeight: 700, color: 'primary.main' }}>
                {activeNode.badge}: {activeNode.label}
              </Typography>
              <Typography variant="body2" sx={{ mt: 0.5 }}>
                {activeNode.more}
              </Typography>
            </Box>
            {activeNode.targetTopic && typeof onSelectTopic === 'function' && (
              <Button
                size="small"
                variant="outlined"
                endIcon={<ArrowForwardIcon />}
                onClick={() => onSelectTopic(activeNode.targetTopic)}
              >
                {activeNode.targetLabel || 'Open topic'}
              </Button>
            )}
          </Box>
        </Paper>
      )}

      {flowchart.interactiveTp1 && (
        <Tp1Simulator onBranchChange={setHighlightedBranchId} />
      )}
    </Paper>
  );
}
