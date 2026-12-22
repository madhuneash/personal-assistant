# assistant-stocks

Every hour, Hermes cron runs `run.py` in Ubuntu. For each stock in the watchlist it:

1. **Prices.** Fetches 5 years of daily bars and 1 year of hourly bars (yfinance). Unfinished candles are dropped.
2. **Chart reading** (`ta.py`, numpy, pandas and TA-Lib):
   - Trend: 20, 50 and 200-day averages.
   - Momentum: RSI, MACD and Bollinger bands.
   - ATR and volume.
   - Support and resistance over 20 and 60 days.
   - 61 TA-Lib candlestick patterns, minus the ones that only show indecision (doji, spinning top, high wave and the like). Without TA-Lib, the module's own 14 are used.
   - 6 chart patterns: a break above the 20-day high or below the 20-day low on 1.5x volume, the golden and death cross (50-day against 200-day average), and a double bottom or double top confirmed by crossing the neckline.
3. **Track record.** For each pattern, it measures how often the price really moved that way afterwards on *this* stock: 5 days ahead on the daily chart, 7 hours on the hourly chart. It compares that with how often the price moves that way anyway (chance). A pattern only counts if it has happened at least 8 times, beat chance by at least 5 points, and passes a luck test (p ≤ 0.1, one-sided binomial). With about 65 patterns tested per chart, some will look good by luck alone; the luck test keeps most of those out.
4. **News** (`news.py`), from three places:
   - the local SearXNG (news category)
   - the company's own press-release feed
   - SEC filings (when `sec_contact` is set)

   Results from sites not on the trusted list are dropped. Headlines that tell the same story are grouped together. A story is **verified** only if an original source carries it (the company, the SEC, or a company release on a wire service), or if two different trusted newsrooms report it. A story with one source waits up to 48 h for a second source, then is dropped.
5. **Agent check** (`review.py`). Verified stories go to the Hermes agent, which can open the articles. It must say each story is about the company, accurate (stated as fact, sources agree), material (could move the price) and recent (happened in the last 3 days, not old news re-reported). Stories it rejects are never sent and never reviewed again. If the model is paused (for example while a story video renders), the stories wait for the next hour.
6. **Alert.** An alert is written to `~/.assistant/stocks/inbox.jsonl` when there is any of these:
   - confirmed news
   - a new pattern with a proven track record
   - a move of 5% or more in a day

   Each alert also carries an outlook: up, down or sideways, with low or moderate confidence, the reasons, and a typical day range (price ± ATR). The phone gateway serves the inbox at `/inbox`. The phone app shows it behind the chart icon, and on Android a background check about every 15 minutes pops up a notification for each new alert (content hidden on the lock screen).

## Ask the assistant about a stock (`outlook.py`, Hermes tool `stock_outlook`)

Ask in the app or by voice, for example "I'm planning to buy UnitedHealth, what's your prediction month by month?" or "NVIDIA is up 5% today, where will it go in the next 2–3 days?". Hermes calls `stock_outlook`, which gathers measured evidence in about 2 seconds:

- price, recent moves, indicators, support and resistance
- chart and candlestick patterns now, each with its track record on this stock
- after a big move: what this stock did in the next 1–3 days after past moves of the same size, with a luck test
- this stock's own returns over 2 days, 1 week, 1–6 months and 1 year: overall, and from days in the same trend as today
- the options market's expected move, insiders, big holders, analyst targets and consensus, valuation, results date
- its event memory: recent stories, how similar past events moved it, and how past estimates scored

The model then writes a forecast for each horizon:
- direction
- range
- chance, never above about 70%
- the 3–5 reasons that matter most, each with its number
- what would prove the call wrong

It also searches the web for the last few days' news. A full answer takes a few minutes. Any ticker works; names on the watchlist ("united health", "bnp") are resolved.

Install once:
1. `install.ps1` copies the plugin to `~/.hermes/plugins/assistant-stocks`.
2. In `~/.hermes/config.yaml`, add `assistant-stocks` under `plugins: enabled`, and `stocks` under `platform_toolsets: api_server`.
3. Restart the gateway: `systemctl --user restart the Hermes gateway service`.

## Live prices and quick answers (`live.py`, `outlook.py --quick`)

**Live prices.** The always-on service `assistant-stocks-live` streams every watchlist price from Yahoo's free live feed (no account) into `~/.assistant/stocks/live.json`. It covers before-hours, regular and after-hours trading. US prices are real-time or close to it; London and Paris are usually about 15 minutes late.
- When a stock moves 4% or more in the regular session (`live_move_pct` in the watchlist), you get an alert at once instead of at the next hourly check. The hourly check then skips its own big-move alert for that stock that day.
- It reconnects by itself if the feed drops, and re-reads the watchlist every half hour.

**Quick answers.** For "where will UNH go next week?", the `stock_outlook` tool answers from your agent's own forecasts made after last night's close (3 days, 1 week, 1 month), plus:
- the live price, and how far it has moved since the forecast
- any news stored since then

The agent keeps the call or adjusts it, and says why. The evidence takes about 0.4 s instead of 2 s, and there is no web search unless something new and material has happened. A whole answer took 75 s in testing, against 86 s for the full route with a web search and several minutes before. Most of that time is the model thinking.

The full route is still used when:
- the question is about more than 1 month ahead
- you ask for a detailed analysis
- the stock has no forecast from the last 4 days (for example, a stock you don't monitor)

```bash
systemctl --user status assistant-stocks-live       # is the feed running
cat ~/.assistant/stocks/live.json                   # the latest prices
.venv/bin/python outlook.py --quick UNH        # what the quick answer sees
```

## Run watch (`runwatch.py`, weekdays 21:50 UK)

For long-term holding. Each weekday after the US close it ranks the S&P 500, the FTSE 100 and the watchlist by 12-month strength and alerts when:
- a watchlist stock **becomes a momentum leader** (top 30%, above its 200-day average, market in an uptrend), the one signal that beat the market over months in tests;
- a watchlist stock **stops being one** (a note, not a sell signal: in tests that alone did not predict further falls);
- analysts turn sharply negative on a watchlist stock (a wave of downgrades and target cuts);
- a stock **outside the watchlist** newly becomes a leader and the agent, after reviewing it with news and fundamentals, finds it worth considering (at most 3 reviewed a night, each at most once in 8 weeks).

Bull alerts include a **buy plan**: the best buy price (the dip level that tested best, or "buy now" when waiting tested worse), the buy zone, how often the price dipped that far within 2 months, what waiting returned against buying at once, a don't-chase price and the 200-day average where the trend fails. Ask "what price should I buy UNH at?" and the agent answers from the same plan. The agent's 3-, 6- and 12-month views are scored like every forecast (`longview`). `.venv/bin/python runwatch.py backtest` re-measures the quoted numbers (done automatically every 35 days, `runwatch_stats.json`).

## Headline tone, GDELT and Kronos (`tone.py`, `news.from_gdelt`, `kronos_fc.py`)

Only the pieces needed are taken from three open projects:
- **FinBERT headline tone:** an 8-bit copy of ProsusAI/finbert scores each verified story's headline on the processor before the agent sees it. A clearly neutral headline with none of the price-moving words is set aside without an agent review; the rest are reviewed strongest first. Off with `headline_tone: false`.
- **GDELT:** recent articles about the company from GDELT's global news index, kept only from trusted or the company's own sites. At most one request every 8 s; after a refusal it waits 3 hours (`gdelt.json`). Off with `gdelt: false`.
- **Kronos:** in the nightly practice, the small Kronos model forecasts 3, 5 and 21 days (it was tested on weekly candles for 3-12 months and did worse than chance, so it is not used for the long view) from the last 128 daily candles (12 sampled paths). Its forecasts are scored as their own record (`learn.py report` shows a `kronos` line) and never mix into the agent's corrections. The agent sees them with that record and ignores any horizon outside the stock's usual range. Off with `kronos: false`.

## Self-teaching (`learn.py`)

The agent checks its own forecasts and learns from them. The model itself is never retrained: what it learns is stored next to the event memory, where you can see it.

1. **Record.** Every forecast is stored with the evidence it was based on, a due date, and a plain baseline (the stock's usual move over that time). This covers alert estimates (1 week) and nightly practice forecasts for every monitored stock (3 days, 1 week and 1 month).
2. **Score.** When a forecast is due, it is compared with the real price:
   - Was the direction right?
   - Did the price stay inside the 80% range?
   - How big was the error?
   - Did it beat the plain baseline?
3. **Correct.** Once 15 forecasts of a horizon are scored, every new forecast is adjusted automatically:
   - ranges are widened or narrowed so 80% of moves land inside
   - the stated chance is pulled to what was actually achieved
   - a steady lean (always too hopeful or too gloomy) is removed

   The more forecasts scored, the more weight the corrections get.
4. **Reflect.** Every Sunday the agent studies its worst misses, with the evidence it had and the news since, and writes up to 3 short lessons. The lessons go into its prompts for alerts, practice and your questions.
5. **Keep or retire.** Each forecast records which lessons it used. A lesson whose forecasts do worse than the others over 20 or more uses is retired. At most 12 lessons are active.

| Job | When (UK time) | What |
|---|---|---|
| `assistant-stocks-learn` | weekdays 22:40, after the US close | score what fell due, refresh corrections, retire weak lessons, practise on every stock |
| `assistant-stocks-reflect` | Sundays 23:15 | study the worst misses, write lessons |

To see how it is doing:

```bash
cd ~/.assistant/stocks/app && .venv/bin/python learn.py report
```

To practise on a random sample instead of every stock: `learn.py daily 5`. To pause the learning: `hermes cron pause assistant-stocks-learn`.

Expect it to take time. The first week-long forecasts are scored after 5 trading days, and corrections start after about three weeks. A month of practice gives roughly 600 scored forecasts. Compare the record with the plain baseline: if the agent cannot beat a stock's usual move, the record will show it.

## Event memory (`memory.py`)

Every story the agent reviews, confirmed or not, goes into `~/.assistant/stocks/memory.db` (SQLite with full-text search). Each one is stored with its event type: earnings, guidance, deal, legal, leadership scandal, cyber attack, theft and so on. Five trading days later, the run measures how far the stock really moved against its benchmark (`benchmark` in the watchlist; default: SPY, ^FTSE or ^FCHI).

When a story is confirmed:

1. The agent gets the measured history for that event type: this company first, then this company and its sector peers, then all companies. It also gets the company's related earlier stories.
2. It returns an estimated 5-day move with a range, and says whether a bull or bear run is building (a developing story).
3. The alert shows the history and the estimate side by side. The title starts with "Bear run risk" or "Bull run building" when one is building.

## Outside drivers and the estimate (`drivers.py`)

Not everything that moves a stock comes from the company. Each run also reads, per stock:

| Driver | Source | Used as |
|---|---|---|
| Insider buys of $250k+ and sales of $5m+ | SEC Form 4, via Yahoo Finance | an alert, stored as `insider` |
| Analyst upgrades and downgrades | broker notes, via Yahoo Finance | an alert, stored as `analyst` |
| Institutions changing a 0.5%+ stake by 10%+ | 13F filings, via Yahoo Finance | context for the estimate |
| Next results date, short interest | Yahoo Finance | context |
| The market's expected move | options prices (else the stock's own 60-day swings) | the minimum width of every estimate |

Government policy, geopolitics, big shareholders, customers and rivals come through the news. The review counts them, and the estimate step searches for them. Before estimating, the agent works through six questions:

1. Who acted?
2. What must the company now do or lose, and what follows for its suppliers, customers and peers?
3. What outside pressure is on it now?
4. Is the news already priced in?
5. Is the timing important, or is this part of a developing story?
6. What do the history and the market's expected move say?

It returns:
- the expected 5-day move
- an 80% range, never narrower than the market's own
- a chance that the direction is right, capped at 75%
- the main actor and factors

**About accuracy:** no method reliably calls a stock's 5-day direction right 70–80% of the time from news. What can be checked is the 80% range: the real move should land inside it about 8 times in 10. Every estimate is stored, and five trading days later it is scored against the real move. The scorecard (direction right, inside the range) goes back to the agent each time, so you can see how good it actually is:

```bash
cd ~/.assistant/stocks/app && .venv/bin/python -c "import memory,pathlib; print(memory.scorecard(memory.connect(pathlib.Path.home()/'.assistant/stocks/memory.db')))"
```

The memory starts empty. To teach it each stock's past:

```bash
cd ~/.assistant/stocks/app && .venv/bin/python run.py --backfill 12          # every stock, 12 biggest moves each
cd ~/.assistant/stocks/app && .venv/bin/python run.py --backfill 6 UNH NVDA  # some stocks
```

Backfill takes the largest 2-day moves against the benchmark over 5 years and asks the agent for the cause. A cause is kept only when the links the agent gives really open, mention the company and meet the source rule. It takes about a minute or two per move and keeps the GPU busy, so run it when you are not talking to the assistant. Moves it already knows are skipped.

Quiet hours stay quiet: a story, a pattern on a given candle, or a big move is sent only once.

## What alerts you (investor mode)

With `alert_mode: investor` (the default) you are told only about:

- **Buy signal**: a watchlist stock becomes a momentum leader (nightly, 21:50 UK).
- **Buy price reached**: a healthy watchlist leader trades at or below its tested dip price (live, at most once a
  fortnight per stock).
- **Buy opening**: confirmed good news on a stock that is already a leader (hourly).
- **Buy idea**: a new leader from the S&P 500 and FTSE 100 scan that the agent finds worth considering.
- **Down risk**: confirmed news pointing down, losing leader status, a wave of analyst downgrades, or the company
  health grade turning weak or distressed.

Price moves and chart patterns alone no longer alert. `alert_mode: trader` brings back 4-5% move and pattern
alerts.

## The 1% signal (weekdays 22:20 UK)

For buying in an ISA, putting a sell order 1% higher and holding until it fills. A chart model gives each
watchlist stock's odds of trading 1% above the next open within 5 trading days; at 90% or more you get one alert
(at most once a week per stock) with the buy (next open), the sell order (1% above your fill), the gain after
estimated costs and what signals this strong did on the year the model never saw (+1% within 5 days, 1 month,
3 months, and the typical and worst dips while waiting). The model is fitted on S&P 500 and watchlist history up to a
year ago and retrained monthly. Ask the assistant "will NVIDIA rise 1% this week?" for any stock's odds.

Every Monday at 07:00 UK one message ranks all watchlist stocks by those odds, with the price to buy near, the sell
order and which ones are signals (`onepct.py monday`; add `--dry` to print it without sending).

It teaches itself: every night's odds for every watchlist stock are saved and marked a success (+1% within 5 trading
days) or a failure. From the last year of live results it moves its alert level (at most 0.02 a night, 0.85-0.97)
to keep live signals at `onepct_target` (default 90%) success, and holds back stocks or situations (falling market,
below the 200-day average, very stretched, oversold, very volatile, weak company health) whose live record is
clearly worse, until they recover. The monthly retrain moves its window forward, so it keeps learning from recent prices.
Failed predictions also go to the Sunday reflection.

```bash
cd ~/.assistant/stocks/app && .venv/bin/python onepct.py report   # live record by odds band, tuning, every signal
```

Set your broker's costs in the watchlist (round trip, as a fraction): `isa_costs: {us: 0.003, uk: 0.005, france: 0.004}`;
`onepct_min_prob` (default 0.9) sets the signal level; at 0.95 the current model fires almost only after market crashes.

## Fund-manager check, sell plan and time frames

Every stock answer (quick or full) also carries:

- `fund_check` (`fundcheck.py`): debt, cash, net debt to EBITDA, interest cover, free cash flow, cash runway,
  share dilution, Altman Z and Piotroski F, a health grade with red and amber flags, valuation against
  same-sector peers, a suggested verdict (buy, wait, look elsewhere) and healthy same-sector momentum leaders as
  alternatives. Cached for 12 hours in `~/.assistant/stocks/fundcheck/`. Standard screens, not backtested here.
- `sell_plan` (`sellplan.py`): the next resistance levels and support below, how often this stock reached each
  within 1 and 3 months, the holder's gain at each (pass `entry_price`), and stop levels.
- `multi_time_frame` (`timeframes.py`): weekly, monthly and yearly trend, RSI, patterns completed and forming,
  return against the market and sector, and counted odds in the same trend state.

```
.venv/bin/python outlook.py --quick --entry 250 MCD
```

Official accounts (`filings.py`): SEC company facts for US filers (about 15 years) and ESEF annual reports in
filings.xbrl.org for European and UK filers (set `lei:` on the stock, else it is looked up in GLEIF by name).
Cached in `~/.assistant/stocks/filings/`. `filings.py backtest` grades S&P 500 companies since 2010 on SEC data and
writes `health_stats.json`; the result: the health grade marks crash risk, not future returns.

```
.venv/bin/python filings.py MCD
.venv/bin/python filings.py backtest
```

Signal research (`research.py`): backtests candidate signals against the momentum-leader rule on S&P 500 stocks
since 2010 and keeps only those better in both halves of the period. Kept so far: gross profit / assets in the
top 30% (shown in the fund check). Rejected: residual momentum, 52-week-high nearness, sector momentum, market
breadth, insider buying clusters. Results in `research_stats.json`.

## Install / update

From Windows, in the repo folder:

```powershell
powershell -ExecutionPolicy Bypass -File modules\stocks\install.ps1 -TestsOnly   # copy and run the tests
powershell -ExecutionPolicy Bypass -File modules\stocks\install.ps1             # copy, install, add the cron job
```

## Change the watchlist

Funds and ETFs: set `news: false` (chart only). `queries` replaces the default search (`"<name>"`) for names that are common words. `domains` are the company's newsroom or investor sites only, never a host where anyone can post. The full list from the screenshots is in `~/.assistant/stocks/watchlist.full.yaml`.

Edit `~/.assistant/stocks/watchlist.yaml` in Ubuntu (from Windows: `\\wsl.localhost\Ubuntu-24.04\home\<user>\.assistant\stocks\`). The trusted-source list and the alert rules are in the same file.

## Run by hand

```bash
cd ~/.assistant/stocks/app && .venv/bin/python run.py --dry   # prints what would be sent, saves nothing
hermes cron run assistant-stocks                             # the real job, now
hermes cron pause assistant-stocks                           # switch off
```

## Limits

- The outlook is a reading of the chart and the news, not a forecast to trade on. Even "proven" patterns are only a few points better than chance, and confidence is never shown as high.
- The rule needing two newsrooms is strict. A story only one outlet reports (often a scoop) is dropped unless a second outlet or an original source picks it up within 48 h.
- yfinance reads Yahoo Finance's public pages. It is unofficial and can break when Yahoo changes them.
